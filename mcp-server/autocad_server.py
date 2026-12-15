"""
autocad_server.py — Uchuva · MCP server for AutoCAD
--------------------------------------------------------------
Exposes the active DWG to AI assistants via the Model Context Protocol.

Architecture:
  Assistant (Claude Desktop / MCP-capable IDE)
       ↕  MCP / stdio
  mcp-server/autocad_server.py
       ↕  HTTP localhost:8767
  Uchuva.AcadMcp.dll (inside the AutoCAD process)
       ↕  AutoCAD .NET API
  Active drawing (.dwg)

claude_desktop_config.json:
  {
    "mcpServers": {
      "uchuva-autocad": {
        "command": "C:\\...\\uv.exe",
        "args": ["run", "--project", "C:\\...\\mcp-server", "python", "autocad_server.py"]
      }
    }
  }
  Run setup_autocad_mcp.bat to register automatically.
"""

import asyncio
import base64
import csv
import json
import time
import uuid
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Sequence

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from autocad_client import AutoCADClient, AutoCADConnectionError, AutoCADRequestError

client = AutoCADClient()
server = Server("uchuva-autocad")

# ── Tools (MCP) ───────────────────────────────────────────────────────────
# Read helpers: drawing metadata, layers, blocks, entities, selections.
# Write helpers: create / delete / move / update geometry & block attributes.

TOOLS: list[types.Tool] = [
    types.Tool(
        name="autocad_health_check",
        description=(
            "Checks whether the Uchuva AutoCAD plugin is loaded and the MCP bridge "
            "is reachable on port 8767. Call before other tools to ensure AutoCAD is open. "
            "Also reports 'licensed': tools marked [Pro] in their description require an "
            "activated license and return an upgrade message otherwise; everything else is free. "
            "For a cheap drawing sanity check without scanning all entities, use "
            "autocad_get_drawing_info with include_entity_count=false."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_drawing_info",
        description=(
            "Returns summary info for the open DWG: file name and path, AutoCAD version, units, "
            "measurement system, drawing limits, and counts of layers and blocks. "
            "By default also counts every entity in Model Space (can be slow on huge drawings). "
            "Set include_entity_count=false to skip that full scan; entity_count will be null. "
            "Use autocad_count_entities or autocad_get_entity_summary when you need entity stats."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "include_entity_count": {
                    "type": "boolean",
                    "description": (
                        "If false, skips enumerating Model Space entities (much faster on large DWGs). "
                        "The response entity_count field is then null. Default true."
                    ),
                    "default": True,
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_get_layers",
        description=(
            "Lists all layers in the active DWG with ACI color, linetype, lineweight, and state "
            "(on/off, frozen, locked, plottable). Sorted alphabetically."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_blocks",
        description=(
            "Lists block definitions (excludes layouts and anonymous blocks). "
            "By default includes internal entity_count per block (opens each block definition). "
            "Set include_entity_counts=false to skip per-block counts (faster with many/large blocks); "
            "entity_count is then null for each row."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "include_entity_counts": {
                    "type": "boolean",
                    "description": (
                        "If false, omits counting entities inside each block (faster). Default true."
                    ),
                    "default": True,
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_get_entity_summary",
        description=(
            "Returns total entities (Model Space by default, or a layout via 'space') grouped by type (Line, Circle, BlockReference, "
            "DBText, Polyline, etc.). Use before filtering to understand drawing composition. "
            "Set include_layer_breakdown=true to also return per-layer counts and by-type split "
            "in a single drawing scan (faster than calling autocad_get_layers_summary separately)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "include_layer_breakdown": {
                    "type": "boolean",
                    "description": (
                        "If true, adds layer_count and layers (same shape as autocad_get_layers_summary) "
                        "using one Model Space pass. Default false."
                    ),
                    "default": False,
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_get_layers_summary",
        description=(
            "Per-layer breakdown: for each layer that has entities, returns total count and counts "
            "by entity type. Useful for layer-based automation. "
            "If you also need global totals by entity type, prefer autocad_get_entity_summary with "
            "include_layer_breakdown=true (one scan instead of two)."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_block_attributes",
        description=(
            "Returns attribute definitions for a block: tag, insertion prompt, default value, "
            "flags (constant, invisible, verifiable, preset), and position in the block. "
            "Call before reading block instances to know which tags exist."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_name": {
                    "type": "string",
                    "description": (
                        "Exact block name to inspect (case-insensitive). "
                        "Use autocad_get_blocks to list available blocks."
                    ),
                },
            },
            "required": ["block_name"],
        },
    ),
    types.Tool(
        name="autocad_get_block_reference_attributes",
        description=(
            "Reads current attribute values on one block insert (BlockReference). "
            "Pass the insert handle from autocad_get_entities (the row where type is BlockReference), "
            "not the block definition name. Returns block_name and an attributes map (tag → value). "
            "Use autocad_get_block_attributes with the block name to see tag definitions first."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_handle": {
                    "type": "string",
                    "description": "Hex handle of the block insert in Model Space.",
                },
            },
            "required": ["block_handle"],
        },
    ),
    types.Tool(
        name="autocad_get_entities",
        description=(
            "Returns entities from Model Space (default) or a layout/paper space (see 'space'), with "
            "optional filters by layer, type, text substring, "
            "and block name. Layout content includes title-block BlockReferences with their attributes, "
            "text, dimensions, and Viewport entities. Supports pagination via limit and offset, or cursor style: pass "
            "after_handle with the last handle from the previous page (same filters); offset is "
            "then ignored. Set return_meta=true to get a JSON object with entities, has_more, "
            "and next_after_handle for stable paging when the drawing may change between calls. "
            "Includes type-specific geometry and properties. "
            "Use autocad_count_entities to estimate pages before paginating."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layer": {
                    "type": "string",
                    "description": (
                        "Filter by layer name (case-insensitive). "
                        "Examples: '0', 'WALLS'. Omit for all layers."
                    ),
                },
                "type": {
                    "type": "string",
                    "description": (
                        "Filter by entity type. Examples: 'Line', 'Circle', 'Arc', "
                        "'Polyline', 'DBText', 'MText', 'BlockReference', 'Dimension', 'Hatch'. "
                        "Use autocad_get_entity_summary to see which types exist."
                    ),
                },
                "text_contains": {
                    "type": "string",
                    "description": (
                        "Keep entities whose text contains this substring (case-insensitive). "
                        "Applies to DBText, MText, and block attributes."
                    ),
                },
                "block_name": {
                    "type": "string",
                    "description": (
                        "Filter BlockReferences by block name (case-insensitive). "
                        "Only applies to BlockReference entities."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum entities to return (default 50, max 500).",
                    "default": 50,
                },
                "offset": {
                    "type": "integer",
                    "description": (
                        "Number of matching entities to skip before returning results "
                        "(pagination: offset 0 = first page, 50 = second page at limit 50). "
                        "Ignored when after_handle is set."
                    ),
                    "default": 0,
                },
                "after_handle": {
                    "type": "string",
                    "description": (
                        "Hex handle of the last entity from the previous page (must match the same filters). "
                        "Returns the next 'limit' matches after that entity in model order. "
                        "When set, offset is ignored."
                    ),
                },
                "return_meta": {
                    "type": "boolean",
                    "description": (
                        "If true, response is an object with keys entities, has_more, and next_after_handle "
                        "(for cursor paging). If false (default), response is a plain JSON array of entities."
                    ),
                    "default": False,
                },
                "include_vertices": {
                    "type": "boolean",
                    "description": (
                        "If true, includes full vertex lists for Polyline and Polyline3d. "
                        "Default false for compact responses. Enable for detailed geometry."
                    ),
                    "default": False,
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_count_entities",
        description=(
            "Counts entities (Model Space by default, or a layout via 'space') matching optional filters "
            "without returning each record. "
            "Use before paginating autocad_get_entities or for quick stats. "
            "Same filters as autocad_get_entities: layer, type, text_contains, block_name."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layer": {
                    "type": "string",
                    "description": "Filter by layer name (case-insensitive).",
                },
                "type": {
                    "type": "string",
                    "description": (
                        "Filter by entity type. Examples: 'BlockReference', 'DBText', 'Line'."
                    ),
                },
                "text_contains": {
                    "type": "string",
                    "description": (
                        "Count entities whose text contains this value. "
                        "Applies to DBText, MText, and block attributes."
                    ),
                },
                "block_name": {
                    "type": "string",
                    "description": (
                        "Filter BlockReferences by block name (case-insensitive)."
                    ),
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_select_entities",
        description=(
            "Highlights entities in AutoCAD so the user can review them visually. "
            "Two modes:\n"
            "  1. By handles: pass a list of hex handles to select specific entities.\n"
            "  2. By filter: use layer, type, block_name, or text_contains (up to `limit`).\n"
            "If handles are provided, filters are ignored."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Hex handles to select (e.g. ['1A3F', '2B4C']). "
                        "Taken from the 'handle' field in autocad_get_entities results."
                    ),
                },
                "layer": {
                    "type": "string",
                    "description": "Select all entities on this layer.",
                },
                "type": {
                    "type": "string",
                    "description": (
                        "Select only entities of this type. "
                        "Examples: 'BlockReference', 'DBText', 'Line'."
                    ),
                },
                "block_name": {
                    "type": "string",
                    "description": "Select only insertions of this block.",
                },
                "text_contains": {
                    "type": "string",
                    "description": "Select entities whose text contains this substring.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max entities in filter mode (default 1000).",
                    "default": 1000,
                },
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_clear_selection",
        description=(
            "Clears the implied selection in AutoCAD. Useful after a prior selection."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_entity_by_handle",
        description=(
            "Returns full data for one entity by its AutoCAD handle (hex string). "
            "The handle appears as 'handle' in autocad_get_entities output."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle": {
                    "type": "string",
                    "description": (
                        "Hex entity handle to fetch. Examples: '1A3F', '2B4C'."
                    ),
                },
            },
            "required": ["handle"],
        },
    ),

    # ── Cross-app comparison ────────────────────────────────────────────

    types.Tool(
        name="autocad_get_elements_for_comparison",
        description=(
            "Exports entities from the active AutoCAD drawing in a normalised format "
            "so Claude can compare them with Revit elements from revit_get_elements_for_comparison. "
            "Returns id (handle), type (block name or 'ClosedPolyline'), identifier, name, "
            "layer, centroid (drawing units), bounding box, area_m2, and attributes for each entity. "
            "Includes BlockReferences (tags, symbols) and closed Polylines (room outlines). "
            "Filter by layers, block_names, or entity types to narrow the result set."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layers": {
                    "type": "string",
                    "description": (
                        "Comma-separated layer names to include. "
                        "Example: 'M360_ROOM_TAGS,M360_DOOR_TAGS'. "
                        "Omit to include all layers."
                    ),
                    "default": "",
                },
                "block_names": {
                    "type": "string",
                    "description": (
                        "Comma-separated block names to include (only applies to BlockReferences). "
                        "Example: 'Room_Tag,Door_Tag'. "
                        "Omit to include all blocks."
                    ),
                    "default": "",
                },
                "types": {
                    "type": "string",
                    "description": (
                        "Comma-separated entity types to include. "
                        "Example: 'BlockReference,Polyline'. "
                        "Omit to include BlockReferences and closed Polylines."
                    ),
                    "default": "",
                },
            },
            "required": [],
        },
    ),

    # ── Export ───────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_export_csv",
        description=(
            "[Pro] Exports entities (Model Space by default, or a layout / 'all' via 'space') to a CSV file on disk. Same filters as autocad_get_entities "
            "(layer, type, text_contains, block_name). Nested fields flatten into dotted columns "
            "(e.g. start.x/start.y, center.x/center.y); block attributes become one column per tag; "
            "vertex lists (if included) are stored as a JSON string in one column. Columns are "
            "unioned across all matched entities, so different entity types can share one sheet with "
            "blanks where a column doesn't apply. Paginates internally up to max_entities — if more "
            "entities match than that cap, the response reports truncated=true rather than silently "
            "dropping rows."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layer": {"type": "string", "description": "Exact layer name filter. Omit for all layers."},
                "type": {
                    "type": "string",
                    "description": "Entity type filter (e.g. 'Line', 'BlockReference'). Omit for all types.",
                },
                "text_contains": {
                    "type": "string",
                    "description": "Substring match on text/mtext content or block attribute values.",
                },
                "block_name": {"type": "string", "description": "Exact block name filter (BlockReferences only)."},
                "include_vertices": {
                    "type": "boolean",
                    "description": "Include polyline vertex lists as a JSON-string column. Default false.",
                    "default": False,
                },
                "file_path": {
                    "type": "string",
                    "description": (
                        "Destination .csv path. Relative paths resolve under the user's Documents folder. "
                        "Omit to auto-generate a timestamped file next to the open DWG (same folder, named "
                        "after it) — or under Documents\\Uchuva Exports\\ if the drawing has never been saved."
                    ),
                },
                "max_entities": {
                    "type": "integer",
                    "description": "Safety cap on rows exported (paginates internally). Default 5000.",
                    "default": 5000,
                    "minimum": 1,
                },
            },
            "required": [],
        },
    ),

    # ── Write operations ───────────────────────────────────────────────

    types.Tool(
        name="autocad_create_entity",
        description=(
            "[Pro] Creates a new entity in Model Space, or in a layout when 'space' names one "
            "(coordinates are then in paper units, e.g. mm on the sheet).\n"
            "Types:\n"
            "  • line     → straight line (x1,y1) to (x2,y2)\n"
            "  • circle   → circle with center (cx,cy) and radius\n"
            "  • arc      → arc: center (cx,cy), radius, start/end angles in degrees\n"
            "  • text     → DBText at (x,y)\n"
            "  • mtext    → MText at (x,y)\n"
            "  • polyline → 2D polyline from vertices [[x,y], ...]\n"
            "  • hatch    → filled/patterned region bounded by a closed loop of vertices [[x,y], ...]\n"
            "  • block    → insert of an existing block definition at (x,y), with optional initial "
            "attribute values. Use autocad_create_block_definition first if the block doesn't exist yet.\n"
            "  • aligned_dimension → dimension between (x1,y1) and (x2,y2), dimension line placed "
            "through dim_line_point. Text is auto-measured.\n"
            "  • linear_dimension  → like aligned_dimension but forced horizontal/vertical/rotated: "
            "rotation in degrees (0 = horizontal). Text is auto-measured.\n\n"
            "Common: layer (created if missing), color_index (ACI 1-255).\n"
            "Returns the new entity handle."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "entity_type": {
                    "type": "string",
                    "enum": ["line", "circle", "arc", "text", "mtext", "polyline", "hatch", "block", "aligned_dimension", "linear_dimension"],
                    "description": "Entity type to create.",
                },
                "layer": {
                    "type": "string",
                    "description": (
                        "Target layer (created if missing). Omit to use current or '0' behavior."
                    ),
                },
                "color_index": {
                    "type": "integer",
                    "description": (
                        "ACI color (1=red, 2=yellow, 3=green, 4=cyan, 5=blue, 6=magenta, 7=white/standard). "
                        "Omit to inherit layer color."
                    ),
                    "minimum": 1,
                    "maximum": 255,
                },
                "x1": {"type": "number", "description": "[line] Start X. [*_dimension] First extension line origin X."},
                "y1": {"type": "number", "description": "[line] Start Y. [*_dimension] First extension line origin Y."},
                "x2": {"type": "number", "description": "[line] End X. [*_dimension] Second extension line origin X."},
                "y2": {"type": "number", "description": "[line] End Y. [*_dimension] Second extension line origin Y."},
                "dim_line_point": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                    "description": "[*_dimension] Point [x,y] the dimension line passes through (controls offset and, for linear_dimension, which side text/arrows fall on).",
                },
                "cx": {"type": "number", "description": "[circle/arc] Center X."},
                "cy": {"type": "number", "description": "[circle/arc] Center Y."},
                "radius": {"type": "number", "description": "[circle/arc] Radius (> 0)."},
                "start_angle": {
                    "type": "number",
                    "description": "[arc] Start angle in degrees (0=east, 90=north, CCW).",
                },
                "end_angle": {
                    "type": "number",
                    "description": "[arc] End angle in degrees.",
                },
                "x": {"type": "number", "description": "[text/mtext] Insertion X."},
                "y": {"type": "number", "description": "[text/mtext] Insertion Y."},
                "text": {"type": "string", "description": "[text/mtext] String content."},
                "height": {
                    "type": "number",
                    "description": "[text/mtext] Text height. Default 2.5.",
                    "default": 2.5,
                },
                "rotation": {
                    "type": "number",
                    "description": "[text] Rotation in degrees. [linear_dimension] Dimension line angle, 0 = horizontal. Default 0.",
                    "default": 0,
                },
                "width": {
                    "type": "number",
                    "description": "[mtext] Bounding width. 0 = no wrap limit.",
                    "default": 0,
                },
                "vertices": {
                    "type": "array",
                    "items": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "description": (
                        "[polyline] Vertex list: [[x1,y1], [x2,y2], ...]. "
                        "[hatch] Boundary loop vertices (at least 3), implicitly closed."
                    ),
                },
                "closed": {
                    "type": "boolean",
                    "description": "[polyline] True to close. Default false.",
                    "default": False,
                },
                "pattern": {
                    "type": "string",
                    "description": (
                        "[hatch] AutoCAD predefined pattern name, e.g. 'SOLID' (filled), 'ANSI31' "
                        "(diagonal lines), 'ANSI37', 'NET'. Default 'SOLID'."
                    ),
                    "default": "SOLID",
                },
                "pattern_scale": {
                    "type": "number",
                    "description": "[hatch] Pattern scale, ignored for SOLID. Default 1.0.",
                    "default": 1.0,
                },
                "pattern_angle": {
                    "type": "number",
                    "description": "[hatch] Pattern angle in degrees, ignored for SOLID. Default 0.",
                    "default": 0,
                },
                "block_name": {
                    "type": "string",
                    "description": "[block] Name of an existing block definition (see autocad_get_blocks).",
                },
                "scale": {
                    "type": "number",
                    "description": "[block] Uniform scale factor. Default 1.0.",
                    "default": 1.0,
                },
                "attributes": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": (
                        "[block] Initial attribute values as tag → text. Tags not provided keep the "
                        "block definition's default value. Unknown tags are reported in a warning."
                    ),
                },
            },
            "required": ["entity_type"],
        },
    ),
    types.Tool(
        name="autocad_create_block_definition",
        description=(
            "[Pro] Defines a new reusable block (like AutoCAD's BLOCK + ATTDEF combined) from geometry and "
            "attribute definitions, both positioned relative to the block's own origin (not Model Space "
            "coordinates). The block is not placed anywhere by this call — use autocad_create_entity "
            "with entity_type='block' afterward to insert it. Fails if a block with that name already "
            "exists; there is no overwrite/redefine option."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_name": {"type": "string", "description": "Name for the new block definition. Must not already exist."},
                "base_point": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                    "description": "Block origin [x, y] in the geometry's own coordinate space. Default [0, 0].",
                },
                "entities": {
                    "type": "array",
                    "description": (
                        "Geometry making up the block, positioned relative to base_point. Each item is "
                        "an object shaped exactly like autocad_create_entity's arguments (entity_type "
                        "plus that type's fields: line/circle/arc/text/mtext/polyline — 'hatch' and "
                        "'block' are not supported inside a block definition)."
                    ),
                    "items": {"type": "object"},
                },
                "attribute_defs": {
                    "type": "array",
                    "description": "Attribute (ATTDEF) definitions for the block, e.g. ROOM-ID, AREA tags.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tag": {"type": "string", "description": "Attribute tag name (required)."},
                            "prompt": {"type": "string", "description": "Insertion prompt. Defaults to the tag."},
                            "default_value": {"type": "string", "description": "Default text value. Default ''."},
                            "x": {"type": "number", "description": "Attribute position X, relative to base_point."},
                            "y": {"type": "number", "description": "Attribute position Y, relative to base_point."},
                            "height": {"type": "number", "description": "Text height. Default 2.5.", "default": 2.5},
                            "invisible": {"type": "boolean", "description": "Hide this attribute's text. Default false.", "default": False},
                            "constant": {
                                "type": "boolean",
                                "description": "If true, every insert gets default_value and it can't be overridden. Default false.",
                                "default": False,
                            },
                        },
                        "required": ["tag"],
                    },
                },
            },
            "required": ["block_name"],
        },
    ),
    types.Tool(
        name="autocad_delete_entity",
        description=(
            "[Pro] Permanently erases an entity by handle. "
            "WARNING: modifies the DWG. The whole call is one step for AutoCAD's UNDO (Ctrl+Z) — unless AutoCAD was busy and the call ran ungrouped. "
            "Handle comes from autocad_get_entities."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle": {
                    "type": "string",
                    "description": "Hex handle of the entity to delete.",
                },
            },
            "required": ["handle"],
        },
    ),
    types.Tool(
        name="autocad_move_entity",
        description=(
            "[Pro] Moves an entity by translation (dx, dy, dz) from its current position. "
            "Handle from autocad_get_entities."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle": {
                    "type": "string",
                    "description": "Hex handle of the entity to move.",
                },
                "dx": {"type": "number", "description": "Delta X (drawing units)."},
                "dy": {"type": "number", "description": "Delta Y (drawing units)."},
                "dz": {
                    "type": "number",
                    "description": "Delta Z. Default 0.",
                    "default": 0,
                },
            },
            "required": ["handle", "dx", "dy"],
        },
    ),
    types.Tool(
        name="autocad_update_entity",
        description=(
            "[Pro] Updates an existing entity without recreating it. Only supplied fields are applied, "
            "all-or-nothing (if one is invalid nothing changes). Works on Model Space and layout "
            "content alike (handles are drawing-wide). Fields: layer (created if missing), color_index, "
            "text (DBText/MText/attribute), linetype (must be loaded), lineweight, linetype_scale, "
            "text_height, rotation (degrees; text and block inserts), scale (uniform factor for block "
            "inserts), text_style. "
            "To change block insert attributes by tag, use autocad_update_block_attributes with the "
            "BlockReference insert handle (not individual attribute handles). To rotate/scale/mirror "
            "arbitrary geometry use autocad_transform_entities."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle": {"type": "string", "description": "Hex handle of the entity to modify."},
                "layer": {"type": "string", "description": "New layer (created if missing)."},
                "color_index": {
                    "type": "integer",
                    "description": "New ACI color (1-255). Use 256 for ByLayer.",
                    "minimum": 1,
                    "maximum": 256,
                },
                "text": {"type": "string", "description": "New text for DBText, MText, or AttributeReference."},
                "linetype": {"type": "string", "description": "Name of an already-loaded linetype (see autocad_get_linetypes)."},
                "lineweight": {
                    "type": "integer",
                    "description": "AutoCAD lineweight in hundredths of a mm (25 = 0.25 mm); -1 ByLayer, -2 ByBlock, -3 default.",
                },
                "linetype_scale": {"type": "number", "description": "Per-entity linetype scale."},
                "text_height": {"type": "number", "description": "New text height (DBText/MText/attribute)."},
                "rotation": {"type": "number", "description": "Absolute rotation in degrees (DBText, MText, block insert)."},
                "scale": {"type": "number", "description": "Uniform scale factor for a block insert (> 0)."},
                "text_style": {"type": "string", "description": "Name of an existing text style (see autocad_get_text_styles)."},
            },
            "required": ["handle"],
        },
    ),
    types.Tool(
        name="autocad_update_block_attributes",
        description=(
            "[Pro] Updates attribute text on a block insert by attribute tag (e.g. ROOM, NUMBER). "
            "Pass the BlockReference insert handle from autocad_get_entities. "
            "Constant attributes are skipped with a warning. Unknown tags are reported in warnings. "
            "Read current values with autocad_get_block_reference_attributes before writing."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_handle": {
                    "type": "string",
                    "description": "Hex handle of the block insert (type BlockReference in entity list).",
                },
                "attributes": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": (
                        "Map of attribute tag → new text value. Tag names match the block definition "
                        "(see autocad_get_block_attributes). Example: {\"ROOM\": \"105\", \"AREA\": \"12.5\"}."
                    ),
                },
            },
            "required": ["block_handle", "attributes"],
        },
    ),

    # ── View / visual confirmation ───────────────────────────────────────

    types.Tool(
        name="autocad_zoom_to_entities",
        description=(
            "Zooms the AutoCAD viewport to the matching entities and highlights them, so a result "
            "can be visually confirmed. Same filter modes as autocad_select_entities: by handles, "
            "or by layer/type/block_name/text_contains. With no handles and no filters, zooms to "
            "the whole drawing."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Hex handles to zoom to (e.g. ['1A3F', '2B4C']).",
                },
                "layer": {"type": "string", "description": "Zoom to all entities on this layer."},
                "type": {
                    "type": "string",
                    "description": "Zoom to entities of this type only, e.g. 'BlockReference', 'DBText'.",
                },
                "block_name": {"type": "string", "description": "Zoom to insertions of this block only."},
                "text_contains": {"type": "string", "description": "Zoom to entities whose text contains this substring."},
                "limit": {
                    "type": "integer",
                    "description": "Max entities considered in filter mode (default 1000).",
                    "default": 1000,
                },
                "margin": {
                    "type": "number",
                    "description": "Fractional padding around the matched geometry's bounding box. Default 0.1 (10%).",
                    "default": 0.1,
                },
                "highlight": {
                    "type": "boolean",
                    "description": "Also select the matched entities in the AutoCAD UI. Default true.",
                    "default": True,
                },
            },
            "required": [],
        },
    ),

    # ── Drawing health ───────────────────────────────────────────────────

    types.Tool(
        name="autocad_drawing_health",
        description=(
            "Advisory audit of the active drawing: layers and blocks with zero references anywhere "
            "(Model Space and every layout), entities left on layer '0' (a common CAD-standard "
            "violation), and entities with an explicit (non-ByLayer) color override — the last two "
            "counted in the space given by 'space' (Model Space by default). Read-only — does not purge or modify anything; "
            "pair findings with autocad_update_entity, autocad_delete_entity, or AutoCAD's own PURGE "
            "command to act on them."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),

    # ── Layer management ─────────────────────────────────────────────────

    types.Tool(
        name="autocad_create_layer",
        description=(
            "[Pro] Creates a new layer. Fails if a layer with that name already exists — use "
            "autocad_update_layer to change an existing one. linetype must already be loaded in the "
            "drawing (check autocad_get_layers for loaded linetypes); an unloaded linetype is ignored "
            "with a warning rather than failing the call."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "New layer name."},
                "color_index": {
                    "type": "integer",
                    "description": "ACI color (1-255). Omit for AutoCAD's default (white/black, index 7).",
                    "minimum": 1,
                    "maximum": 255,
                },
                "linetype": {"type": "string", "description": "Name of an already-loaded linetype, e.g. 'DASHED'. Omit for Continuous."},
                "lineweight": {
                    "type": "integer",
                    "description": "AutoCAD lineweight in hundredths of a mm (e.g. 25 = 0.25mm). Must be a valid AutoCAD lineweight value.",
                },
                "plottable": {"type": "boolean", "description": "Whether the layer plots. Default true."},
                "description": {"type": "string", "description": "Layer description text."},
            },
            "required": ["name"],
        },
    ),
    types.Tool(
        name="autocad_update_layer",
        description=(
            "[Pro] Updates properties of an existing layer. Only supplied fields are applied. "
            "Each field is applied independently — if AutoCAD rejects one (e.g. freezing the current "
            "layer), the rest still succeed and the rejected one is reported in warnings."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Name of the layer to update."},
                "new_name": {"type": "string", "description": "Rename the layer to this. Fails if a layer with that name already exists."},
                "color_index": {"type": "integer", "description": "New ACI color (1-255).", "minimum": 1, "maximum": 255},
                "linetype": {"type": "string", "description": "Name of an already-loaded linetype to assign."},
                "lineweight": {"type": "integer", "description": "AutoCAD lineweight in hundredths of a mm."},
                "is_on": {"type": "boolean", "description": "True = layer visible (on), false = off."},
                "is_frozen": {"type": "boolean", "description": "Freeze/thaw the layer."},
                "is_locked": {"type": "boolean", "description": "Lock/unlock the layer."},
                "is_plottable": {"type": "boolean", "description": "Whether the layer plots."},
                "description": {"type": "string", "description": "New layer description text."},
            },
            "required": ["name"],
        },
    ),

    # ── Batch operations ─────────────────────────────────────────────────

    types.Tool(
        name="autocad_batch_update_entities",
        description=(
            "[Pro] Applies a layer change and/or color change to every entity matching the given filters "
            "(or explicit handles) in a single call, instead of one autocad_update_entity call per "
            "handle. WARNING: modifies the DWG. The whole call is one step for AutoCAD's UNDO (Ctrl+Z) — unless AutoCAD was busy and the call ran ungrouped. Preview the target set "
            "first with autocad_count_entities, autocad_select_entities, or autocad_zoom_to_entities."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Hex handles to update directly. If provided, filters below are ignored.",
                },
                "layer": {"type": "string", "description": "Filter: only entities on this layer."},
                "type": {"type": "string", "description": "Filter: only entities of this type, e.g. 'Line', 'BlockReference'."},
                "block_name": {"type": "string", "description": "Filter: only insertions of this block."},
                "text_contains": {"type": "string", "description": "Filter: only entities whose text contains this substring."},
                "limit": {
                    "type": "integer",
                    "description": "Max entities affected in filter mode (default 1000).",
                    "default": 1000,
                },
                "new_layer": {"type": "string", "description": "Target layer to move matched entities to (created if missing)."},
                "new_color_index": {
                    "type": "integer",
                    "description": "Target ACI color (1-255). Use 256 for ByLayer.",
                    "minimum": 1,
                    "maximum": 256,
                },
            },
            "required": [],
        },
    ),

    # ── Renaming ──────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_rename_layer",
        description=(
            "[Pro] Renames a layer. Fails if a layer with the new name already exists, or if "
            "AutoCAD rejects the rename (e.g. layer '0' cannot be renamed). Shorthand for "
            "autocad_update_layer with only new_name set."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Current layer name."},
                "new_name": {"type": "string", "description": "New layer name."},
            },
            "required": ["name", "new_name"],
        },
    ),
    types.Tool(
        name="autocad_rename_block",
        description=(
            "[Pro] Renames a block definition. Every existing insert of the block updates "
            "automatically (inserts reference the definition, not its name). Fails if a block with "
            "the new name already exists, or if the block is anonymous, a layout, or from an "
            "external reference (xref)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Current block definition name."},
                "new_name": {"type": "string", "description": "New block definition name."},
            },
            "required": ["name", "new_name"],
        },
    ),
    types.Tool(
        name="autocad_rename_linetype",
        description=(
            "[Pro] Renames a linetype that's already loaded in the drawing. Fails if a linetype "
            "with the new name already exists."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Current linetype name."},
                "new_name": {"type": "string", "description": "New linetype name."},
            },
            "required": ["name", "new_name"],
        },
    ),
    types.Tool(
        name="autocad_rename_text_style",
        description=(
            "[Pro] Renames a text style. Fails if a text style with the new name already exists."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Current text style name."},
                "new_name": {"type": "string", "description": "New text style name."},
            },
            "required": ["name", "new_name"],
        },
    ),
    types.Tool(
        name="autocad_rename_dim_style",
        description=(
            "[Pro] Renames a dimension style. Fails if a dimension style with the new name already exists."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Current dimension style name."},
                "new_name": {"type": "string", "description": "New dimension style name."},
            },
            "required": ["name", "new_name"],
        },
    ),
    types.Tool(
        name="autocad_rename_block_attribute_tag",
        description=(
            "[Pro] Renames an attribute tag (e.g. ROOM -> ROOM_NUMBER) on a block definition, and "
            "cascades the same rename into every existing insert of that block in Model Space — both "
            "the definition and each insert's attribute reference must be updated for the rename to "
            "take effect everywhere. Fails if the block has no attribute with old_tag, or already has "
            "one with new_tag."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_name": {"type": "string", "description": "Block definition name (see autocad_get_blocks)."},
                "old_tag": {"type": "string", "description": "Current attribute tag."},
                "new_tag": {"type": "string", "description": "New attribute tag."},
            },
            "required": ["block_name", "old_tag", "new_tag"],
        },
    ),
    types.Tool(
        name="autocad_find_replace_text",
        description=(
            "[Pro] Finds and replaces a substring across DBText, MText, and non-constant "
            "block attribute values — in Model Space by default, in one layout via 'space', or across "
            "every sheet with space='all' (e.g. updating a title-block revision date everywhere). "
            "Safe by default: dry_run defaults to true, which returns every "
            "match (handle, type, old_text, new_text) without writing anything. Call again with "
            "dry_run=false to apply the exact same set of changes — the scan/match logic is identical "
            "in both modes, so the preview is always what actually gets committed. WARNING: with "
            "dry_run=false this modifies the DWG (the whole call is one AutoCAD UNDO step)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "find": {"type": "string", "description": "Substring to search for."},
                "replace": {"type": "string", "description": "Replacement text. Default '' (deletes the matched substring)."},
                "layer": {"type": "string", "description": "Filter: only entities on this layer."},
                "type": {"type": "string", "description": "Filter: only entities of this type, e.g. 'DBText', 'MText', 'BlockReference'."},
                "block_name": {"type": "string", "description": "Filter: only attribute values on insertions of this block."},
                "case_sensitive": {"type": "boolean", "description": "Case-sensitive match. Default false.", "default": False},
                "limit": {
                    "type": "integer",
                    "description": "Max matches returned/applied (default 500).",
                    "default": 500,
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "Preview only, no changes written. Default true — pass false to commit.",
                    "default": True,
                },
            },
            "required": ["find"],
        },
    ),

    # ── Symbol table listing ─────────────────────────────────────────────

    types.Tool(
        name="autocad_get_linetypes",
        description="Lists linetypes loaded in the drawing (name, description). Excludes the ByLayer/ByBlock pseudo-entries.",
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_text_styles",
        description="Lists text styles in the drawing (name, font file, text size, width factor, oblique angle). Excludes shape-file entries.",
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_get_dim_styles",
        description="Lists dimension styles in the drawing (name, whether it's the current style).",
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),

    # ── Batch create / delete ────────────────────────────────────────────

    types.Tool(
        name="autocad_batch_create_entities",
        description=(
            "[Pro] Creates many entities in Model Space in one call. Each item in 'entities' has the "
            "same shape as autocad_create_entity's arguments (entity_type plus that type's fields). "
            "Partial success is possible: each entity is created independently, so one failure doesn't "
            "block the rest — check error_count/errors in the response."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "entities": {
                    "type": "array",
                    "description": "List of entity specs, each shaped like autocad_create_entity's arguments.",
                    "items": {"type": "object"},
                },
            },
            "required": ["entities"],
        },
    ),
    types.Tool(
        name="autocad_batch_delete_entities",
        description=(
            "[Pro] Deletes every entity matching the given filters (or explicit handles) in a single "
            "call. WARNING: destructive — the whole call is one step for AutoCAD's UNDO (Ctrl+Z). Safe by default: dry_run defaults "
            "to true, which returns what would be deleted without erasing anything — call again with "
            "dry_run=false to commit."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Hex handles to delete directly. If provided, filters below are ignored.",
                },
                "layer": {"type": "string", "description": "Filter: only entities on this layer."},
                "type": {"type": "string", "description": "Filter: only entities of this type, e.g. 'Line', 'BlockReference'."},
                "block_name": {"type": "string", "description": "Filter: only insertions of this block."},
                "text_contains": {"type": "string", "description": "Filter: only entities whose text contains this substring."},
                "limit": {
                    "type": "integer",
                    "description": "Max entities affected in filter mode (default 1000).",
                    "default": 1000,
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "Preview only, nothing deleted. Default true — pass false to commit.",
                    "default": True,
                },
            },
            "required": [],
        },
    ),

    # ── Cleanup ───────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_purge_unused_elements",
        description=(
            "[Pro] Erases layers, block definitions, linetypes, and/or text styles that AutoCAD's own "
            "dependency check confirms are unused anywhere in the database (not just Model Space — "
            "more thorough than autocad_drawing_health's counts). Safe by default: dry_run defaults to "
            "true, which reports what would be purged without erasing anything."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "include_layers": {"type": "boolean", "description": "Consider unused layers. Default true.", "default": True},
                "include_blocks": {"type": "boolean", "description": "Consider unreferenced block definitions. Default true.", "default": True},
                "include_linetypes": {"type": "boolean", "description": "Consider unused linetypes. Default true.", "default": True},
                "include_text_styles": {"type": "boolean", "description": "Consider unused text styles. Default true.", "default": True},
                "dry_run": {
                    "type": "boolean",
                    "description": "Preview only, nothing erased. Default true — pass false to commit.",
                    "default": True,
                },
            },
            "required": [],
        },
    ),

    # ── Layouts (paper space) ────────────────────────────────────────────

    types.Tool(
        name="autocad_get_layouts",
        description=(
            "Lists the drawing's layout tabs (Model plus every paper-space layout, in tab order) with "
            "paper size, entity count, number of viewports, and which tab is currently active. Use the "
            "returned names as the 'space' argument on other tools to read or edit that layout's "
            "content (title block attributes, notes, dimensions, viewports...)."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_set_current_layout",
        description=(
            "Makes a layout the active tab in AutoCAD (use 'Model' for the Model tab). Needed before "
            "autocad_zoom_to_entities or autocad_select_entities can act on a layout's content, since "
            "those drive the visible view. Reading and editing layout content by 'space' or by handle "
            "does NOT require switching tabs."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layout": {
                    "type": "string",
                    "description": "Exact layout name from autocad_get_layouts, or 'Model'.",
                },
            },
            "required": ["layout"],
        },
    ),
]

TOOLS += [

    # ── Documents ────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_list_documents",
        description=(
            "Lists every drawing open in this AutoCAD session (name, path, which one is active). All other "
            "tools act on the ACTIVE drawing unless given a 'document' argument; read tools can target any "
            "open drawing that way, while edits, zoom and selection only run on the active drawing."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_set_active_document",
        description="Makes another open drawing the active one (needed before editing, zooming or selecting in it).",
        inputSchema={
            "type": "object",
            "properties": {
                "document": {"type": "string", "description": "File name or full path from autocad_list_documents."},
            },
            "required": ["document"],
        },
    ),

    # ── Sheets, layouts, viewports ───────────────────────────────────────

    types.Tool(
        name="autocad_get_sheet_index",
        description=(
            "One row per paper-space layout (sheet): paper size, the title-block inserts on it with their "
            "attribute values, its viewports with scale and lock state, and — for drawings whose title block "
            "is plain text rather than attributes — the text strings found on the layers listed in "
            "text_layers. Use it to see every sheet's number, title and revision in a single call."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_name": {
                    "type": "string",
                    "description": "Only report block inserts with this name (e.g. the title block). Default: every insert that carries attributes.",
                },
                "text_layers": {
                    "type": "array", "items": {"type": "string"},
                    "description": "Also return DBText/MText on these layers, per sheet (e.g. ['Lay_Plankopf']).",
                },
                "max_text_per_sheet": {"type": "integer", "description": "Cap on text strings per sheet. Default 60.", "default": 60},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_update_sheet_attributes",
        description=(
            "[Pro] Sets title-block attribute values across many sheets in one call. Finds every insert of "
            "block_name on the chosen layouts (default: all paper layouts) and sets the given tags. Use "
            "'attributes' for values shared by every sheet (e.g. REV, DATE) and 'per_layout' for values that "
            "differ per sheet (e.g. sheet number and title, keyed by layout name); per_layout wins on conflict. "
            "Safe by default: dry_run defaults to true and lists every old → new change without writing. "
            "One Ctrl+Z reverses the whole commit."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "block_name": {"type": "string", "description": "Title-block name (see autocad_get_sheet_index)."},
                "attributes": {
                    "type": "object", "additionalProperties": {"type": "string"},
                    "description": "Tag → value applied on every sheet in scope.",
                },
                "per_layout": {
                    "type": "object",
                    "additionalProperties": {"type": "object", "additionalProperties": {"type": "string"}},
                    "description": "Layout name → {tag → value}, e.g. {\"A-101\": {\"SHEET_NO\": \"A-101\"}}.",
                },
                "layouts": {
                    "type": "array", "items": {"type": "string"},
                    "description": "Limit to these layouts. Default: all paper layouts.",
                },
                "dry_run": {"type": "boolean", "description": "Preview only. Default true — pass false to commit.", "default": True},
            },
            "required": ["block_name"],
        },
    ),
    types.Tool(
        name="autocad_update_viewport",
        description=(
            "[Pro] Edits a layout viewport (handle from autocad_get_entities with type Viewport, or from "
            "autocad_get_sheet_index): plot scale, lock, on/off, position and size on the sheet, which model "
            "point it shows, and per-viewport layer freeze/thaw. A locked viewport is unlocked for the edit "
            "and re-locked afterwards (unless 'locked' says otherwise)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle": {"type": "string", "description": "Hex handle of the viewport."},
                "scale_denominator": {"type": "number", "description": "100 means 1:100 (preferred way to set scale)."},
                "custom_scale": {"type": "number", "description": "Raw paper-to-model ratio, e.g. 0.01. Ignored if scale_denominator is given."},
                "locked": {"type": "boolean", "description": "Lock or unlock the viewport's display."},
                "on": {"type": "boolean", "description": "Turn the viewport on or off."},
                "center": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "[x, y] of the viewport's center on the sheet (paper units)."},
                "width": {"type": "number", "description": "Viewport width on the sheet (paper units)."},
                "height": {"type": "number", "description": "Viewport height on the sheet (paper units)."},
                "view_center": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "[x, y] model point shown at the viewport center."},
                "freeze_layers": {"type": "array", "items": {"type": "string"}, "description": "Layers to freeze in this viewport only."},
                "thaw_layers": {"type": "array", "items": {"type": "string"}, "description": "Layers to thaw in this viewport."},
            },
            "required": ["handle"],
        },
    ),
    types.Tool(
        name="autocad_manage_layout",
        description=(
            "[Pro] Creates, copies, renames or deletes a layout tab. action=create (name = new layout); "
            "copy (copy_from = existing layout, name = the new copy — keeps its viewports and title block); "
            "rename (name → new_name); delete (name). Delete is a preview unless dry_run=false, and one "
            "Ctrl+Z restores a deleted layout. The Model tab can't be copied, renamed or deleted."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "copy", "rename", "delete"]},
                "name": {"type": "string", "description": "Layout name (new name for create/copy; existing layout for rename/delete)."},
                "new_name": {"type": "string", "description": "[rename] The new name."},
                "copy_from": {"type": "string", "description": "[copy] The layout to copy."},
                "dry_run": {"type": "boolean", "description": "[delete] Preview only. Default true.", "default": True},
            },
            "required": ["action", "name"],
        },
    ),

    # ── Xrefs ────────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_get_xrefs",
        description=(
            "Lists external references: name, stored path, where AutoCAD actually found the file (or that it "
            "didn't), load status (Resolved / Unloaded / FileNotFound...), overlay vs attachment, and insert "
            "count. 'needing_attention' counts xrefs that are unresolved or whose file is missing."
        ),
        inputSchema={"type": "object", "properties": {}, "required": []},
    ),
    types.Tool(
        name="autocad_manage_xref",
        description=(
            "[Pro] Maintains one xref by block name (see autocad_get_xrefs): reload, unload, detach, or "
            "repath (point it at new_path and reload — the fix for a broken path). Detach is a preview "
            "unless dry_run=false. One Ctrl+Z reverses each action."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Xref block name."},
                "action": {"type": "string", "enum": ["reload", "unload", "detach", "repath"]},
                "new_path": {"type": "string", "description": "[repath] New file path for the xref."},
                "dry_run": {"type": "boolean", "description": "[detach] Preview only. Default true.", "default": True},
            },
            "required": ["name", "action"],
        },
    ),

    # ── Transforms ───────────────────────────────────────────────────────

    types.Tool(
        name="autocad_transform_entities",
        description=(
            "[Pro] Copies, rotates, scales, mirrors or offsets one or more entities (by handle) in a single "
            "undo step. Coordinates are in the entity's own space (drawing units in Model Space, paper units "
            "on a layout). operation=copy: offset dx,dy,dz — with count=N it makes N copies spaced at k×offset "
            "(an array). rotate: angle in degrees (counter-clockwise) about base_point. scale: factor about "
            "base_point. mirror: across the line mirror_axis=[x1,y1,x2,y2]; keeps the original unless "
            "erase_source=true. offset: distance for curves (lines, arcs, circles, polylines, splines); give "
            "side_point=[x,y] to choose which side. Copies are full clones, so block attributes come along; "
            "new handles are returned."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {"type": "array", "items": {"type": "string"}, "description": "Hex handles to transform."},
                "operation": {"type": "string", "enum": ["copy", "rotate", "scale", "mirror", "offset"]},
                "dx": {"type": "number"}, "dy": {"type": "number"}, "dz": {"type": "number"},
                "count": {"type": "integer", "description": "[copy] Number of copies (array). Default 1.", "default": 1},
                "angle": {"type": "number", "description": "[rotate] Degrees, counter-clockwise."},
                "base_point": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "[rotate/scale] Pivot [x, y]. Default [0,0]."},
                "factor": {"type": "number", "description": "[scale] Scale factor (> 0)."},
                "mirror_axis": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4, "description": "[mirror] Axis line [x1, y1, x2, y2]."},
                "erase_source": {"type": "boolean", "description": "[mirror] Move the original instead of copying. Default false."},
                "distance": {"type": "number", "description": "[offset] Offset distance."},
                "side_point": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2, "description": "[offset] A point on the side to offset toward."},
            },
            "required": ["handles", "operation"],
        },
    ),

    # ── Measurement ──────────────────────────────────────────────────────

    types.Tool(
        name="autocad_measure_totals",
        description=(
            "Totals of length and (closed shapes only) area per layer — and optionally per entity type — for "
            "lines, arcs, circles, polylines, splines and hatches, with the usual layer/type/block filters. "
            "Answers 'how much wall length is on layer X' or 'total hatched area'. Units are the drawing's."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layer": {"type": "string", "description": "Only this layer."},
                "type": {"type": "string", "description": "Only this entity type (Line, Polyline, Hatch...)."},
                "block_name": {"type": "string", "description": "Only inserts of this block."},
                "include_by_type": {"type": "boolean", "description": "Also break totals down by entity type. Default false."},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_get_closed_areas",
        description=(
            "Lists closed polylines, circles and hatches with their area, perimeter and center, largest first "
            "— e.g. room outlines. Filter by layer/type and min_area; returns the top 'limit' plus the total."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layer": {"type": "string"},
                "type": {"type": "string", "description": "e.g. 'Polyline' to skip hatches and circles."},
                "min_area": {"type": "number", "description": "Ignore shapes smaller than this (drawing units²)."},
                "limit": {"type": "integer", "description": "How many to return. Default 50.", "default": 50},
                "include_hatches": {"type": "boolean", "description": "Default true.", "default": True},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_get_extents",
        description=(
            "Bounding box (min, max, width, height, center) of the matched entities — by handles, or by "
            "layer/type/block/text filters. per_entity=true adds each entity's own box."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handles": {"type": "array", "items": {"type": "string"}},
                "layer": {"type": "string"},
                "type": {"type": "string"},
                "block_name": {"type": "string"},
                "text_contains": {"type": "string"},
                "limit": {"type": "integer", "default": 1000},
                "per_entity": {"type": "boolean", "default": False},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_measure_distance",
        description=(
            "Distance between two entities (handle1, handle2: between the centers of their bounding boxes, "
            "plus the shortest gap between the boxes) or between two points (p1, p2 as [x,y] or [x,y,z])."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "handle1": {"type": "string"}, "handle2": {"type": "string"},
                "p1": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3},
                "p2": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3},
            },
            "required": [],
        },
    ),

    # ── Export ───────────────────────────────────────────────────────────

    types.Tool(
        name="autocad_export_pdf",
        description=(
            "[Pro] Plots layouts to ONE multi-page PDF using AutoCAD's own 'DWG To PDF' device, at each "
            "layout's own paper size and plot settings. layouts = names (default: every paper layout; "
            "'Model' plots Model Space fitted to the page). Writes next to the drawing unless file_path "
            "is given."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layouts": {"type": "array", "items": {"type": "string"}, "description": "Layout names, or ['all'] (default) for every paper layout."},
                "file_path": {"type": "string", "description": "Destination .pdf. Default: next to the DWG (or Documents\\Uchuva Exports)."},
                "model_area": {"type": "string", "enum": ["extents", "display"], "description": "[Model only] What to plot. Default extents."},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="autocad_export_view_image",
        description=(
            "[Pro] Renders a layout (or Model Space) to a PNG and RETURNS THE IMAGE so you can look at the "
            "drawing — use it to visually check results after edits or to read a sheet. layout defaults to "
            "'Model' (plotted to extents; model_area='display' plots the current view instead). Plots "
            "through AutoCAD's PNG device, so it uses the drawing's plot styles."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "layout": {"type": "string", "description": "Layout name or 'Model'. Default 'Model'.", "default": "Model"},
                "width_px": {"type": "integer", "description": "Approximate image width in pixels (nearest available size). Default 1600.", "default": 1600},
                "model_area": {"type": "string", "enum": ["extents", "display"], "default": "extents"},
                "file_path": {"type": "string", "description": "Where to keep the PNG. Default: a temp folder."},
            },
            "required": [],
        },
    ),
]

# Shared definition of the optional 'space' argument, attached below to every tool whose scan or
# create target is a drawing space (everything that used to be hard-wired to Model Space).
_SPACE_PROP = {
    "type": "string",
    "description": (
        "Which drawing space to read/write. Default 'model' (Model Space). Use a layout name from "
        "autocad_get_layouts (e.g. 'Layout1', 'A-101') for paper space, 'current' for whichever tab "
        "is active, 'paper' for the active (or first) layout, or 'all' to cover Model Space plus every "
        "layout (read/filter/replace tools only — not valid for create, zoom, or select). Entity "
        "handles are drawing-wide, so handle-based tools work in any space without this."
    ),
    "default": "model",
}

_SPACE_AWARE_TOOLS = {
    "autocad_get_drawing_info",
    "autocad_get_entity_summary",
    "autocad_get_layers_summary",
    "autocad_get_entities",
    "autocad_count_entities",
    "autocad_select_entities",
    "autocad_get_elements_for_comparison",
    "autocad_export_csv",
    "autocad_create_entity",
    "autocad_zoom_to_entities",
    "autocad_drawing_health",
    "autocad_batch_update_entities",
    "autocad_find_replace_text",
    "autocad_batch_create_entities",
    "autocad_batch_delete_entities",
    "autocad_measure_totals",
    "autocad_get_closed_areas",
    "autocad_get_extents",
}

for _tool in TOOLS:
    if _tool.name in _SPACE_AWARE_TOOLS:
        _tool.inputSchema.setdefault("properties", {})["space"] = _SPACE_PROP

# Optional 'document' argument on every tool that acts on drawing content.
_NO_DOCUMENT_TOOLS = {"autocad_health_check", "autocad_list_documents", "autocad_set_active_document"}
_DOCUMENT_PROP = {
    "type": "string",
    "description": (
        "Which open drawing to act on (file name or full path from autocad_list_documents). Default: the "
        "active drawing. Read tools work on any open drawing; edits, zoom and selection only run on the "
        "active one — switch with autocad_set_active_document."
    ),
}
for _tool in TOOLS:
    if _tool.name not in _NO_DOCUMENT_TOOLS:
        _tool.inputSchema.setdefault("properties", {})["document"] = _DOCUMENT_PROP


# ── MCP prompts (workflows: read vs. write) ───────────────────────────────


_READ_DRAWING_PROMPT_TEXT = """\
You are helping the user with the open AutoCAD drawing via Uchuva MCP (HTTP plugin on port 8767).

Suggested reading workflow:
1. autocad_health_check — confirm AutoCAD and the bridge are up.
2. autocad_get_drawing_info — use include_entity_count=false for a fast snapshot; set true only if you need an exact Model Space entity count.
3. autocad_get_entity_summary — add include_layer_breakdown=true if you need per-layer type counts in one scan.
4. autocad_get_layers / autocad_get_blocks — when you need names, colors, or block lists.
5. autocad_count_entities / autocad_get_entities — filter by layer, type, block_name, or text_contains; paginate with limit/offset or after_handle + return_meta.
6. autocad_get_entity_by_handle — drill into a single entity when you already have a handle.
7. Sheets: autocad_get_layouts lists the layout tabs; pass a layout name as `space` to the read tools above (or space='all') to inspect title blocks, notes, dimensions, and viewports.

On large drawings, avoid unnecessary full scans and combine summaries when possible."""


@server.list_prompts()
async def list_prompts() -> list[types.Prompt]:
    return [
        types.Prompt(
            name="autocad_read_drawing_overview",
            description=(
                "Guided steps to read drawing metadata, summaries, layers/blocks, and entities "
                "using Uchuva CAD MCP tools."
            ),
        ),
        types.Prompt(
            name="autocad_edit_block_attributes_flow",
            description=(
                "Workflow to discover block tags, read values on a specific insert, and update "
                "attribute text by tag (safe editing on large drawings)."
            ),
            arguments=[
                types.PromptArgument(
                    name="block_name_hint",
                    description="Optional block name to mention in the checklist.",
                    required=False,
                ),
            ],
        ),
    ]


@server.get_prompt()
async def get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
    args = arguments or {}
    hint = (args.get("block_name_hint") or "").strip()
    hint_line = hint if hint else "Discover block names with autocad_get_blocks or filtered autocad_get_entities."

    if name == "autocad_read_drawing_overview":
        return types.GetPromptResult(
            description="AutoCAD read workflow via Uchuva MCP.",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=_READ_DRAWING_PROMPT_TEXT),
                ),
            ],
        )

    if name == "autocad_edit_block_attributes_flow":
        text = f"""\
Follow this sequence for block attribute edits:

1. {hint_line}
2. autocad_get_block_attributes(block_name) — list tags, prompts, and defaults for the definition.
3. autocad_get_entities with type BlockReference and block_name (and optional layer/text filters) — collect insert handles from the "handle" field. Title blocks live on layouts: first autocad_get_layouts, then pass space=<layout name> (or 'all', where each row shows its "space").
4. autocad_get_block_reference_attributes(block_handle) — read current tag values for one insert.
5. autocad_update_block_attributes(block_handle, attributes=<object mapping tag to new string>) — only non-constant tags update; check warnings for unknown tags or constant fields.
6. Optionally autocad_select_entities(handles=[...]) so the user sees the insert in AutoCAD.

Always use the BlockReference insert handle from step 3, not nested attribute entity handles."""
        return types.GetPromptResult(
            description="Block insert attribute edit workflow.",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=text),
                ),
            ],
        )

    raise ValueError(f"Unknown prompt: {name}")


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return TOOLS


# ── CSV export helpers ──────────────────────────────────────────────────

_CSV_PRIORITY_COLUMNS = ["handle", "type", "block_name", "layer"]


def _flatten_entity(obj: dict, prefix: str = "") -> dict:
    """Nested dicts (start/end/center/position/...) become dotted columns;
    lists (vertices, ...) become one JSON-string column, since CSV rows are fixed-width."""
    flat: dict = {}
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            flat.update(_flatten_entity(v, prefix=f"{key}."))
        elif isinstance(v, list):
            flat[key] = json.dumps(v, ensure_ascii=False)
        else:
            flat[key] = v
    return flat


def _export_pdf_sheets(path: Path, layouts: Optional[list], model_area: str) -> dict:
    """Export one PDF holding several sheets.

    AutoCAD's multi-sheet plot job rejects a mix of sheets whose layouts use different plotters, or
    Model Space together with paper layouts (eInvalidPlotInfo). A single-sheet plot always works, so
    for more than one sheet each is plotted to its own temporary PDF and the pages are joined here.
    """
    requested = [str(x).strip() for x in (layouts or []) if str(x).strip()]
    if not requested or any(x.lower() == "all" for x in requested):
        info = client.get_layouts()
        if isinstance(info, dict) and info.get("error"):
            return info
        names = [l["name"] for l in (info.get("layouts") or []) if not l.get("is_model")]
    else:
        names = requested

    if len(names) <= 1:
        return client.export_pdf(file_path=str(path), layouts=names or None, model_area=model_area)

    try:
        from pypdf import PdfWriter
    except Exception:  # library missing (very old install): fall back to the single multi-sheet job
        return client.export_pdf(file_path=str(path), layouts=names, model_area=model_area)

    parts_dir = Path(tempfile.gettempdir()) / "Uchuva" / "parts"
    parts: "list[Path]" = []
    media: "list[str]" = []
    try:
        parts_dir.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex[:8]
        for i, name in enumerate(names):
            part = parts_dir / f"{token}_{i}.pdf"
            parts.append(part)
            result = client.export_pdf(file_path=str(part), layouts=[name], model_area=model_area)
            if not isinstance(result, dict) or not result.get("exported"):
                reason = result.get("error") if isinstance(result, dict) else str(result)
                return {"error": f"Could not export layout '{name}': {reason}"}
            media.extend(result.get("media") or [])

        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.unlink()
        writer = PdfWriter()
        for part in parts:
            writer.append(str(part))
        with open(path, "wb") as handle:
            writer.write(handle)
        writer.close()
    except Exception as exc:
        return {"error": f"Could not join the sheet PDFs: {exc}"}
    finally:
        for part in parts:
            for _ in range(5):          # AutoCAD can hold a just-written file for a moment
                try:
                    part.unlink()
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    time.sleep(0.4)

    return {
        "exported": True,
        "file_path": str(path),
        "size_bytes": path.stat().st_size,
        "pages": len(names),
        "layouts": names,
        "media": media,
    }


def _default_export_target() -> "tuple[Path, str]":
    """Directory + filename stem for auto-generated exports: same folder as the open DWG when it
    has been saved (path ends in .dwg); Documents\\Uchuva Exports otherwise — an unsaved new
    drawing's 'path' actually points at the AutoCAD template file it was created from, not a real
    save location, so dropping a CSV there would land inside the AutoCAD install folder."""
    try:
        info = client.get_drawing_info(include_entity_count=False)
        dwg_path = str(info.get("path", ""))
        if dwg_path.lower().endswith(".dwg"):
            p = Path(dwg_path)
            if p.parent.is_dir():
                return p.parent, p.stem
    except (AutoCADConnectionError, AutoCADRequestError):
        pass
    return Path.home() / "Documents" / "Uchuva Exports", "autocad"


def _validate_output_path(path: Path, allowed_exts: "tuple[str, ...]") -> Optional[dict]:
    """Error dict if `path` is not an acceptable place for a tool to write, else None. The path is chosen
    by the AI model (possibly steered by text inside a drawing), so keep it to harmless file types and
    away from system / startup folders and network shares (a UNC path makes Windows send the user's
    credentials to that server). The plugin re-checks this on its side."""
    raw = str(path)
    if raw.startswith("\\\\") or raw.startswith("//"):
        return {"error": "Network (UNC) paths are not allowed; use a local folder."}
    try:
        full = path.resolve()
    except (OSError, RuntimeError):
        return {"error": f"'{raw}' is not a valid file path."}
    if full.suffix.lower() not in allowed_exts:
        return {"error": f"Output files must end in {' or '.join(allowed_exts)} (got '{full.suffix}')."}
    blocked = [
        os.environ.get("WINDIR"), os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramW6432"),
        os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu"),
        os.path.join(os.environ.get("ProgramData", ""), "Microsoft", "Windows", "Start Menu"),
    ]
    low = str(full).lower()
    for b in blocked:
        if b and low.startswith(b.rstrip("\\").lower() + "\\"):
            return {"error": f"Writing into '{b}' is not allowed."}
    return None


_GUMROAD_PURCHASE_URL = "https://uchuva.gumroad.com/l/UchuvaInc_AutoCAD_Claude"


def _require_license() -> Optional[dict]:
    """None if licensed. Otherwise the same-shaped upgrade error the C# side returns for Pro
    routes — used here for autocad_export_csv, which has no dedicated HTTP route to gate
    server-side (it's assembled client-side from the free /entities endpoint)."""
    try:
        health = client.get_health()
    except (AutoCADConnectionError, AutoCADRequestError):
        return None  # let the real call below surface the actual connection error
    if bool(health.get("licensed", False)):
        return None
    if health.get("license_state") == "needs_online_check":
        return {
            "error": "Your license hasn't been verified online for more than 7 days, so Pro features are paused. "
                     "Connect to the internet (the plugin re-checks automatically within moments), then retry.",
            "pro_feature": True,
            "license_check_required": True,
        }
    return {
        "error": "This is a Pro feature. Activate your Uchuva license from the AutoCAD ribbon to use it.",
        "pro_feature": True,
        "upgrade_url": _GUMROAD_PURCHASE_URL,
    }


def _export_csv(
    layer:            str,
    type:             str,
    text_contains:    str,
    block_name:       str,
    include_vertices: bool,
    file_path:        Optional[str],
    max_entities:     int,
) -> dict:
    gate = _require_license()
    if gate is not None:
        return gate

    entities, truncated = client.get_all_entities(
        layer=layer, type=type, text_contains=text_contains, block_name=block_name,
        include_vertices=include_vertices, max_entities=max_entities,
    )
    if not entities:
        return {
            "exported": False,
            "row_count": 0,
            "message": "No entities matched the given filters — nothing exported.",
        }

    rows = [_flatten_entity(e) for e in entities]

    columns = [c for c in _CSV_PRIORITY_COLUMNS if any(c in r for r in rows)]
    extra_columns = sorted({k for r in rows for k in r.keys()} - set(columns))
    columns.extend(extra_columns)

    if file_path:
        path = Path(file_path)
        if not path.suffix:
            path = path.with_suffix(".csv")
        if not path.is_absolute():
            path = Path.home() / "Documents" / path
    else:
        export_dir, stem = _default_export_target()
        now = datetime.now()
        timestamp = f"{now:%Y%m%d_%H%M%S}_{now.microsecond // 1000:03d}"
        path = export_dir / f"{stem}_export_{timestamp}.csv"

    problem = _validate_output_path(path, (".csv",))
    if problem:
        return problem
    path.parent.mkdir(parents=True, exist_ok=True)

    # utf-8-sig so Excel renders non-ASCII correctly (block attribute tags/values are frequently
    # German, e.g. STRASSE/STRAßE, FLÄCHENBEZEICHNUNG).
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns, restval="", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    result = {
        "exported": True,
        "file_path": str(path),
        "row_count": len(rows),
        "column_count": len(columns),
        "columns": columns,
        "truncated": truncated,
    }
    if truncated:
        result["warning"] = (
            f"Row count capped at max_entities={max_entities}; more matching entities exist. "
            "Increase max_entities or narrow filters to export everything."
        )
    return result


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> Sequence[types.TextContent]:
    try:
        result = await asyncio.to_thread(_dispatch_in_space, name, arguments)
        content: list = [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False, indent=2))]

        # autocad_export_view_image hands the rendered PNG back as an image the model can look at.
        if name == "autocad_export_view_image" and isinstance(result, dict) and result.get("exported"):
            try:
                data = Path(result["file_path"]).read_bytes()
                content.append(types.ImageContent(
                    type="image", data=base64.b64encode(data).decode("ascii"), mimeType="image/png"))
            except OSError as exc:
                content.append(types.TextContent(type="text", text=json.dumps({"warning": f"Image written but could not be read back: {exc}"})))
        return content

    except AutoCADConnectionError as exc:
        error = {
            "error": str(exc),
            "help": (
                "1. Open AutoCAD 2024/2025/2026 with a DWG.\n"
                "2. Ensure the plugin is installed at:\n"
                "   %APPDATA%\\Autodesk\\ApplicationPlugins\\Uchuva.AcadMcp.bundle\\\n"
                "3. The AutoCAD command line should show:\n"
                "   'Uchuva CAD MCP active on port 8767.'"
            ),
        }
        return [types.TextContent(type="text", text=json.dumps(error, ensure_ascii=False, indent=2))]

    except AutoCADRequestError as exc:
        # The plugin is reachable and responded — it just rejected this specific request
        # (bad handle, unknown block, validation, ...), so no connection troubleshooting here.
        return [types.TextContent(type="text", text=json.dumps({"error": str(exc)}, ensure_ascii=False))]

    except Exception as exc:
        return [types.TextContent(type="text", text=json.dumps({"error": str(exc)}, ensure_ascii=False))]


def _dispatch_in_space(name: str, args: dict) -> Any:
    """Runs _dispatch with the call's optional 'space' argument attached to every plugin request
    made on this worker thread, then clears it so it can't leak into the next call."""
    space = args.get("space") if name in _SPACE_AWARE_TOOLS else None
    document = None if name in _NO_DOCUMENT_TOOLS else args.get("document")
    client.set_space(space)
    client.set_document(document)
    try:
        return _dispatch(name, args)
    finally:
        client.set_space(None)
        client.set_document(None)


def _dispatch(name: str, args: dict) -> Any:
    if name == "autocad_health_check":
        try:
            health = client.get_health()
            return {"connected": True, "url": client.base_url, "licensed": bool(health.get("licensed", False))}
        except (AutoCADConnectionError, AutoCADRequestError):
            return {"connected": False, "url": client.base_url, "licensed": False}

    if name == "autocad_get_drawing_info":
        raw = args.get("include_entity_count")
        include_ec = True if raw is None else bool(raw)
        return client.get_drawing_info(include_entity_count=include_ec)

    if name == "autocad_get_layers":
        return client.get_layers()

    if name == "autocad_get_blocks":
        raw = args.get("include_entity_counts")
        include_counts = True if raw is None else bool(raw)
        return client.get_blocks(include_entity_counts=include_counts)

    if name == "autocad_get_entity_summary":
        raw = args.get("include_layer_breakdown")
        include_lb = False if raw is None else bool(raw)
        return client.get_entity_summary(include_layer_breakdown=include_lb)

    if name == "autocad_get_layers_summary":
        return client.get_layers_summary()

    if name == "autocad_get_block_attributes":
        block_name = args.get("block_name", "").strip()
        if not block_name:
            return {"error": "Parameter 'block_name' is required."}
        return client.get_block_attribute_defs(block_name)

    if name == "autocad_get_block_reference_attributes":
        block_handle = str(args.get("block_handle", "")).strip()
        if not block_handle:
            return {"error": "Parameter 'block_handle' is required."}
        return client.get_block_reference_attributes(block_handle)

    if name == "autocad_get_entities":
        return client.get_entities(
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            text_contains=args.get("text_contains", ""),
            block_name=args.get("block_name", ""),
            limit=min(int(args.get("limit", 50)), 500),
            offset=max(int(args.get("offset", 0)), 0),
            after_handle=str(args.get("after_handle") or "").strip(),
            include_vertices=bool(args.get("include_vertices", False)),
            return_meta=bool(args.get("return_meta", False)),
        )

    if name == "autocad_count_entities":
        return client.count_entities(
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            text_contains=args.get("text_contains", ""),
            block_name=args.get("block_name", ""),
        )

    if name == "autocad_get_entity_by_handle":
        handle = args.get("handle", "").strip()
        if not handle:
            return {"error": "Parameter 'handle' is required."}
        return client.get_entity_by_handle(handle)

    if name == "autocad_select_entities":
        return client.select_entities(
            handles=args.get("handles") or None,
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            text_contains=args.get("text_contains", ""),
            limit=max(int(args.get("limit", 1000)), 1),
        )

    if name == "autocad_clear_selection":
        return client.clear_selection()

    if name == "autocad_get_elements_for_comparison":
        return client.get_elements_for_comparison(
            layers=args.get("layers", ""),
            block_names=args.get("block_names", ""),
            types=args.get("types", ""),
        )

    if name == "autocad_export_csv":
        return _export_csv(
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            text_contains=args.get("text_contains", ""),
            block_name=args.get("block_name", ""),
            include_vertices=bool(args.get("include_vertices", False)),
            file_path=args.get("file_path"),
            max_entities=max(int(args.get("max_entities", 5000)), 1),
        )

    # ── Writes ─────────────────────────────────────────────────────────────

    if name == "autocad_create_entity":
        entity_type = args.get("entity_type", "").strip().lower()
        if not entity_type:
            return {"error": "Parameter 'entity_type' is required."}
        kwargs = {k: v for k, v in args.items() if k != "entity_type" and v is not None}
        return client.create_entity(entity_type, **kwargs)

    if name == "autocad_create_block_definition":
        block_name = args.get("block_name", "").strip()
        if not block_name:
            return {"error": "Parameter 'block_name' is required."}
        return client.create_block_definition(
            block_name=block_name,
            base_point=args.get("base_point"),
            entities=args.get("entities"),
            attribute_defs=args.get("attribute_defs"),
        )

    if name == "autocad_delete_entity":
        handle = args.get("handle", "").strip()
        if not handle:
            return {"error": "Parameter 'handle' is required."}
        return client.delete_entity(handle)

    if name == "autocad_move_entity":
        handle = args.get("handle", "").strip()
        if not handle:
            return {"error": "Parameter 'handle' is required."}
        dx = float(args.get("dx", 0))
        dy = float(args.get("dy", 0))
        dz = float(args.get("dz", 0))
        return client.move_entity(handle, dx, dy, dz)

    if name == "autocad_update_entity":
        handle = args.get("handle", "").strip()
        if not handle:
            return {"error": "Parameter 'handle' is required."}
        return client.update_entity(
            handle=handle,
            layer=args.get("layer"),
            text=args.get("text"),
            color_index=args.get("color_index"),
            linetype=args.get("linetype"),
            lineweight=args.get("lineweight"),
            linetype_scale=args.get("linetype_scale"),
            text_height=args.get("text_height"),
            rotation=args.get("rotation"),
            scale=args.get("scale"),
            text_style=args.get("text_style"),
        )

    if name == "autocad_update_block_attributes":
        block_handle = str(args.get("block_handle", "")).strip()
        attrs = args.get("attributes")
        if not block_handle:
            return {"error": "Parameter 'block_handle' is required."}
        if not isinstance(attrs, dict):
            return {"error": "Parameter 'attributes' must be an object mapping tags to string values."}
        str_attrs = {str(k): "" if v is None else str(v) for k, v in attrs.items()}
        if not str_attrs:
            return {"error": "attributes must contain at least one tag."}
        return client.update_block_reference_attributes(block_handle, str_attrs)

    if name == "autocad_zoom_to_entities":
        return client.zoom_to_entities(
            handles=args.get("handles") or None,
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            text_contains=args.get("text_contains", ""),
            limit=max(int(args.get("limit", 1000)), 1),
            margin=float(args.get("margin", 0.1)),
            highlight=bool(args.get("highlight", True)),
        )

    if name == "autocad_drawing_health":
        return client.get_drawing_health()

    if name == "autocad_create_layer":
        layer_name = args.get("name", "").strip()
        if not layer_name:
            return {"error": "Parameter 'name' is required."}
        return client.create_layer(
            name=layer_name,
            color_index=args.get("color_index"),
            linetype=args.get("linetype"),
            lineweight=args.get("lineweight"),
            plottable=args.get("plottable"),
            description=args.get("description"),
        )

    if name == "autocad_update_layer":
        layer_name = args.get("name", "").strip()
        if not layer_name:
            return {"error": "Parameter 'name' is required."}
        return client.update_layer(
            name=layer_name,
            new_name=args.get("new_name"),
            color_index=args.get("color_index"),
            linetype=args.get("linetype"),
            lineweight=args.get("lineweight"),
            is_on=args.get("is_on"),
            is_frozen=args.get("is_frozen"),
            is_locked=args.get("is_locked"),
            is_plottable=args.get("is_plottable"),
            description=args.get("description"),
        )

    if name == "autocad_batch_update_entities":
        new_layer = args.get("new_layer")
        new_color_index = args.get("new_color_index")
        if not new_layer and new_color_index is None:
            return {"error": "Specify at least one of 'new_layer' or 'new_color_index'."}
        return client.batch_update_entities(
            handles=args.get("handles") or None,
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            text_contains=args.get("text_contains", ""),
            limit=max(int(args.get("limit", 1000)), 1),
            new_layer=new_layer,
            new_color_index=new_color_index,
        )

    if name == "autocad_rename_layer":
        rename_name = args.get("name", "").strip()
        new_name = args.get("new_name", "").strip()
        if not rename_name or not new_name:
            return {"error": "Both 'name' and 'new_name' are required."}
        return client.rename_layer(rename_name, new_name)

    if name == "autocad_rename_block":
        rename_name = args.get("name", "").strip()
        new_name = args.get("new_name", "").strip()
        if not rename_name or not new_name:
            return {"error": "Both 'name' and 'new_name' are required."}
        return client.rename_block(rename_name, new_name)

    if name == "autocad_rename_linetype":
        rename_name = args.get("name", "").strip()
        new_name = args.get("new_name", "").strip()
        if not rename_name or not new_name:
            return {"error": "Both 'name' and 'new_name' are required."}
        return client.rename_linetype(rename_name, new_name)

    if name == "autocad_rename_text_style":
        rename_name = args.get("name", "").strip()
        new_name = args.get("new_name", "").strip()
        if not rename_name or not new_name:
            return {"error": "Both 'name' and 'new_name' are required."}
        return client.rename_text_style(rename_name, new_name)

    if name == "autocad_rename_dim_style":
        rename_name = args.get("name", "").strip()
        new_name = args.get("new_name", "").strip()
        if not rename_name or not new_name:
            return {"error": "Both 'name' and 'new_name' are required."}
        return client.rename_dim_style(rename_name, new_name)

    if name == "autocad_rename_block_attribute_tag":
        block_name = args.get("block_name", "").strip()
        old_tag = args.get("old_tag", "").strip()
        new_tag = args.get("new_tag", "").strip()
        if not block_name or not old_tag or not new_tag:
            return {"error": "Parameters 'block_name', 'old_tag', and 'new_tag' are all required."}
        return client.rename_block_attribute_tag(block_name, old_tag, new_tag)

    if name == "autocad_find_replace_text":
        find = args.get("find", "")
        if not find:
            return {"error": "Parameter 'find' is required."}
        return client.find_replace_text(
            find=find,
            replace=args.get("replace", ""),
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            case_sensitive=bool(args.get("case_sensitive", False)),
            limit=max(int(args.get("limit", 500)), 1),
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    if name == "autocad_get_layouts":
        return client.get_layouts()

    if name == "autocad_set_current_layout":
        layout = str(args.get("layout", "")).strip()
        if not layout:
            return {"error": "Parameter 'layout' is required."}
        return client.set_current_layout(layout)

    if name == "autocad_list_documents":
        return client.list_documents()

    if name == "autocad_set_active_document":
        document = str(args.get("document", "")).strip()
        if not document:
            return {"error": "Parameter 'document' is required."}
        return client.set_active_document(document)

    if name == "autocad_get_sheet_index":
        return client.get_sheet_index(
            block_name=str(args.get("block_name") or "").strip(),
            text_layers=args.get("text_layers") or None,
            max_text_per_sheet=max(int(args.get("max_text_per_sheet", 60)), 1),
        )

    if name == "autocad_update_sheet_attributes":
        block_name = str(args.get("block_name", "")).strip()
        if not block_name:
            return {"error": "Parameter 'block_name' is required."}
        attrs = args.get("attributes")
        per_layout = args.get("per_layout")
        if not attrs and not per_layout:
            return {"error": "Provide 'attributes' and/or 'per_layout'."}
        if attrs is not None and not isinstance(attrs, dict):
            return {"error": "'attributes' must be an object mapping tags to values."}
        if per_layout is not None and not isinstance(per_layout, dict):
            return {"error": "'per_layout' must be an object mapping layout names to {tag: value} objects."}
        str_attrs = {str(k): "" if v is None else str(v) for k, v in (attrs or {}).items()}
        str_per = {
            str(layout): {str(k): "" if v is None else str(v) for k, v in (vals or {}).items()}
            for layout, vals in (per_layout or {}).items()
        }
        return client.update_sheet_attributes(
            block_name=block_name,
            attributes=str_attrs or None,
            per_layout=str_per or None,
            layouts=args.get("layouts") or None,
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    if name == "autocad_update_viewport":
        handle = str(args.get("handle", "")).strip()
        if not handle:
            return {"error": "Parameter 'handle' is required."}
        fields = {k: args.get(k) for k in (
            "scale_denominator", "custom_scale", "locked", "on", "center", "width", "height",
            "view_center", "freeze_layers", "thaw_layers")}
        return client.update_viewport(handle, **fields)

    if name == "autocad_manage_layout":
        action = str(args.get("action", "")).strip().lower()
        layout_name = str(args.get("name", "")).strip()
        if not action or not layout_name:
            return {"error": "Parameters 'action' and 'name' are required."}
        return client.manage_layout(
            action=action, name=layout_name,
            new_name=str(args.get("new_name") or "").strip(),
            copy_from=str(args.get("copy_from") or "").strip(),
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    if name == "autocad_get_xrefs":
        return client.get_xrefs()

    if name == "autocad_manage_xref":
        xref_name = str(args.get("name", "")).strip()
        action = str(args.get("action", "")).strip().lower()
        if not xref_name or not action:
            return {"error": "Parameters 'name' and 'action' are required."}
        return client.manage_xref(
            name=xref_name, action=action,
            new_path=str(args.get("new_path") or "").strip(),
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    if name == "autocad_transform_entities":
        handles = args.get("handles")
        operation = str(args.get("operation", "")).strip().lower()
        if not isinstance(handles, list) or not handles or not operation:
            return {"error": "Parameters 'handles' (non-empty array) and 'operation' are required."}
        extras = {k: args.get(k) for k in (
            "dx", "dy", "dz", "count", "angle", "base_point", "factor",
            "mirror_axis", "erase_source", "distance", "side_point")}
        return client.transform_entities([str(h).strip() for h in handles], operation, **extras)

    if name == "autocad_measure_totals":
        return client.measure_totals(
            layer=args.get("layer", ""), type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            include_by_type=bool(args.get("include_by_type", False)),
        )

    if name == "autocad_get_closed_areas":
        return client.get_closed_areas(
            layer=args.get("layer", ""), type=args.get("type", ""),
            min_area=float(args.get("min_area", 0) or 0),
            limit=max(int(args.get("limit", 50)), 1),
            include_hatches=True if args.get("include_hatches") is None else bool(args.get("include_hatches")),
        )

    if name == "autocad_get_extents":
        return client.get_extents(
            handles=args.get("handles") or None,
            layer=args.get("layer", ""), type=args.get("type", ""),
            block_name=args.get("block_name", ""), text_contains=args.get("text_contains", ""),
            limit=max(int(args.get("limit", 1000)), 1),
            per_entity=bool(args.get("per_entity", False)),
        )

    if name == "autocad_measure_distance":
        return client.measure_distance(
            handle1=str(args.get("handle1") or "").strip(), handle2=str(args.get("handle2") or "").strip(),
            p1=args.get("p1"), p2=args.get("p2"),
        )

    if name == "autocad_export_pdf":
        gate = _require_license()
        if gate is not None:
            return gate
        export_dir, stem = _default_export_target()
        file_path = args.get("file_path")
        if file_path:
            path = Path(file_path)
            if not path.suffix:
                path = path.with_suffix(".pdf")
            if not path.is_absolute():
                path = Path.home() / "Documents" / path
        else:
            now = datetime.now()
            path = export_dir / f"{stem}_sheets_{now:%Y%m%d_%H%M%S}.pdf"
        problem = _validate_output_path(path, (".pdf",))
        if problem:
            return problem
        return _export_pdf_sheets(
            path,
            args.get("layouts") or None,
            str(args.get("model_area") or "extents"),
        )

    if name == "autocad_export_view_image":
        gate = _require_license()
        if gate is not None:
            return gate
        file_path = args.get("file_path")
        if file_path:
            path = Path(file_path)
            if not path.suffix:
                path = path.with_suffix(".png")
            if not path.is_absolute():
                path = Path.home() / "Documents" / path
        else:
            _, stem = _default_export_target()
            safe_layout = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(args.get("layout") or "Model"))
            now = datetime.now()
            path = Path(tempfile.gettempdir()) / "Uchuva" / "exports" / f"{stem}_{safe_layout}_{now:%Y%m%d_%H%M%S}.png"
        problem = _validate_output_path(path, (".png",))
        if problem:
            return problem
        return client.export_image(
            file_path=str(path),
            layout=str(args.get("layout") or "Model"),
            width_px=max(int(args.get("width_px", 1600)), 200),
            model_area=str(args.get("model_area") or "extents"),
        )

    if name == "autocad_get_linetypes":
        return client.get_linetypes()

    if name == "autocad_get_text_styles":
        return client.get_text_styles()

    if name == "autocad_get_dim_styles":
        return client.get_dim_styles()

    if name == "autocad_batch_create_entities":
        entities = args.get("entities")
        if not isinstance(entities, list) or not entities:
            return {"error": "Parameter 'entities' must be a non-empty array of entity specs."}
        return client.batch_create_entities(entities)

    if name == "autocad_batch_delete_entities":
        return client.batch_delete_entities(
            handles=args.get("handles") or None,
            layer=args.get("layer", ""),
            type=args.get("type", ""),
            block_name=args.get("block_name", ""),
            text_contains=args.get("text_contains", ""),
            limit=max(int(args.get("limit", 1000)), 1),
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    if name == "autocad_purge_unused_elements":
        return client.purge_unused_elements(
            include_layers=bool(args.get("include_layers", True)),
            include_blocks=bool(args.get("include_blocks", True)),
            include_linetypes=bool(args.get("include_linetypes", True)),
            include_text_styles=bool(args.get("include_text_styles", True)),
            dry_run=True if args.get("dry_run") is None else bool(args.get("dry_run")),
        )

    return {"error": f"Unknown tool: {name}"}


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
