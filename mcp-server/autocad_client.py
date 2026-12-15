"""
autocad_client.py
-----------------
HTTP client for the Uchuva plugin running inside AutoCAD (localhost:8767).
Raises AutoCADConnectionError when AutoCAD or the plugin is not reachable.

Uses httpx.Client with keep-alive to reuse TCP connections between calls.
"""

import os
import threading
from pathlib import Path

import httpx
from typing import Any, Dict, Optional, Union

AUTOCAD_BASE_URL = "http://localhost:8767"
TIMEOUT = 20.0

# The plugin creates this file (random per-install secret) and refuses every request that doesn't
# carry it in X-Uchuva-Token, so only software running as this Windows user can drive the bridge.
TOKEN_HEADER = "X-Uchuva-Token"
TOKEN_PATH = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Uchuva" / "AcadMcp" / "bridge.token"


class AutoCADConnectionError(Exception):
    """Raised when the AutoCAD plugin endpoint is not reachable (network error, timeout)."""


class AutoCADRequestError(Exception):
    """Raised when the plugin responded but rejected the request (bad handle, unknown block, validation, ...)."""


class AutoCADClient:
    def __init__(self, base_url: str = AUTOCAD_BASE_URL, timeout: float = TIMEOUT):
        self.base_url = base_url.rstrip("/")
        self._client  = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
        )
        # Tool calls are dispatched on worker threads, so the drawing space for the call in flight
        # is thread-local rather than a shared attribute.
        self._ctx = threading.local()

    def __del__(self):
        try:
            self._client.close()
        except Exception:
            pass

    def _auth_headers(self, refresh: bool = False) -> Dict[str, str]:
        """Access-token header, re-read from disk when the file changed (AutoCAD may start after us)."""
        try:
            mtime = TOKEN_PATH.stat().st_mtime
            if refresh or getattr(self, "_token_mtime", None) != mtime:
                self._token = TOKEN_PATH.read_text(encoding="ascii").strip()
                self._token_mtime = mtime
        except OSError:
            self._token = ""
            self._token_mtime = None
        token = getattr(self, "_token", "")
        return {TOKEN_HEADER: token} if token else {}

    def set_space(self, space: Optional[str]) -> None:
        """Drawing space for subsequent requests on this thread: None/'' = Model Space (default),
        'current', 'paper', 'all', or a layout name. Sent to the plugin as the 'space' query
        parameter on every request."""
        self._ctx.space = (space or "").strip() or None

    def set_document(self, document: Optional[str]) -> None:
        """Which open drawing subsequent requests on this thread target (file name or full path);
        None/'' = the active drawing. Sent as the 'document' query parameter."""
        self._ctx.document = (document or "").strip() or None

    # ── Transport ───────────────────────────────────────────────────────

    def _request(
        self,
        method: str,
        path:   str,
        params: Optional[Dict[str, Any]] = None,
        json:   Optional[Any]            = None,
    ) -> Any:
        space = getattr(self._ctx, "space", None)
        if space:
            params = {**(params or {}), "space": space}
        document = getattr(self._ctx, "document", None)
        if document:
            params = {**(params or {}), "document": document}
        try:
            r = self._client.request(method, path, params=params, json=json, headers=self._auth_headers())
            if r.status_code == 401:
                # The token may have been regenerated since we cached it; re-read it and try once more.
                r = self._client.request(method, path, params=params, json=json, headers=self._auth_headers(refresh=True))
        except httpx.ConnectError:
            raise AutoCADConnectionError(
                "Cannot connect to AutoCAD. Ensure AutoCAD is running "
                "and the Uchuva AcadMcp plugin is loaded.\n"
                "On startup the command line should show:\n"
                "  'Uchuva CAD MCP active on port 8767.'"
            )
        except httpx.TimeoutException:
            raise AutoCADConnectionError(
                "AutoCAD did not respond in time. The drawing may be busy with another operation."
            )

        data = r.json()
        if isinstance(data, dict) and "error" in data:
            # The plugin responded fine and rejected the request on its own terms —
            # not a reachability problem, so callers shouldn't get connection troubleshooting.
            raise AutoCADRequestError(str(data["error"]))
        return data

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        return self._request("GET", path, params=params)

    # ── Read ───────────────────────────────────────────────────────────────

    def health_check(self) -> bool:
        try:
            self._get("/health")
            return True
        except (AutoCADConnectionError, AutoCADRequestError):
            return False

    def get_health(self) -> Dict:
        """Full /health body, including 'licensed' — unlike health_check(), which discards it."""
        return self._get("/health")

    def get_drawing_info(self, include_entity_count: bool = True) -> Dict:
        params: Dict[str, Any] = {}
        if not include_entity_count:
            params["include_entity_count"] = "false"
        return self._get("/drawing/info", params=params)

    def get_layers(self) -> list:
        return self._get("/drawing/layers")

    def get_layouts(self) -> Dict:
        return self._get("/drawing/layouts")

    def set_current_layout(self, layout: str) -> Dict:
        return self._request("POST", "/view/layout", json={"layout": layout})

    def get_linetypes(self) -> list:
        return self._get("/drawing/linetypes")

    def get_text_styles(self) -> list:
        return self._get("/drawing/textstyles")

    def get_dim_styles(self) -> list:
        return self._get("/drawing/dimstyles")

    def get_blocks(self, include_entity_counts: bool = True) -> list:
        params: Dict[str, Any] = {}
        if not include_entity_counts:
            params["include_entity_counts"] = "false"
        return self._get("/drawing/blocks", params=params)

    def get_layers_summary(self) -> Dict:
        return self._get("/drawing/layers/summary")

    def get_block_attribute_defs(self, block_name: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(block_name, safe="")
        return self._get(f"/drawing/blocks/{encoded}/attributes")

    def get_block_reference_attributes(self, block_insert_handle: str) -> Dict:
        import urllib.parse
        h = urllib.parse.quote(block_insert_handle.strip(), safe="")
        return self._get(f"/entity/{h}/block-attributes")

    def get_entity_summary(self, include_layer_breakdown: bool = False) -> Dict:
        params: Dict[str, Any] = {}
        if include_layer_breakdown:
            params["include_layer_breakdown"] = "true"
        return self._get("/drawing/summary", params=params)

    def get_entities(
        self,
        layer:            str  = "",
        type:             str  = "",
        text_contains:    str  = "",
        block_name:       str  = "",
        limit:            int  = 50,
        offset:           int  = 0,
        after_handle:     str  = "",
        include_vertices: bool = False,
        return_meta:      bool = False,
    ) -> Union[list, Dict[str, Any]]:
        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if layer:            params["layer"]            = layer
        if type:             params["type"]             = type
        if text_contains:    params["text_contains"]    = text_contains
        if block_name:       params["block_name"]       = block_name
        if after_handle:     params["after_handle"]     = after_handle
        if include_vertices: params["include_vertices"] = "true"
        if return_meta:      params["return_meta"]      = "true"
        return self._get("/entities", params=params)

    def get_all_entities(
        self,
        layer:            str  = "",
        type:             str  = "",
        text_contains:    str  = "",
        block_name:       str  = "",
        include_vertices: bool = False,
        max_entities:     int  = 5000,
        page_size:        int  = 200,
    ) -> "tuple[list, bool]":
        """Paginates /entities via after_handle until exhausted or max_entities reached.
        Returns (entities, truncated) — truncated is True only if the cap was hit while
        matching entities still remained."""
        collected: list = []
        after_handle = ""
        while True:
            limit = min(page_size, max_entities - len(collected))
            if limit <= 0:
                return collected, True
            page = self.get_entities(
                layer=layer, type=type, text_contains=text_contains, block_name=block_name,
                limit=limit, after_handle=after_handle, include_vertices=include_vertices,
                return_meta=True,
            )
            collected.extend(page.get("entities", []))
            if not page.get("has_more"):
                return collected, False
            after_handle = page.get("next_after_handle") or ""
            if not after_handle:
                return collected, False

    def count_entities(
        self,
        layer:         str = "",
        type:          str = "",
        text_contains: str = "",
        block_name:    str = "",
    ) -> Dict:
        params: Dict[str, Any] = {}
        if layer:         params["layer"]         = layer
        if type:          params["type"]           = type
        if text_contains: params["text_contains"]  = text_contains
        if block_name:    params["block_name"]     = block_name
        return self._get("/entities/count", params=params)

    def get_entity_by_handle(self, handle: str) -> Dict:
        return self._get(f"/entity/{handle}")

    def select_entities(
        self,
        handles:       Optional[list] = None,
        layer:         str = "",
        type:          str = "",
        block_name:    str = "",
        text_contains: str = "",
        limit:         int = 1000,
    ) -> Dict:
        body: Dict[str, Any] = {}
        if handles:       body["handles"]       = handles
        if layer:         body["layer"]         = layer
        if type:          body["type"]          = type
        if block_name:    body["block_name"]    = block_name
        if text_contains: body["text_contains"] = text_contains
        if limit != 1000: body["limit"]         = limit
        return self._request("POST", "/selection", json=body)

    def clear_selection(self) -> Dict:
        return self._request("DELETE", "/selection")

    def get_elements_for_comparison(
        self,
        layers:      str = "",
        block_names: str = "",
        types:       str = "",
    ) -> Dict:
        params: Dict[str, Any] = {}
        if layers:      params["layers"]      = layers
        if block_names: params["block_names"] = block_names
        if types:       params["types"]       = types
        return self._get("/elements/comparison", params=params)

    def get_drawing_health(self) -> Dict:
        return self._get("/drawing/health")

    # ── Write ─────────────────────────────────────────────────────────────

    def zoom_to_entities(
        self,
        handles:       Optional[list] = None,
        layer:         str  = "",
        type:          str  = "",
        block_name:    str  = "",
        text_contains: str  = "",
        limit:         int  = 1000,
        margin:        float = 0.1,
        highlight:     bool  = True,
    ) -> Dict:
        body: Dict[str, Any] = {}
        if handles:       body["handles"]       = handles
        if layer:         body["layer"]         = layer
        if type:          body["type"]          = type
        if block_name:    body["block_name"]    = block_name
        if text_contains: body["text_contains"] = text_contains
        if limit != 1000: body["limit"]         = limit
        if margin != 0.1: body["margin"]        = margin
        if not highlight: body["highlight"]     = highlight
        return self._request("POST", "/view/zoom", json=body)

    def create_layer(
        self,
        name:        str,
        color_index: Optional[int]  = None,
        linetype:    Optional[str]  = None,
        lineweight:  Optional[int]  = None,
        plottable:   Optional[bool] = None,
        description: Optional[str]  = None,
    ) -> Dict:
        body: Dict[str, Any] = {"name": name}
        if color_index is not None: body["color_index"] = color_index
        if linetype:                 body["linetype"]    = linetype
        if lineweight is not None:  body["lineweight"]  = lineweight
        if plottable is not None:   body["plottable"]   = plottable
        if description is not None: body["description"] = description
        return self._request("POST", "/drawing/layers", json=body)

    def update_layer(
        self,
        name:         str,
        new_name:     Optional[str]  = None,
        color_index:  Optional[int]  = None,
        linetype:     Optional[str]  = None,
        lineweight:   Optional[int]  = None,
        is_on:        Optional[bool] = None,
        is_frozen:    Optional[bool] = None,
        is_locked:    Optional[bool] = None,
        is_plottable: Optional[bool] = None,
        description:  Optional[str]  = None,
    ) -> Dict:
        body: Dict[str, Any] = {}
        if new_name      is not None: body["new_name"]      = new_name
        if color_index  is not None: body["color_index"]  = color_index
        if linetype     is not None: body["linetype"]     = linetype
        if lineweight    is not None: body["lineweight"]   = lineweight
        if is_on         is not None: body["is_on"]         = is_on
        if is_frozen      is not None: body["is_frozen"]      = is_frozen
        if is_locked      is not None: body["is_locked"]      = is_locked
        if is_plottable   is not None: body["is_plottable"]   = is_plottable
        if description    is not None: body["description"]    = description
        import urllib.parse
        encoded = urllib.parse.quote(name, safe="")
        return self._request("PATCH", f"/drawing/layers/{encoded}", json=body)

    def rename_layer(self, name: str, new_name: str) -> Dict:
        return self.update_layer(name=name, new_name=new_name)

    def batch_update_entities(
        self,
        handles:         Optional[list] = None,
        layer:           str = "",
        type:            str = "",
        block_name:      str = "",
        text_contains:   str = "",
        limit:           int = 1000,
        new_layer:       Optional[str] = None,
        new_color_index: Optional[int] = None,
    ) -> Dict:
        body: Dict[str, Any] = {}
        if handles:                    body["handles"]         = handles
        if layer:                      body["layer"]           = layer
        if type:                       body["type"]            = type
        if block_name:                 body["block_name"]      = block_name
        if text_contains:              body["text_contains"]   = text_contains
        if limit != 1000:              body["limit"]           = limit
        if new_layer is not None:      body["new_layer"]       = new_layer
        if new_color_index is not None: body["new_color_index"] = new_color_index
        return self._request("PATCH", "/entities/batch", json=body)

    def rename_block(self, name: str, new_name: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(name, safe="")
        return self._request("PATCH", f"/drawing/blocks/{encoded}", json={"new_name": new_name})

    def rename_linetype(self, name: str, new_name: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(name, safe="")
        return self._request("PATCH", f"/drawing/linetypes/{encoded}", json={"new_name": new_name})

    def rename_text_style(self, name: str, new_name: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(name, safe="")
        return self._request("PATCH", f"/drawing/textstyles/{encoded}", json={"new_name": new_name})

    def rename_dim_style(self, name: str, new_name: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(name, safe="")
        return self._request("PATCH", f"/drawing/dimstyles/{encoded}", json={"new_name": new_name})

    def rename_block_attribute_tag(self, block_name: str, old_tag: str, new_tag: str) -> Dict:
        import urllib.parse
        encoded = urllib.parse.quote(block_name, safe="")
        return self._request(
            "PATCH",
            f"/drawing/blocks/{encoded}/attributes",
            json={"old_tag": old_tag, "new_tag": new_tag},
        )

    def find_replace_text(
        self,
        find:           str,
        replace:        str  = "",
        layer:          str  = "",
        type:           str  = "",
        block_name:     str  = "",
        case_sensitive: bool = False,
        limit:          int  = 500,
        dry_run:        bool = True,
    ) -> Dict:
        body: Dict[str, Any] = {"find": find, "replace": replace, "dry_run": dry_run}
        if layer:          body["layer"]          = layer
        if type:           body["type"]           = type
        if block_name:      body["block_name"]     = block_name
        if case_sensitive:  body["case_sensitive"] = case_sensitive
        if limit != 500:    body["limit"]          = limit
        return self._request("POST", "/entities/find-replace", json=body)

    def create_entity(self, entity_type: str, **kwargs) -> Dict:
        body = {"entity_type": entity_type, **{k: v for k, v in kwargs.items() if v is not None}}
        return self._request("POST", "/entities", json=body)

    def create_block_definition(
        self,
        block_name:     str,
        base_point:     Optional[list] = None,
        entities:       Optional[list] = None,
        attribute_defs: Optional[list] = None,
    ) -> Dict:
        body: Dict[str, Any] = {"block_name": block_name}
        if base_point:     body["base_point"]     = base_point
        if entities:       body["entities"]       = entities
        if attribute_defs: body["attribute_defs"] = attribute_defs
        return self._request("POST", "/blocks", json=body)

    def delete_entity(self, handle: str) -> Dict:
        return self._request("DELETE", f"/entity/{handle}")

    def update_entity(
        self,
        handle:         str,
        layer:          Optional[str]   = None,
        text:           Optional[str]   = None,
        color_index:    Optional[int]   = None,
        linetype:       Optional[str]   = None,
        lineweight:     Optional[int]   = None,
        linetype_scale: Optional[float] = None,
        text_height:    Optional[float] = None,
        rotation:       Optional[float] = None,
        scale:          Optional[float] = None,
        text_style:     Optional[str]   = None,
    ) -> Dict:
        fields = {
            "layer": layer, "text": text, "color_index": color_index, "linetype": linetype,
            "lineweight": lineweight, "linetype_scale": linetype_scale, "text_height": text_height,
            "rotation": rotation, "scale": scale, "text_style": text_style,
        }
        body: Dict[str, Any] = {k: v for k, v in fields.items() if v is not None}
        return self._request("PATCH", f"/entity/{handle}", json=body)

    def update_block_reference_attributes(self, block_insert_handle: str, attributes: Dict[str, str]) -> Dict:
        import urllib.parse
        h = urllib.parse.quote(block_insert_handle.strip(), safe="")
        return self._request(
            "PATCH",
            f"/entity/{h}/block-attributes",
            json={"attributes": attributes},
        )

    def move_entity(self, handle: str, dx: float, dy: float, dz: float = 0.0) -> Dict:
        return self._request("POST", f"/entity/{handle}/move", json={"dx": dx, "dy": dy, "dz": dz})

    def batch_create_entities(self, entities: list) -> Dict:
        return self._request("POST", "/entities/batch-create", json={"entities": entities})

    def batch_delete_entities(
        self,
        handles:       Optional[list] = None,
        layer:         str  = "",
        type:          str  = "",
        block_name:    str  = "",
        text_contains: str  = "",
        limit:         int  = 1000,
        dry_run:       bool = True,
    ) -> Dict:
        body: Dict[str, Any] = {"dry_run": dry_run}
        if handles:       body["handles"]       = handles
        if layer:         body["layer"]         = layer
        if type:          body["type"]          = type
        if block_name:    body["block_name"]    = block_name
        if text_contains: body["text_contains"] = text_contains
        if limit != 1000: body["limit"]         = limit
        return self._request("DELETE", "/entities/batch", json=body)

    def purge_unused_elements(
        self,
        include_layers:     bool = True,
        include_blocks:     bool = True,
        include_linetypes:  bool = True,
        include_text_styles: bool = True,
        dry_run:            bool = True,
    ) -> Dict:
        body = {
            "include_layers":      include_layers,
            "include_blocks":      include_blocks,
            "include_linetypes":   include_linetypes,
            "include_text_styles": include_text_styles,
            "dry_run":             dry_run,
        }
        return self._request("POST", "/drawing/purge", json=body)

    # ── Documents ─────────────────────────────────────────────────────────

    def list_documents(self) -> Dict:
        return self._get("/documents")

    def set_active_document(self, document: str) -> Dict:
        return self._request("POST", "/documents/active", json={"document": document})

    # ── Sheets / layouts / viewports ─────────────────────────────────────

    def get_sheet_index(self, block_name: str = "", text_layers: Optional[list] = None, max_text_per_sheet: int = 60) -> Dict:
        params: Dict[str, Any] = {}
        if block_name:               params["block_name"]         = block_name
        if text_layers:              params["text_layers"]        = ",".join(text_layers)
        if max_text_per_sheet != 60: params["max_text_per_sheet"] = max_text_per_sheet
        return self._get("/sheets/index", params=params)

    def update_sheet_attributes(
        self,
        block_name: str,
        attributes: Optional[Dict[str, str]] = None,
        per_layout: Optional[Dict[str, Dict[str, str]]] = None,
        layouts:    Optional[list] = None,
        dry_run:    bool = True,
    ) -> Dict:
        body: Dict[str, Any] = {"block_name": block_name, "dry_run": dry_run}
        if attributes: body["attributes"] = attributes
        if per_layout: body["per_layout"] = per_layout
        if layouts:    body["layouts"]    = layouts
        return self._request("PATCH", "/sheets/attributes", json=body)

    def update_viewport(self, handle: str, **fields) -> Dict:
        body = {k: v for k, v in fields.items() if v is not None}
        return self._request("PATCH", f"/viewport/{handle}", json=body)

    def manage_layout(
        self, action: str, name: str, new_name: str = "", copy_from: str = "", dry_run: bool = True
    ) -> Dict:
        body: Dict[str, Any] = {"action": action, "name": name, "dry_run": dry_run}
        if new_name:  body["new_name"]  = new_name
        if copy_from: body["copy_from"] = copy_from
        return self._request("POST", "/layouts/manage", json=body)

    # ── Xrefs ─────────────────────────────────────────────────────────────

    def get_xrefs(self) -> Dict:
        return self._get("/xrefs")

    def manage_xref(self, name: str, action: str, new_path: str = "", dry_run: bool = True) -> Dict:
        body: Dict[str, Any] = {"name": name, "action": action, "dry_run": dry_run}
        if new_path: body["new_path"] = new_path
        return self._request("POST", "/xrefs/manage", json=body)

    # ── Transforms ────────────────────────────────────────────────────────

    def transform_entities(self, handles: list, operation: str, **params) -> Dict:
        body: Dict[str, Any] = {"handles": handles, "operation": operation}
        body.update({k: v for k, v in params.items() if v is not None})
        return self._request("POST", "/entities/transform", json=body)

    # ── Measurement ───────────────────────────────────────────────────────

    def measure_totals(self, layer: str = "", type: str = "", block_name: str = "", include_by_type: bool = False) -> Dict:
        params: Dict[str, Any] = {}
        if layer:           params["layer"]           = layer
        if type:            params["type"]            = type
        if block_name:      params["block_name"]      = block_name
        if include_by_type: params["include_by_type"] = "true"
        return self._get("/measure/totals", params=params)

    def get_closed_areas(self, layer: str = "", type: str = "", min_area: float = 0.0, limit: int = 50, include_hatches: bool = True) -> Dict:
        params: Dict[str, Any] = {"limit": limit}
        if layer:                params["layer"]           = layer
        if type:                 params["type"]            = type
        if min_area:             params["min_area"]        = min_area
        if not include_hatches:  params["include_hatches"] = "false"
        return self._get("/measure/areas", params=params)

    def get_extents(
        self,
        handles:       Optional[list] = None,
        layer:         str  = "",
        type:          str  = "",
        block_name:    str  = "",
        text_contains: str  = "",
        limit:         int  = 1000,
        per_entity:    bool = False,
    ) -> Dict:
        params: Dict[str, Any] = {}
        if handles:       params["handles"]       = ",".join(handles)
        if layer:         params["layer"]         = layer
        if type:          params["type"]          = type
        if block_name:    params["block_name"]    = block_name
        if text_contains: params["text_contains"] = text_contains
        if limit != 1000: params["limit"]         = limit
        if per_entity:    params["per_entity"]    = "true"
        return self._get("/measure/extents", params=params)

    def measure_distance(
        self,
        handle1: str = "", handle2: str = "",
        p1: Optional[list] = None, p2: Optional[list] = None,
    ) -> Dict:
        params: Dict[str, Any] = {}
        if handle1: params["handle1"] = handle1
        if handle2: params["handle2"] = handle2
        if p1:      params["p1"]      = ",".join(str(v) for v in p1)
        if p2:      params["p2"]      = ",".join(str(v) for v in p2)
        return self._get("/measure/distance", params=params)

    # ── Export (plot to file) ─────────────────────────────────────────────

    def export_pdf(self, file_path: str, layouts: Optional[list] = None, model_area: str = "extents") -> Dict:
        return self._request("POST", "/export/pdf", json={
            "file_path": file_path, "layouts": layouts or ["all"], "model_area": model_area})

    def export_image(self, file_path: str, layout: str = "Model", width_px: int = 1600, model_area: str = "extents") -> Dict:
        return self._request("POST", "/export/image", json={
            "file_path": file_path, "layout": layout, "width_px": width_px, "model_area": model_area})
