# Installs, enforces or removes claude_guard (docs/OPS_RUNBOOK.md "Main-session guard"). The owner runs it
# in an administrator PowerShell window.
#   -Action Capture   (default) record what real payloads carry. Blocks nothing.
#   -Action Enforce   refused unless the capture log proves the fields the guard decides on
#   -Action Remove    take the hook away again
[CmdletBinding(PositionalBinding = $false)]
param(
    [ValidateSet('Capture', 'Enforce', 'Remove')][string]$Action = 'Capture',
    [string]$ProjectRoot,
    [string]$PolicyDir = (Join-Path $env:ProgramFiles 'ClaudeCode'),
    [string]$CaptureLog = (Join-Path $env:LOCALAPPDATA 'ClaudeGuard\capture.jsonl')
)

$ErrorActionPreference = 'Stop'

function Stop-With([string]$message) {
    [Console]::Error.WriteLine("NOT DONE: $message")
    exit 1
}

# True only for a settings file this script wrote: hooks and nothing else, every one of them our guard.
function Test-OurSettings([string]$file, [string]$guard) {
    $settings = [IO.File]::ReadAllText($file) | ConvertFrom-Json
    if (@($settings.PSObject.Properties.Name) -join ',' -ne 'hooks') { return $false }
    if (@($settings.hooks.PSObject.Properties.Name) -join ',' -ne 'PreToolUse') { return $false }
    foreach ($entry in @($settings.hooks.PreToolUse)) {
        foreach ($hook in @($entry.hooks)) {
            if (@($hook.args) -notcontains $guard) { return $false }
        }
    }
    return $true
}

function Get-MissingProof([string]$log) {
    if (-not (Test-Path -LiteralPath $log)) { return @("no capture log at $log") }
    $records = @()
    $bad = 0
    foreach ($line in [IO.File]::ReadAllLines($log)) {
        if (-not $line.Trim()) { continue }
        try { $records += ($line | ConvertFrom-Json) } catch { $bad++ }
    }
    if ($bad) { [Console]::Out.WriteLine("Warning: $bad unreadable line(s) in the capture log were not counted.") }
    $inScope = @($records | Where-Object { $_.in_scope -and $_.project_dir_env })
    [Console]::Out.WriteLine("Capture log: $($records.Count) records, $($inScope.Count) in this project with CLAUDE_PROJECT_DIR.")
    $missing = @()
    if (-not $inScope.Count) { $missing += 'no record from this project carried CLAUDE_PROJECT_DIR (project root)' }
    if (-not @($inScope | Where-Object { $_.tool_name -ceq 'Agent' -and -not $_.has_agent_id }).Count) {
        $missing += 'no main-session Agent call without agent_id'
    }
    if (-not @($inScope | Where-Object { $_.has_agent_id -and $_.agent_type -ceq 'developer' }).Count) {
        $missing += "no subagent call with agent_id and agent_type 'developer'"
    }
    return $missing
}

try {
    if (-not $ProjectRoot) { $ProjectRoot = Join-Path $PSScriptRoot '..\..' }
    $ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\')
    $PolicyDir = [IO.Path]::GetFullPath($PolicyDir).TrimEnd('\')
    $settingsFile = Join-Path $PolicyDir 'managed-settings.json'
    $guard = Join-Path $PolicyDir 'guard.ps1'

    if (($PolicyDir + '\').StartsWith($env:ProgramFiles + '\', [StringComparison]::OrdinalIgnoreCase)) {
        $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            Stop-With "this window is not an administrator window, so $PolicyDir cannot be changed."
        }
    }
    if ((Test-Path -LiteralPath $settingsFile) -and -not (Test-OurSettings $settingsFile $guard)) {
        Stop-With "$settingsFile exists and holds settings this script did not write. It was left unchanged."
    }

    if ($Action -eq 'Remove') {
        # Settings first: an enforcing hook whose script is gone blocks every tool call.
        foreach ($file in @($settingsFile, $guard)) {
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file; "Removed $file" }
            else { "Not there: $file" }
        }
        "REMOVED. Close every Claude Code window and open it again."
        exit 0
    }

    $mode = $Action.ToLowerInvariant()
    if ($Action -eq 'Enforce') {
        $missing = @(Get-MissingProof $CaptureLog)
        $missing = @($missing | Where-Object { $_ })
        if ($missing.Count) { Stop-With ("not proven yet: " + ($missing -join '; ') + '. Nothing was changed.') }
    }

    $template = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'managed-settings.json')) | ConvertFrom-Json
    $hook = $template.hooks.PreToolUse[0].hooks[0]
    $hookArgs = @($hook.args)
    $hookArgs[[array]::IndexOf($hookArgs, '-File') + 1] = $guard
    $hookArgs[[array]::IndexOf($hookArgs, '-Root') + 1] = $ProjectRoot
    $hookArgs[[array]::IndexOf($hookArgs, '-Mode') + 1] = $mode
    if ($Action -eq 'Capture') {
        $hookArgs += @('-CaptureLog', $CaptureLog)
        $hook.PSObject.Properties.Remove('onFailure')   # a capture failure must not block anything
        if (Test-Path -LiteralPath $CaptureLog) { Remove-Item -LiteralPath $CaptureLog }
    }
    $hook.args = $hookArgs

    New-Item -ItemType Directory -Force -Path $PolicyDir | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'guard.ps1') -Destination $guard -Force
    $json = $template | ConvertTo-Json -Depth 10
    [IO.File]::WriteAllText($settingsFile, $json, (New-Object Text.UTF8Encoding($false)))
    "INSTALLED in $mode mode for project $ProjectRoot"
    "Close every Claude Code window and open it again."
    exit 0
}
catch {
    Stop-With "$($_.Exception.Message) (install.ps1 line $($_.InvocationInfo.ScriptLineNumber))"
}
