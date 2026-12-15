# Security policy

## Reporting a vulnerability

Please report security problems **privately** to **info@uchuvalab.com** with the subject "Security". Do not open a
public issue for a vulnerability. Include the product version, your AutoCAD version, and steps to reproduce.

We aim to acknowledge a report within 5 working days.

## How the product is protected

- The connection between the MCP server and the AutoCAD plugin is local only (localhost:8767). The plugin refuses any
  connection whose source or destination is not the computer's own loopback address, refuses browser and cross-origin
  requests, and requires a random per-install access token.
- The Pro license is stored encrypted with Windows DPAPI.
- File exports are restricted to ordinary user folders; system folders and network paths are refused.
- Python dependencies are locked by hash (`mcp-server/uv.lock`).
- Every address the product contacts is declared in the tool manifest.
