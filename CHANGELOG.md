# Uchuva CAD MCP — Release history


## v1.8.5 - 2026-12-15
- Refreshed the server's Python packages (mcp 1.30.0 and every dependency): no known security advisories remain. Verified with the real MCP protocol and the full live test suite on AutoCAD.


## v1.8.4 - 2026-12-01
- One Pro license key can now be activated on up to 5 of your computers (it was 1), matching the EULA. Clicking Activated shows how many activations are used, the last online check and how many days Pro works offline. The activation dialog explains the limit and how to move a key.




## v1.8.3 - 2026-11-21
- Security: the local connection now only accepts connections from this computer (loopback), even if a request claims Host: localhost. The license dialog uses the Uchuva icon. The development script setup_autocad_mcp.bat is no longer shipped and is removed on upgrade. Fix: exporting several layouts to one PDF (including Model Space with layouts, or layouts set to different plotters) no longer fails; each sheet is plotted separately and joined (adds the pypdf package).



## v1.8.2 - 2026-11-15
- Renamed to Uchuva CAD MCP; F1 help on the ribbon buttons opens the online help page; installer and uninstaller ask you to close AutoCAD and Claude Desktop first; uninstaller also removes the Claude Desktop entry.




## v1.8.1 - 2026-10-24
- Pro license now works offline for up to 7 days after the last online check, then pauses until verified; license re-checked about once a day; ribbon shows Verify License when paused.


## v1.8.0 - 2026-10-24
- SECURITY: the local bridge now requires a per-install access token and refuses browser/cross-origin requests; export/xref paths restricted; license cache encrypted with Windows DPAPI; Python dependencies pinned. STABILITY: edits wait for AutoCAD to finish starting up and never run from a background thread (this could crash AutoCAD right after launch). FIX: installers built since v1.6.2 did not load in AutoCAD (obfuscation defect); the build now checks this automatically.


## v1.7.0 - 2026-10-24
- Layout (paper space) support on read/edit tools; sheet index, multi-sheet title-block updates, viewport editing, layout management; xref tools; copy/rotate/scale/mirror/offset; measurement tools; PDF and image export (the assistant can see the drawing); multi-drawing support; every write is one AutoCAD undo step; extended entity properties


## v1.6.2 - 2026-09-26
- Fix deprecated IsComponentSelected call (Inno Setup 6.7 rename)


## v1.6.1 - 2026-09-26
- Uninstaller now removes locally stored license/log data automatically


## v1.6.0 - 2026-09-01
- AutoCAD 2027 support (net10.0-windows); ribbon icon theme/DPI fixes; Website button; Add-ins tab panel via CUIX; installer now requires admin elevation


## v1.5.0 - 2026-08-14
- Add free/paid tier split (16 free tools, 17 Pro tools requiring an activated license); add 7 rename tools (layer, block, linetype, text style, dim style, block attribute tag) and find-and-replace text with dry-run safety


## v1.4.0 - 2026-08-09
- Add 5 new AutoCAD tools: zoom-to-entities (visual confirm), layer create/update, batch entity updates, and a drawing-health audit (unused layers, unreferenced blocks, layer-0 usage, explicit colors)


## v1.3.0 - 2026-07-26
- Add license activation: a Gumroad license key is now required to use the plugin. Adds an Activate License button to the Uchuva ribbon tab, gates the HTTP bridge until activated, and periodically re-validates the subscription with Gumroad (every 7 days, offline-safe).


## v1.2.1 - 2026-07-25
- Fix AutoCAD 2026 plugin silently failing to load: PackageContents.xml wrongly required series R26.x for AutoCAD 2026, but AutoCAD 2026 actually reports R25.1 (2025 and 2026 share the R25.x series). Merged the 2025/2026 entries into one correct range.


## v1.2.0 - 2026-07-23
- Fix AutoCAD 2024 plugin load failure (net48/net8.0-windows multi-target); add CSV export tool; add ribbon Connection Status button; misc error-handling fixes


## v1.1.1 - 2026-07-22
- Routine build


## v1.1.0 - 2026-05-05
- English throughout: AutoCAD messages, API errors, MCP tool descriptions, installer wizard, and setup scripts.
- MCP connection errors now expose `help` and `connected` (replacing Spanish `ayuda` / `conectado`).
- `PackageContents.xml` AppVersion aligned with installer (1.1.0).

## v1.0.0 - 2026-05-04
- Initial layout: .NET AutoCAD plugin + Python MCP server.



