<#
.SYNOPSIS
    Installs PARMA (Parametric AI Review and Modelling Assistant) for Autodesk Fusion on Windows.

.PARAMETER Mode
    AddIn (default) installs into Fusion's API\AddIns folder.
    Bundle installs PARMA.bundle into %APPDATA%\Autodesk\ApplicationPlugins.

.PARAMETER ZipPath
    Optional path to a downloaded PARMA-v*.zip or PARMA-v*-Bundle.zip archive.
    If omitted, the script checks the current folder and ..\dist\ for a matching zip.
#>
[CmdletBinding()]
param(
    [ValidateSet("AddIn", "Bundle")]
    [string]$Mode = "AddIn",

    [string]$ZipPath = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-TargetZip {
    param([string]$RequestedPath, [string]$InstallMode)

    if ($RequestedPath -and (Test-Path -LiteralPath $RequestedPath)) {
        return (Resolve-Path -LiteralPath $RequestedPath).Path
    }

    $pattern = if ($InstallMode -eq "Bundle") { "PARMA-v*-Bundle.zip" } else { "PARMA-v*.zip" }
    $searchDirs = @($PSScriptRoot, (Split-Path -Parent $PSScriptRoot), (Join-Path (Split-Path -Parent $PSScriptRoot) "dist"))

    foreach ($dir in $searchDirs) {
        if (-not (Test-Path -LiteralPath $dir)) { continue }
        # Wrap pipeline output in @(...) so single-file matches stay an array under Set-StrictMode.
        $candidates = @(
            Get-ChildItem -LiteralPath $dir -Filter $pattern -File | Where-Object {
                if ($InstallMode -eq "Bundle") { $true } else { $_.Name -notlike "*-Bundle.zip" }
            } | Sort-Object LastWriteTime -Descending
        )
        if ($candidates.Count -gt 0) {
            return $candidates[0].FullName
        }
    }

    throw "Could not locate a PARMA zip archive matching '$pattern'. Pass -ZipPath <path-to-zip>."
}

function Resolve-AddInsDir {
    # Autodesk renamed "Autodesk Fusion 360" to "Autodesk Fusion"; check modern path first.
    $fusionModern = Join-Path $env:APPDATA "Autodesk\Autodesk Fusion\API\AddIns"
    $fusionLegacy = Join-Path $env:APPDATA "Autodesk\Autodesk Fusion 360\API\AddIns"

    if (Test-Path -LiteralPath $fusionModern) { return $fusionModern }
    if (Test-Path -LiteralPath $fusionLegacy) { return $fusionLegacy }

    New-Item -ItemType Directory -Path $fusionModern -Force | Out-Null
    return $fusionModern
}

Write-Host "PARMA Installer for Autodesk Fusion (Windows) - Mode: $Mode" -ForegroundColor Cyan
Write-Host "Note: Your local settings in $env:USERPROFILE\.parma will never be modified." -ForegroundColor DarkGray

$resolvedZip = Resolve-TargetZip -RequestedPath $ZipPath -InstallMode $Mode
Write-Host "Using archive: $resolvedZip"

# Remove Zone.Identifier / SmartScreen mark-of-the-web from downloaded zip (use -LiteralPath for [] safety).
try {
    Unblock-File -LiteralPath $resolvedZip -ErrorAction SilentlyContinue
} catch {
    Write-Warning "Unblock-File skipped for archive: $_"
}

$stagingDir = Join-Path ([System.IO.Path]::GetTempPath()) ("parma_install_" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stagingDir -Force | Out-Null

try {
    Expand-Archive -LiteralPath $resolvedZip -DestinationPath $stagingDir -Force

    # Unblock extracted files so Windows/Fusion does not block the add-in on restart.
    Get-ChildItem -LiteralPath $stagingDir -Recurse -File | ForEach-Object {
        try { Unblock-File -LiteralPath $_.FullName -ErrorAction SilentlyContinue } catch {}
    }

    $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"

    if ($Mode -eq "Bundle") {
        $sourceFolder = Join-Path $stagingDir "PARMA.bundle"
        if (-not (Test-Path -LiteralPath (Join-Path $sourceFolder "PackageContents.xml"))) {
            throw "Archive does not contain a valid PARMA.bundle/PackageContents.xml."
        }
        $destBase = Join-Path $env:APPDATA "Autodesk\ApplicationPlugins"
        New-Item -ItemType Directory -Path $destBase -Force | Out-Null
        $destTarget = Join-Path $destBase "PARMA.bundle"
    } else {
        $sourceFolder = Join-Path $stagingDir "PARMA"
        if (-not (Test-Path -LiteralPath (Join-Path $sourceFolder "PARMA.py"))) {
            throw "Archive does not contain a valid PARMA/PARMA.py entry point."
        }
        $destBase = Resolve-AddInsDir
        $destTarget = Join-Path $destBase "PARMA"
    }

    $backupTarget = $null
    if (Test-Path -LiteralPath $destTarget) {
        $backupTarget = "${destTarget}.backup_${timestamp}"
        Write-Host "Backing up existing installation to: $backupTarget" -ForegroundColor Yellow
        Move-Item -LiteralPath $destTarget -Destination $backupTarget
    }

    try {
        Copy-Item -LiteralPath $sourceFolder -Destination $destTarget -Recurse -Force
    } catch {
        # Restore the previous installation if copying the new files fails partway through.
        if (Test-Path -LiteralPath $destTarget) {
            Remove-Item -LiteralPath $destTarget -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($backupTarget -and (Test-Path -LiteralPath $backupTarget)) {
            Move-Item -LiteralPath $backupTarget -Destination $destTarget -ErrorAction SilentlyContinue
        }
        throw
    }

    Write-Host "Installed PARMA to: $destTarget" -ForegroundColor Green

    Write-Host ""
    Write-Host "Next steps:" -ForegroundColor Cyan
    Write-Host "  1. Restart Autodesk Fusion."
    if ($Mode -eq "AddIn") {
        Write-Host "  2. Open Utilities > Add-Ins > Scripts and Add-Ins (Shift+S)."
        Write-Host "  3. Select the Add-Ins tab, click PARMA, and press Run."
    } else {
        Write-Host "  2. Fusion loads ApplicationPlugins bundles automatically on startup."
    }
    Write-Host "  4. Open PARMA Settings to configure your local AI endpoint and API key (~/.parma/config.json)."
}
finally {
    if (Test-Path -LiteralPath $stagingDir) {
        Remove-Item -LiteralPath $stagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
