#Requires -Version 5.1
<#
.SYNOPSIS
    Registers the Uchuva CAD MCP connector in claude_desktop_config.json.

.DESCRIPTION
    - Detects Claude config file locations on this machine.
    - Adds or updates ONLY the "uchuva-autocad" entry under "mcpServers".
    - Does not remove or alter other mcpServers entries or the rest of the file.
    - Creates a .bak backup before modifying each file.
    - Writes UTF-8 without BOM for Claude compatibility.

.PARAMETER UvPath
    Full path to uv.exe.

.PARAMETER ProjectDir
    Root directory of mcp-server (where pyproject.toml lives).

.PARAMETER ServerPy
    Full path to autocad_server.py.
#>
param(
    [Parameter(Mandatory)] [string] $UvPath,
    [Parameter(Mandatory)] [string] $ProjectDir,
    [Parameter(Mandatory)] [string] $ServerPy
)

Set-StrictMode -Off
$ErrorActionPreference = 'Stop'

# ── UTF-8 without BOM ────────────────────────────────────────────────

$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

# ── Read JSON safely ────────────────────────────────────────────────

function Read-JsonFile {
    param([string] $Path)

    if (-not (Test-Path $Path)) { return $null }

    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8).Trim()
    if ([string]::IsNullOrWhiteSpace($raw)) { return $null }

    try {
        return $raw | ConvertFrom-Json
    }
    catch {
        Write-Warning "  Could not parse JSON at: $Path"
        Write-Warning "  Error: $_"
        return $null
    }
}

# ── Write JSON (no BOM, indented) ─────────────────────────────────

function Write-JsonFile {
    param([string] $Path, [object] $Data)

    $dir = Split-Path $Path
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }

    $json = $Data | ConvertTo-Json -Depth 20
    [System.IO.File]::WriteAllText($Path, $json, $Utf8NoBom)
}

# ── Backup original file ────────────────────────────────────────────

function Backup-File {
    param([string] $Path)

    if (-not (Test-Path $Path)) { return }

    $bakPath = "$Path.bak"
    Copy-Item -Path $Path -Destination $bakPath -Force
    Write-Host "    Backup saved: $bakPath"
}

# ── Locate Claude config files ─────────────────────────────────────

$candidates = [System.Collections.Generic.List[string]]::new()

if ($env:CLAUDE_CONFIG_PATH) {
    $candidates.Add($env:CLAUDE_CONFIG_PATH)
}

$candidates.Add((Join-Path $env:APPDATA  'Claude\claude_desktop_config.json'))
$candidates.Add((Join-Path $env:APPDATA  'Anthropic\Claude\claude_desktop_config.json'))
$candidates.Add((Join-Path $env:USERPROFILE '.claude\claude_desktop_config.json'))

# Microsoft Store install
$storeBase = Join-Path $env:LOCALAPPDATA 'Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming'
if (Test-Path $storeBase) {
    Get-ChildItem -Path $storeBase -Directory -ErrorAction SilentlyContinue |
        ForEach-Object {
            $candidates.Add((Join-Path $_.FullName 'claude_desktop_config.json'))
        }
}

$existing = $candidates |
    Select-Object -Unique |
    Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
    Where-Object { Test-Path $_ }

if ($existing.Count -eq 0) {
    $existing = @((Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'))
    Write-Host "  No existing config found. A new file will be created at:"
    Write-Host "    $($existing[0])"
}

# ── MCP server entry ──────────────────────────────────────────────

$acadEntry = [PSCustomObject]@{
    command = $UvPath
    args    = @('run', '--project', $ProjectDir, 'python', $ServerPy)
}

$updated = 0

foreach ($configPath in $existing) {
    Write-Host ""
    Write-Host "  Processing: $configPath"

    try {
        $config = Read-JsonFile -Path $configPath
        if ($null -eq $config) {
            $config = [PSCustomObject]@{}
        }

        $hasMcpServers = $config.PSObject.Properties.Name -contains 'mcpServers'
        if (-not $hasMcpServers) {
            $config | Add-Member -NotePropertyName 'mcpServers' -NotePropertyValue ([PSCustomObject]@{}) -Force
        }

        if ($null -eq $config.mcpServers) {
            $config.mcpServers = [PSCustomObject]@{}
        }

        $existingMcps = @($config.mcpServers.PSObject.Properties.Name)
        if ($existingMcps.Count -gt 0) {
            Write-Host "    Existing MCP keys (preserved): $($existingMcps -join ', ')"
        }

        Backup-File -Path $configPath

        $config.mcpServers | Add-Member -NotePropertyName 'uchuva-autocad' -NotePropertyValue $acadEntry -Force

        Write-JsonFile -Path $configPath -Data $config

        $savedConfig  = Read-JsonFile -Path $configPath
        $savedMcps    = @($savedConfig.mcpServers.PSObject.Properties.Name)
        Write-Host "    MCP keys in saved file: $($savedMcps -join ', ')"
        Write-Host "    OK: Saved successfully."
        $updated++
    }
    catch {
        Write-Warning "  ERROR updating ${configPath}: $_"
        Write-Warning "  Backup should be at: ${configPath}.bak"
    }
}

Write-Host ""
if ($updated -gt 0) {
    Write-Host "  Configuration updated in $updated file(s)."
} else {
    Write-Host "  WARNING: Could not update any configuration file."
    exit 1
}
