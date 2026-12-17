# C-20261026-227: chain-external PS1 preflight guard.
#
# Why this exists: PowerShell 5.1 decodes a .ps1 saved as UTF-8 WITHOUT BOM using the ANSI(GBK)
# codepage. CJK literals then turn into mojibake that swallows quotes/braces, so the script dies
# at PARSE TIME - before any statement runs, which means in-file trap / Start-Transcript capture
# NOTHING (this is exactly how run_prematch_2030.ps1 and run_2100_refresh.ps1 died silently on
# 2026-10-25 / 2026-10-26, 6 seconds in, with no log file and no heartbeat).
#
# The only working defense is OUTSIDE the chain: parse every .ps1 in the scripts dir with the real
# parser (System.Management.Automation.Language.Parser::ParseFile - note PSParser::Tokenize reports
# false negatives on this exact failure mode), abort if any file has errors, and never launch the
# target. The target is launched as a child process so its exit code is propagated faithfully.
#
# This file is intentionally ASCII-ONLY and saved WITH a UTF-8 BOM, so it parses under any codepage.
#
# Usage (Task Scheduler action):
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File "...\scripts\preflight_ps1_guard.ps1"
#                   -Target "...\scripts\run_prematch_2030.ps1"
#
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [string]$ScanDir = ''
)
$ErrorActionPreference = 'Stop'
$guardStamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$logPath = Join-Path $env:TEMP ('ps1_preflight_' + $guardStamp + '.log')

function Write-GuardLog([string]$m) {
    try { Add-Content -LiteralPath $logPath -Value ('[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '] ' + $m) -Encoding utf8 } catch {}
}

if ([string]::IsNullOrWhiteSpace($ScanDir)) { $ScanDir = $PSScriptRoot }
$targetPath = $Target
if (-not [System.IO.Path]::IsPathRooted($targetPath)) { $targetPath = Join-Path $PSScriptRoot $Target }

Write-GuardLog ('preflight start target=' + $targetPath + ' scan=' + $ScanDir)

$failures = @()
$checked = 0
Get-ChildItem -LiteralPath $ScanDir -Filter *.ps1 -File | Sort-Object Name | ForEach-Object {
    $checked++
    $tokens = $null
    $errs = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$tokens, [ref]$errs)
    if ($errs.Count -gt 0) {
        foreach ($er in $errs) {
            $failures += ('{0} L{1} C{2}: {3}' -f $_.Name, $er.Extent.StartLineNumber, $er.Extent.StartColumnNumber, $er.Message)
        }
    }
}
Write-GuardLog ('checked=' + $checked + ' ps1 files, parse_failures=' + $failures.Count)

if ($failures.Count -gt 0) {
    foreach ($f in $failures) { Write-GuardLog ('PARSE-ERROR ' + $f) }
    Write-GuardLog 'ABORT: parse errors found -> target NOT executed'
    $failures | ForEach-Object { Write-Host ('[GUARD] ' + $_) -ForegroundColor Red }
    Write-Host ('[GUARD] abort, log: ' + $logPath) -ForegroundColor Red
    exit 2
}

if (-not (Test-Path -LiteralPath $targetPath)) {
    Write-GuardLog ('ABORT: target not found ' + $targetPath)
    Write-Host ('[GUARD] target not found: ' + $targetPath) -ForegroundColor Red
    exit 2
}

Write-GuardLog 'preflight OK -> launching target'
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = 'powershell.exe'
$psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $targetPath + '"'
$psi.UseShellExecute = $false
$proc = [System.Diagnostics.Process]::Start($psi)
$proc.WaitForExit()
Write-GuardLog ('target exit=' + $proc.ExitCode)
exit $proc.ExitCode
