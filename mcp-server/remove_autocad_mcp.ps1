#Requires -Version 5.1
<#
.SYNOPSIS
    Removes the Uchuva "uchuva-autocad" entry from claude_desktop_config.json (run by the uninstaller).

.DESCRIPTION
    Reverses what setup_autocad_mcp.ps1 added. Touches ONLY the "uchuva-autocad" key under
    "mcpServers"; every other entry and the rest of the file are left as they are. A .bak backup
    is written before each change. Never fails the uninstall: all errors are swallowed.
#>
Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

$candidates = [System.Collections.Generic.List[string]]::new()
if ($env:CLAUDE_CONFIG_PATH) { $candidates.Add($env:CLAUDE_CONFIG_PATH) }
$candidates.Add((Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'))
$candidates.Add((Join-Path $env:APPDATA 'Anthropic\Claude\claude_desktop_config.json'))
$candidates.Add((Join-Path $env:USERPROFILE '.claude\claude_desktop_config.json'))
$storeBase = Join-Path $env:LOCALAPPDATA 'Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming'
if (Test-Path $storeBase) {
    Get-ChildItem -Path $storeBase -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { $candidates.Add((Join-Path $_.FullName 'claude_desktop_config.json')) }
}

foreach ($path in ($candidates | Select-Object -Unique | Where-Object { $_ -and (Test-Path $_) })) {
    try {
        $raw = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8).Trim()
        if ([string]::IsNullOrWhiteSpace($raw)) { continue }
        $config = $raw | ConvertFrom-Json
        if ($null -eq $config -or $config.PSObject.Properties.Name -notcontains 'mcpServers') { continue }
        if ($null -eq $config.mcpServers -or $config.mcpServers.PSObject.Properties.Name -notcontains 'uchuva-autocad') { continue }

        Copy-Item -Path $path -Destination "$path.bak" -Force
        $config.mcpServers.PSObject.Properties.Remove('uchuva-autocad')
        [System.IO.File]::WriteAllText($path, ($config | ConvertTo-Json -Depth 20), $Utf8NoBom)
    }
    catch { }
}
exit 0
