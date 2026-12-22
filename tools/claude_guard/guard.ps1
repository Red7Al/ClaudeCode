# claude_guard: PreToolUse hook (ChangeRequests P-72). Windows PowerShell 5.1.
# install.ps1 copies this file into C:\Program Files\ClaudeCode and managed-settings.json runs THAT copy, so
# editing the repository copy changes nothing until the owner installs it again.
#
# Answers to Claude Code:
#   exit 0, no output          no decision; the normal permission rules still apply (never "allow")
#   exit 0, deny JSON          the tool call is refused with the reason
#   exit 2, cause on stderr    the guard could not judge the call, so it is blocked (enforce mode)
# -Mode capture never blocks and never denies; it records which identity fields a real payload carries.
param(
    [string]$Root,
    [string]$Mode = 'enforce',
    [string]$CaptureLog
)

$ErrorActionPreference = 'Stop'

$MainTools = @('Agent', 'Read', 'Grep', 'Glob', 'SendMessage', 'ToolSearch', 'SendFeedback', 'AskUserQuestion')
$ReadOnlyTools = @('Read', 'Grep', 'Glob', 'ToolSearch', 'SendMessage', 'SubagentHandback')
# The names in .claude/agents (test_claude_guard.py fails if the two differ).
$ListedAgents = @(
    'architect', 'cloud-engineer', 'cyber-team', 'data-quality', 'database-architect', 'developer', 'github-specialist',
    'ig-integration', 'instrument-master', 'operations-manager', 'operator', 'platform-team', 'postgres', 'product-owner',
    'project-manager', 'quant-dev', 'reliability', 'security', 'security-architect', 'systems-architect',
    'test-specialist', 'ui-sme', 'ux-sme')
# Owner 2026-12-21: the git SME is the only agent that commits or pushes (the developer authors, never commits).
$CommitAgents = @('github-specialist')
$WriteTools = @('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
$ShellTools = @('Bash', 'PowerShell', 'Monitor')

function Deny([string]$reason) {
    $answer = @{ hookSpecificOutput = @{
            hookEventName            = 'PreToolUse'
            permissionDecision       = 'deny'
            permissionDecisionReason = "claude_guard (P-72): $reason"
        }
    }
    [Console]::Out.Write(($answer | ConvertTo-Json -Compress -Depth 4))
    exit 0
}

function Get-FullDir([string]$path) {
    $p = $path -replace '/', '\'
    if ($p -match '^\\([a-zA-Z])(\\|$)') { $p = $Matches[1] + ':\' + $p.Substring($Matches[0].Length) }
    return [IO.Path]::GetFullPath($p).TrimEnd('\')
}

function Test-UnderRoot([string]$dir) {
    $d = Get-FullDir $dir
    $r = Get-FullDir $Root
    return $d.Equals($r, [StringComparison]::OrdinalIgnoreCase) -or
        $d.StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)
}

# A file-tool path: is it inside .claude (project or user) or the managed policy folder?
function Test-ProtectedPath([string]$path, [string]$cwd) {
    $p = $path -replace '/', '\'
    if ($p -match '^~') { $p = $env:USERPROFILE + $p.Substring(1) }
    if ($p -match '^\\([a-zA-Z])\\') { $p = $Matches[1] + ':\' + $p.Substring(3) }
    if (-not [IO.Path]::IsPathRooted($p)) {
        if (-not $cwd) { throw "relative file path '$path' and the payload has no cwd to resolve it" }
        $p = [IO.Path]::Combine($cwd, $p)
    }
    $full = [IO.Path]::GetFullPath($p)
    $norm = (($full -split '\\') | ForEach-Object { $_.TrimEnd(' ', '.') }) -join '\'
    if ($norm -match '(^|\\)(\.claude|claude~\d)(\\|$)') { return $true }
    if ($norm -match '(^|\\)(program files|progra~\d)\\claudecode(\\|$)') { return $true }
    if ($env:CLAUDE_CONFIG_DIR) {
        $config = Get-FullDir $env:CLAUDE_CONFIG_DIR
        if (($norm + '\').StartsWith($config + '\', [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    return $false
}

# A shell command: does it name a protected folder AND contain something that writes? Text matching, so
# best effort: a path built from variables, or a cd followed by a relative path, is not seen.
function Test-ProtectedShellWrite([string]$command) {
    $c = $command -replace '/', '\'
    $names = ($c -match '(?<![\w-])\.claude(?![\w.-])') -or ($c -match 'claude~\d') -or
        ($c -match '(program\\? ?files|progra~\d)["''}\)]?[\\ ]+["'']?claudecode')
    if (-not $names) { return $false }
    $w = $command -replace '\d?>&\d', ' ' -replace '(\d|&)?>>?\s*(/dev/null|\$null|NUL\b)', ' '
    $verbs = 'rm|mv|cp|tee|touch|mkdir|rmdir|ln|dd|truncate|install|chmod|chown|icacls|takeown|robocopy|xcopy|' +
        'del|erase|copy|move|ren|rd|md|ri|mi|ni|sc|ac|' +
        'Set-Content|Add-Content|Out-File|Clear-Content|Set-Item|New-Item|Remove-Item|Move-Item|Copy-Item|' +
        'Rename-Item|Set-ItemProperty|Set-Acl|Expand-Archive|Tee-Object'
    return ($w -match '>') -or
        ($w -match "(?<![\w.-])($verbs)(?![\w.-])") -or
        ($w -match '(?<![\w-])(sed|perl)\b[^|;&]*\s-[a-z]*i') -or
        ($w -match '(?<![\w-])git\b[^|;&]*\s(checkout|restore|clean|reset|stash|apply|mv|rm|pull|merge)(?![\w-])') -or
        ($w -match 'WriteAll|AppendAll|::(Delete|Move|Copy|Create)|write_text|write_bytes|writeFile|unlink|rmtree|shutil\.|os\.(remove|rename|replace)|open\([^)]*,\s*[''"][wax]')
}

function Test-CommitOrPush([string]$command) {
    $c = $command -replace '[\\`]\r?\n', ' '
    $value = '("[^"]*"|''[^'']*''|\S+)'
    $option = "(-c\s+$value|--(git-dir|work-tree|namespace)\s+$value|--?[\w-]+(=$value)?)"
    return $c -match "(?<![\w.-])git(\.exe)?[`"']?(\s+$option)*\s+[`"']?(commit|push)(?![\w-])"
}

function Write-CaptureRecord($payload, [bool]$inScope) {
    $record = [ordered]@{
        time            = (Get-Date).ToUniversalTime().ToString('o')
        hook_event_name = $payload.hook_event_name
        tool_name       = $payload.tool_name
        has_agent_id    = [bool]$payload.agent_id
        agent_type      = $payload.agent_type
        project_dir_env = $env:CLAUDE_PROJECT_DIR
        cwd             = $payload.cwd
        in_scope        = $inScope
        payload_fields  = @($payload.PSObject.Properties.Name)
    }
    # Names and identity fields only. tool_input is never written: it can hold secrets.
    if (-not $CaptureLog) { $script:CaptureLog = Join-Path $env:LOCALAPPDATA 'ClaudeGuard\capture.jsonl' }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $CaptureLog) | Out-Null
    $line = ($record | ConvertTo-Json -Compress -Depth 4) + "`n"
    for ($try = 1; ; $try++) {
        try { [IO.File]::AppendAllText($CaptureLog, $line); return }
        catch [IO.IOException] {
            if ($try -ge 20) { throw }
            Start-Sleep -Milliseconds 50
        }
    }
}

try {
    if ($Mode -ne 'enforce' -and $Mode -ne 'capture') { throw "unknown -Mode '$Mode'" }
    if (-not $Root -or $Root -notmatch '^[a-zA-Z]:[\\/]') { throw "-Root is not an absolute folder: '$Root'" }

    # Another project is left alone before its input is even read.
    if ($Mode -eq 'enforce' -and $env:CLAUDE_PROJECT_DIR -and -not (Test-UnderRoot $env:CLAUDE_PROJECT_DIR)) { exit 0 }

    $reader = New-Object IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
    $text = $reader.ReadToEnd()
    if (-not $text.Trim()) { throw 'the hook input on stdin was empty' }
    $payload = $text | ConvertFrom-Json

    $project = $env:CLAUDE_PROJECT_DIR
    if (-not $project) { $project = $payload.cwd }
    if (-not $project) { throw 'neither CLAUDE_PROJECT_DIR nor cwd is present, so the project is unknown' }
    $inScope = Test-UnderRoot $project

    if ($Mode -eq 'capture') { Write-CaptureRecord $payload $inScope; exit 0 }
    if (-not $inScope) { exit 0 }

    $tool = $payload.tool_name
    if ($tool -isnot [string] -or -not $tool) { throw 'the hook input has no tool_name' }

    if (-not $payload.agent_id) {
        if ($MainTools -ccontains $tool) { exit 0 }
        Deny ("CLAUDE.md Rule 2 and 2a: the main session does no work itself, so '$tool' is refused. " +
            "It may only use $($MainTools -join ', '). Brief an SME with the Agent tool.")
    }

    $agent = [string]$payload.agent_type
    if (-not ($ListedAgents -ccontains $agent)) {
        if ($ReadOnlyTools -ccontains $tool) { exit 0 }
        Deny ("CLAUDE.md Rule 2: agent type '$agent' is not an SME listed in .claude/agents, so it is " +
            "read-only and '$tool' is refused.")
    }

    $protected = "agents may not write Claude configuration (.claude, ~/.claude or the ClaudeCode " +
        "policy folder). Only the owner changes it."
    if ($WriteTools -ccontains $tool) {
        $path = $payload.tool_input.file_path
        if (-not $path) { $path = $payload.tool_input.notebook_path }
        if (-not $path) { throw "$tool input has no file_path or notebook_path" }
        if (Test-ProtectedPath $path $payload.cwd) { Deny "$protected Refused path: $path" }
    }
    elseif ($ShellTools -ccontains $tool) {
        $command = $payload.tool_input.command
        if (-not $command) {
            if ($tool -ceq 'Monitor') { exit 0 }
            throw "$tool input has no command"
        }
        if (Test-ProtectedShellWrite $command) { Deny $protected }
        if (-not ($CommitAgents -ccontains $agent) -and (Test-CommitOrPush $command)) {
            Deny "only the github-specialist agent may commit or push (CLAUDE.md rule 12), not '$agent'."
        }
    }
    exit 0
}
catch {
    $where = $_.InvocationInfo.ScriptLineNumber
    $cause = "claude_guard ($Mode) failed at guard.ps1 line ${where}: $($_.Exception.Message)"
    if ($Mode -eq 'capture') {
        [Console]::Error.WriteLine("$cause. Nothing was blocked; this call was not recorded.")
        exit 1
    }
    [Console]::Error.WriteLine("$cause. The call is blocked. Removal: docs/OPS_RUNBOOK.md 'Main-session guard'.")
    exit 2
}
