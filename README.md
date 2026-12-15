# Uchuva CAD MCP

**Talk to your AutoCAD drawing.** Uchuva CAD MCP connects AutoCAD (2024-2027, full AutoCAD, 64-bit Windows) to AI
assistants such as Claude, Cursor or any MCP-compatible client, so you can inspect and edit your drawings, in Model
Space and in layouts, in plain language.

- **Get it:** on the Autodesk Design and Make Marketplace (search "Uchuva CAD MCP") or on
  [Gumroad](https://uchuva.gumroad.com/l/UchuvaInc_AutoCAD_Claude).
- **Website:** <https://uchuvalab.com> | **Help:** <https://www.uchuvalab.com/help-me-1/uchuva-cad-mcp>

## What is in this repository

This repository is published for **transparency and support**. It holds the local MCP server (Python), the tool
manifest, the documentation and the issue tracker. The AutoCAD plugin itself ships compiled inside the installer; its
source is not published.

| Folder | Contents |
|---|---|
| `mcp-server/` | The local MCP server that your AI assistant starts (56 tools), and its setup scripts |
| `manifest/` | The MCP tool manifest (all 56 tools, their parameters, and every address the product contacts) |
| `docs/` | Documentation, user guide, End User License Agreement, privacy policy |
| `CHANGELOG.md` | Release history |

## How it works

```
AI assistant (Claude Desktop, Cursor, ...)
        |  MCP over stdio
        v
mcp-server/autocad_server.py     (this repository, runs on your computer)
        |  HTTP, localhost only, per-install access token
        v
Uchuva plugin inside AutoCAD     (compiled, installed by the installer)
        |  AutoCAD .NET API
        v
Your open drawing
```

Everything runs on your own computer. The plugin refuses any connection that does not come from the same computer and
requires a per-install access token.

## Free and Pro

- **Free (29 tools):** everything that reads or measures: questions about the drawing, layers and blocks, layouts and
  sheets, the sheet index, measuring, xref listing, selecting and zooming, health checks.
- **Pro (27 tools, license key required):** everything that creates, changes, renames, deletes or exports. One key works
  on up to 5 of your computers. Pro works offline for up to 7 days between license checks.

## Privacy and security in short

- Your drawings are never uploaded. At runtime the only external call is the Pro license check with Gumroad (license key
  and product ID only). The installer downloads the server's Python packages once, at install time.
- All addresses the product contacts are listed in [`manifest/`](manifest/uchuva-cad-mcp-tool-manifest.json).
- Details: [Privacy policy](docs/Privacy-Policy.md), [SECURITY.md](SECURITY.md).

## Support

- **Bug or question:** open an [issue](../../issues) (please follow the template), or email info@uchuvalab.com.
- Please include your AutoCAD version, the plugin version (Windows Settings > Apps) and, if you can, the log file
  `%LOCALAPPDATA%\Uchuva\AcadMcp\acad_mcp.log`. It contains no drawing content.

## License

Copyright (c) 2026 Uchuva Lab S.A.S. All rights reserved. See [LICENSE](LICENSE) and the
[End User License Agreement](docs/EULA.md).
