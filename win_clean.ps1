#Requires -Version 5.1
<#
.SYNOPSIS
    Windows Cleaner - disk audit & safe cleanup (PowerShell CLI).

.DESCRIPTION
    Mirror of the macOS `mac_clean.sh`. Inspects storage usage and safely
    removes caches/junk.

.EXAMPLE
    .\win_clean.ps1 -Audit
    .\win_clean.ps1 -Clean -DryRun
    .\win_clean.ps1 -Clean -Yes
    .\win_clean.ps1 -Deep
#>
[CmdletBinding()]
param(
    [switch]$Audit,
    [switch]$Clean,
    [switch]$Deep,
    [switch]$DryRun,
    [switch]$Yes
)

$ErrorActionPreference = 'SilentlyContinue'

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

function Format-Size {
    param([double]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N2} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N1} MB' -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N0} KB' -f ($Bytes / 1KB)) }
    return ('{0:N0} B' -f $Bytes)
}

function Get-DirSize {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return 0 }
    $sum = 0
    Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue |
        ForEach-Object { $sum += $_.Length }
    return $sum
}

function Write-Header {
    param([string]$Text)
    Write-Host ""
    Write-Host "== $Text " -NoNewline -ForegroundColor Cyan
    Write-Host ("=" * [Math]::Max(0, 60 - $Text.Length)) -ForegroundColor Cyan
}

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-SafeDirs {
    $home_ = [Environment]::GetFolderPath('UserProfile')
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $roaming = [Environment]::GetFolderPath('ApplicationData')
    $temp = [IO.Path]::GetTempPath().TrimEnd('\')
    $win = $env:WINDIR
    return [pscustomobject]@{
        Home    = $home_
        Local   = $local
        Roaming = $roaming
        Temp    = $temp
        Win     = $win
    }
}

# ---------------------------------------------------------------------------
# Target definitions
# ---------------------------------------------------------------------------

function Get-Tier1Targets {
    $d = Get-SafeDirs
    $targets = New-Object System.Collections.Generic.List[object]

    function Add($name, $path, $childrenOnly, $admin, $browser) {
        if (Test-Path -LiteralPath $path) {
            $targets.Add([pscustomobject]@{
                Name = $name; Path = $path; ChildrenOnly = $childrenOnly
                Admin = $admin; Browser = $browser
            })
        }
    }

    foreach ($browser in @(
        @{ Label = 'Chrome'; Root = Join-Path $d.Local 'Google\Chrome\User Data' },
        @{ Label = 'Edge';   Root = Join-Path $d.Local 'Microsoft\Edge\User Data' }
    )) {
        if (-not (Test-Path -LiteralPath $browser.Root)) { continue }
        Get-ChildItem -LiteralPath $browser.Root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile*' } |
            ForEach-Object {
                foreach ($sub in @('Cache', 'Code Cache', 'GPUCache', 'Service Worker')) {
                    Add "$($browser.Label) ($($_.Name)) $sub" (Join-Path $_.FullName $sub) $true $false $browser.Label
                }
            }
    }

    Add 'npm cache'            (Join-Path $d.Local 'npm-cache\_cacache')          $true  $false $null
    Add 'pip cache'            (Join-Path $d.Local 'pip\Cache')                   $true  $false $null
    Add 'uv cache'             (Join-Path $d.Local 'uv\cache')                    $true  $false $null
    Add 'Yarn cache'           (Join-Path $d.Local 'Yarn\Cache')                  $true  $false $null
    Add 'Scoop cache'          (Join-Path $d.Local 'Scoop\cache')                 $true  $false $null
    Add 'pub cache'            (Join-Path $d.Local 'Pub\Cache')                   $true  $false $null
    Add 'npm (AppData)'        (Join-Path $d.Roaming 'npm-cache\_cacache')        $true  $false $null
    Add 'Gradle caches'        (Join-Path $d.Home '.gradle\caches')              $true  $false $null
    Add 'Gradle daemon'        (Join-Path $d.Home '.gradle\daemon')              $true  $false $null
    Add 'HuggingFace cache'    (Join-Path $d.Home '.cache\huggingface')          $true  $false $null
    Add 'VS Code VSIX cache'   (Join-Path $d.Roaming 'Code\CachedExtensionVSIXs') $true $false $null
    Add 'VS Code cache'        (Join-Path $d.Roaming 'Code\Cache')               $true  $false $null
    Add 'VS Code GPU cache'    (Join-Path $d.Roaming 'Code\GPUCache')            $true  $false $null
    Add 'User temp'            $d.Temp                                            $true  $false $null
    Add 'Windows temp'         (Join-Path $d.Win 'Temp')                          $true  $true  $null

    return $targets
}

function Get-Tier2Targets {
    $d = Get-SafeDirs
    $targets = New-Object System.Collections.Generic.List[object]

    function Add($name, $path, $childrenOnly, $admin) {
        if (Test-Path -LiteralPath $path) {
            $targets.Add([pscustomobject]@{
                Name = $name; Path = $path; ChildrenOnly = $childrenOnly
                Admin = $admin; Browser = $null
            })
        }
    }

    Add 'Recycle Bin'          "$env:SystemDrive\`$Recycle.Bin"                   $false $false
    Add 'Windows Update cache' (Join-Path $d.Win 'SoftwareDistribution\Download') $true  $true
    Add 'Windows Prefetch'     (Join-Path $d.Win 'Prefetch')                      $true  $true
    Add 'Windows.old'          "$env:SystemDrive\Windows.old"                     $false $true

    foreach ($root in @('Desktop', 'Downloads', 'Documents')) {
        $base = Join-Path $d.Home $root
        if (-not (Test-Path -LiteralPath $base)) { continue }
        Get-ChildItem -LiteralPath $base -Directory -Recurse -Depth 3 -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -in @('node_modules', '.venv', 'venv', 'build', 'dist', 'target') } |
            ForEach-Object {
                $size = Get-DirSize $_.FullName
                if ($size -gt 25MB) {
                    $targets.Add([pscustomobject]@{
                        Name = "Project $($_.Name) ($($_.Parent.Name))"
                        Path = $_.FullName; ChildrenOnly = $false
                        Admin = $false; Browser = $null
                    })
                }
            }
    }

    return $targets
}

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

function Show-DriveUsage {
    Write-Header 'Drive usage'
    Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
        $used = $_.Size - $_.FreeSpace
        Write-Host ("  {0}  {1} used of {2}  |  {3} free" -f `
            $_.DeviceID, (Format-Size $used), (Format-Size $_.Size), (Format-Size $_.FreeSpace))
    }
}

function Show-CacheBreakdown {
    param($Targets, [string]$Title)
    Write-Header $Title
    $total = 0
    foreach ($t in $Targets) {
        $size = Get-DirSize $t.Path
        $total += $size
        $admin = if ($t.Admin) { ' [admin]' } else { '' }
        Write-Host ("  {0,10}  {1}{2}" -f (Format-Size $size), $t.Name, $admin)
        Write-Host ("              {0}" -f $t.Path) -ForegroundColor DarkGray
    }
    Write-Host ("  {0,10}  TOTAL" -f (Format-Size $total)) -ForegroundColor Yellow
}

function Show-LargeFiles {
    param([int]$ThresholdMB = 150)
    Write-Header "Large files (> $ThresholdMB MB)"
    $d = Get-SafeDirs
    foreach ($root in @('Desktop', 'Downloads', 'Documents')) {
        $base = Join-Path $d.Home $root
        if (-not (Test-Path -LiteralPath $base)) { continue }
        Get-ChildItem -LiteralPath $base -Recurse -File -Force -ErrorAction SilentlyContinue |
            Where-Object { $_.Length -gt ($ThresholdMB * 1MB) } |
            Sort-Object Length -Descending |
            Select-Object -First 20 |
            ForEach-Object {
                Write-Host ("  {0,10}  {1}" -f (Format-Size $_.Length), $_.FullName)
            }
    }
}

# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

function Remove-Target {
    param($Target)
    if ($DryRun) {
        Write-Host ("  [dry-run] would clean: {0}" -f $Target.Path) -ForegroundColor DarkYellow
        return
    }
    if ($Target.ChildrenOnly) {
        Get-ChildItem -LiteralPath $Target.Path -Force -ErrorAction SilentlyContinue |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Remove-Item -LiteralPath $Target.Path -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host ("  cleaned: {0}" -f $Target.Name) -ForegroundColor Green
}

function Invoke-ElevatedRemovals {
    param([object[]]$Targets)
    if (-not $Targets -or $Targets.Count -eq 0) { return }
    if ($DryRun) {
        $Targets | ForEach-Object { Write-Host ("  [dry-run] would clean (admin): {0}" -f $_.Path) -ForegroundColor DarkYellow }
        return
    }
    $lines = foreach ($t in $Targets) {
        if ($t.ChildrenOnly) {
            "Get-ChildItem -LiteralPath '$($t.Path)' -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue"
        } else {
            "Remove-Item -LiteralPath '$($t.Path)' -Recurse -Force -ErrorAction SilentlyContinue"
        }
    }
    $script = ($lines -join "`n")
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
    Write-Host "  Requesting administrator privileges for $($Targets.Count) item(s)..." -ForegroundColor Yellow
    Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', $encoded
}

function Invoke-Clean {
    param($Targets, [string]$Title, [switch]$Interactive)
    Write-Header $Title
    $normal = @(); $admin = @()
    foreach ($t in $Targets) {
        if ($t.Browser -and (Get-Process -Name ($(if ($t.Browser -eq 'Edge') { 'msedge' } else { 'chrome' })) -ErrorAction SilentlyContinue)) {
            Write-Host ("  skip (browser running): {0}" -f $t.Name) -ForegroundColor DarkYellow
            continue
        }
        if ($Interactive -and -not $Yes) {
            $answer = Read-Host ("  Clean '{0}' ({1})? [y/N]" -f $t.Name, (Format-Size (Get-DirSize $t.Path)))
            if ($answer -notmatch '^(y|yes)$') { continue }
        }
        if ($t.Admin) { $admin += $t } else { $normal += $t }
    }
    foreach ($t in $normal) { Remove-Target $t }
    if ($admin.Count -gt 0) {
        if (Test-Admin) { foreach ($t in $admin) { Remove-Target $t } }
        else { Invoke-ElevatedRemovals $admin }
    }
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if (-not ($Audit -or $Clean -or $Deep)) {
    Write-Host "Windows Cleaner - PowerShell CLI" -ForegroundColor Cyan
    Write-Host "Usage:"
    Write-Host "  .\win_clean.ps1 -Audit                 # read-only storage breakdown"
    Write-Host "  .\win_clean.ps1 -Clean [-DryRun] [-Yes]  # safe Tier-1 cache cleanup"
    Write-Host "  .\win_clean.ps1 -Deep  [-DryRun] [-Yes]  # Tier-1 + Tier-2 (prompts)"
    exit 0
}

if ($Audit) {
    Show-DriveUsage
    Show-CacheBreakdown (Get-Tier1Targets) 'Tier-1 cache breakdown'
    Show-CacheBreakdown (Get-Tier2Targets) 'Tier-2 optional breakdown'
    Show-LargeFiles
}

if ($Clean -or $Deep) {
    if ($DryRun) { Write-Host "DRY RUN - nothing will be deleted." -ForegroundColor Yellow }
    if ($Clean) {
        Invoke-Clean (Get-Tier1Targets) 'Tier-1 safe cleanup'
    }
    if ($Deep) {
        Invoke-Clean (Get-Tier1Targets) 'Tier-1 safe cleanup'
        Invoke-Clean (Get-Tier2Targets) 'Tier-2 deep cleanup' -Interactive
    }
}
