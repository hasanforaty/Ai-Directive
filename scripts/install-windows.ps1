# AI Directive — Windows one-file bootstrap.
#
#   Right-click "AI Directive.bat" -> Run as administrator   (or just double-click:
#   the script only asks for elevation when something actually needs installing).
#
# What it does, in order:
#   1. Checks the prerequisites: Python 3.11+, uv, Node.js 18+, Ollama.
#   2. Installs whatever is missing via winget (elevated install phase only).
#   3. Hands off to scripts/launch.py, which installs app dependencies
#      (uv sync / npm install), starts Ollama + backend + frontend, and opens
#      the browser. Re-running is safe — every step is idempotent.
#
# NOTE for maintainers: authored on macOS and syntax-reviewed only — see
# docs/TRACKS.md before changing; verify on a real Windows machine.

param(
    [switch]$InstallOnly,   # internal: the elevated child only installs, then exits
    [switch]$SkipInstall    # skip prerequisite checks entirely and just launch
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

function Write-Step($message) { Write-Host ("-> " + $message) -ForegroundColor Cyan }
function Write-Ok($message)   { Write-Host ("   " + $message) -ForegroundColor Green }
function Write-Warn2($message){ Write-Host ("   " + $message) -ForegroundColor Yellow }

function Update-SessionPath {
    # Tools installed a moment ago aren't on this session's PATH yet.
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user    = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Test-CommandVersion($command, $versionArgs, $pattern) {
    # True when `command` exists AND its version output matches `pattern`.
    # (Catches the Windows Store "python" alias, which exists but opens the Store.)
    $found = Get-Command $command -ErrorAction SilentlyContinue
    if (-not $found) { return $false }
    try {
        $output = & $command $versionArgs 2>&1 | Out-String
        return $output -match $pattern
    } catch {
        return $false
    }
}

function Get-MissingPrerequisites {
    $missing = @()
    # Python 3.11+ (3.1x where x >= 1)
    if (-not (Test-CommandVersion "python" "--version" "Python 3\.(1[1-9]|[2-9][0-9])")) {
        $missing += @{ Name = "Python 3.12"; WingetId = "Python.Python.3.12" }
    }
    if (-not (Get-Command "uv" -ErrorAction SilentlyContinue)) {
        $missing += @{ Name = "uv (Python package manager)"; WingetId = "astral-sh.uv" }
    }
    # Node 18+
    if (-not (Test-CommandVersion "node" "--version" "v(1[89]|[2-9][0-9])\.")) {
        $missing += @{ Name = "Node.js LTS"; WingetId = "OpenJS.NodeJS.LTS" }
    }
    if (-not (Get-Command "ollama" -ErrorAction SilentlyContinue)) {
        $missing += @{ Name = "Ollama (local models; installs GPU support automatically)"; WingetId = "Ollama.Ollama" }
    }
    return $missing
}

function Install-Prerequisites($missing) {
    if (-not (Get-Command "winget" -ErrorAction SilentlyContinue)) {
        Write-Error ("winget is not available. Install 'App Installer' from the Microsoft Store " +
                     "(or update Windows), then re-run this script.")
        exit 1
    }
    foreach ($item in $missing) {
        Write-Step ("Installing " + $item.Name + " ...")
        winget install --id $item.WingetId -e --silent `
            --accept-source-agreements --accept-package-agreements
        if ($LASTEXITCODE -ne 0) {
            Write-Error ("winget failed to install " + $item.Name + " (exit " + $LASTEXITCODE + "). " +
                         "Install it manually, then re-run this script.")
            exit 1
        }
        Write-Ok ($item.Name + " installed")
    }
}

# --- 1. prerequisite phase ----------------------------------------------------

if (-not $SkipInstall) {
    Write-Step "Checking prerequisites (Python, uv, Node.js, Ollama)"
    $missing = @(Get-MissingPrerequisites)
    if ($missing.Count -eq 0) {
        Write-Ok "everything is already installed"
    } else {
        Write-Warn2 ("missing: " + (($missing | ForEach-Object { $_.Name }) -join ", "))
        $isAdmin = ([Security.Principal.WindowsPrincipal] `
                    [Security.Principal.WindowsIdentity]::GetCurrent()
                   ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if ($isAdmin) {
            Install-Prerequisites $missing
        } else {
            # Elevate ONLY the install phase; the app itself runs unelevated.
            Write-Step "Requesting administrator access to install the missing tools"
            $child = Start-Process -FilePath "powershell.exe" -Verb RunAs -Wait -PassThru `
                -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass",
                                "-File", "`"$PSCommandPath`"", "-InstallOnly")
            if ($child.ExitCode -ne 0) {
                Write-Error "the elevated install step failed — see the elevated window for details"
                exit 1
            }
        }
        Update-SessionPath
        $stillMissing = @(Get-MissingPrerequisites)
        if ($stillMissing.Count -gt 0) {
            Write-Warn2 ("still not on PATH: " + (($stillMissing | ForEach-Object { $_.Name }) -join ", "))
            Write-Warn2 "open a NEW terminal (or reboot) and re-run — fresh installs sometimes need a new session"
            exit 1
        }
    }
    if ($InstallOnly) { exit 0 }
}

# --- 2. hand off to the cross-platform launcher --------------------------------

Write-Step "Starting AI Directive (dependencies install on first run — this can take a few minutes)"
Set-Location $RepoRoot
python "scripts\launch.py" @args
exit $LASTEXITCODE
