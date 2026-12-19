<#
.SYNOPSIS
  Build a pinned test venv exactly as CI does, then prove its launcher works.
.DESCRIPTION
  Created 2026-12-19 after Scripts\python.exe and pythonw.exe vanished from three venvs at once (2026-12-18 21:30).
  Installs ONLY `pip install -r requirements-dev.txt`, which is what .github/workflows/trading-hvf-tests.yml runs;
  requirements-dev.txt includes requirements.txt, which applies constraints.txt (test_scramp_pin.py). No other install.
  Self-checks: python --version, import pytest, import scramp at the version pinned in constraints.txt.
  Exit 0 = all steps passed. Non-zero = the failing step is named on stderr as "make_test_venv: step '<name>' failed: ...".
.PARAMETER VenvPath
  Required. Where to build the venv (outside OneDrive is safest). Must not already exist.
.PARAMETER BasePython
  Base interpreter. Default is the measured one on this machine (3.13.x); CI uses 3.12 on Linux.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_test_venv.ps1 C:\Users\eahin\venvs\hvf
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$VenvPath,
    [string]$BasePython = 'C:\Users\eahin\AppData\Local\Programs\Python\Python313\python.exe'
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot

function Fail([string]$step, [string]$why) {
    [Console]::Error.WriteLine("make_test_venv: step '$step' failed: $why")
    exit 1
}
function Step([string]$name, [scriptblock]$run) {
    Write-Host "make_test_venv: $name"
    $ErrorActionPreference = 'Continue'   # native stderr (pip warnings) is not a failure; the exit code is
    $out = & $run 2>&1 | Out-String
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 0) { Fail $name "exit $code`n$out" }
    return $out.Trim()
}

if (-not (Test-Path -LiteralPath $BasePython -PathType Leaf)) { Fail 'base interpreter' "not found: $BasePython" }
if (Test-Path -LiteralPath $VenvPath) { Fail 'target' "already exists: $VenvPath (choose a new path; this script never deletes)" }
$req = Join-Path $Repo 'requirements-dev.txt'
$con = Join-Path $Repo 'constraints.txt'
foreach ($f in @($req, $con)) { if (-not (Test-Path -LiteralPath $f)) { Fail 'repo files' "missing: $f" } }
$pin = (Select-String -LiteralPath $con -Pattern '^scramp==(\S+)' | Select-Object -First 1)
if (-not $pin) { Fail 'repo files' 'constraints.txt has no scramp== pin' }
$scrampPin = $pin.Matches[0].Groups[1].Value

Step 'create venv' { & $BasePython -m venv $VenvPath } | Out-Null
$py = Join-Path $VenvPath 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py -PathType Leaf)) { Fail 'create venv' "launcher missing after build: $py" }
Step 'pip install -r requirements-dev.txt (as CI)' { & $py -m pip install -r $req } | Out-Null

$ver = Step 'python --version' { & $py --version }
Write-Host "  $ver"
Step 'import pytest' { & $py -c 'import pytest; print(pytest.__version__)' } | Out-Null
$got = Step 'import scramp (pinned version)' { 'import scramp; from importlib.metadata import version; print(version("scramp"))' | & $py - }
if ($got -ne $scrampPin) { Fail 'import scramp (pinned version)' "installed $got, constraints.txt pins $scrampPin" }
Write-Host "make_test_venv: OK $py (scramp $got)"
exit 0
