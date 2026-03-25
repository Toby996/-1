$ErrorActionPreference = 'Stop'

function Normalize-RepoPath([string]$rawPath, [string]$repoRoot) {
    $p = $rawPath.Trim()
    if ($p -match '^[A-Za-z]:\\') {
        $prefix = [Regex]::Escape($repoRoot.TrimEnd('\\')) + '\\?'
        if ($p -match "^$prefix") {
            $p = $p.Substring($repoRoot.Length).TrimStart('\\')
        }
    }
    return Join-Path $repoRoot $p
}

function Get-Lines([string]$path) {
    if (-not (Test-Path $path)) {
        throw "Update target missing: $path"
    }
    $raw = Get-Content -LiteralPath $path -Raw -Encoding UTF8
    if ($raw -eq '') { return @() }
    return ($raw -split "`n").ForEach({ $_.TrimEnd("`r") })
}

function Write-Lines([string]$path, [string[]]$lines) {
    $dir = Split-Path -Parent $path
    if ($dir -and -not (Test-Path $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    $text = [string]::Join("`n", $lines)
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($path, $text, $enc)
}

function Find-Sequence([string[]]$haystack, [string[]]$needle, [int]$startAt) {
    if ($needle.Count -eq 0) { return [Math]::Min([Math]::Max($startAt, 0), $haystack.Count) }
    if ($haystack.Count -lt $needle.Count) { return -1 }
    $start = [Math]::Max($startAt, 0)
    for ($i = $start; $i -le $haystack.Count - $needle.Count; $i++) {
        $ok = $true
        for ($j = 0; $j -lt $needle.Count; $j++) {
            if ($haystack[$i + $j] -ne $needle[$j]) { $ok = $false; break }
        }
        if ($ok) { return $i }
    }
    return -1
}

function Apply-Chunk([string[]]$content, [string[]]$chunkLines, [ref]$cursor) {
    $old = New-Object System.Collections.Generic.List[string]
    $new = New-Object System.Collections.Generic.List[string]
    foreach ($cl in $chunkLines) {
        if ($cl.Length -eq 0) { continue }
        $prefix = $cl.Substring(0, 1)
        $text = if ($cl.Length -gt 1) { $cl.Substring(1) } else { '' }
        if ($prefix -eq ' ' -or $prefix -eq '-') { $old.Add($text) }
        if ($prefix -eq ' ' -or $prefix -eq '+') { $new.Add($text) }
    }

    $pos = Find-Sequence -haystack $content -needle $old.ToArray() -startAt $cursor.Value
    if ($pos -lt 0) {
        $pos = Find-Sequence -haystack $content -needle $old.ToArray() -startAt 0
    }
    if ($pos -lt 0) {
        throw "Failed to locate chunk context for patch application"
    }

    $prefixPart = if ($pos -gt 0) { $content[0..($pos - 1)] } else { @() }
    $suffixStart = $pos + $old.Count
    $suffixPart = if ($suffixStart -lt $content.Count) { $content[$suffixStart..($content.Count - 1)] } else { @() }
    $updated = @($prefixPart + $new.ToArray() + $suffixPart)

    $cursor.Value = $pos + $new.Count
    return $updated
}

function Apply-PatchText([string]$patchText, [string]$repoRoot) {
    $lines = ($patchText -split "`n").ForEach({ $_.TrimEnd("`r") })
    if ($lines.Count -lt 2 -or $lines[0] -ne '*** Begin Patch') {
        return
    }

    $i = 1
    while ($i -lt $lines.Count) {
        $line = $lines[$i]
        if ($line -eq '*** End Patch') { break }

        if ($line.StartsWith('*** Add File: ')) {
            $rawPath = $line.Substring('*** Add File: '.Length)
            $path = Normalize-RepoPath -rawPath $rawPath -repoRoot $repoRoot
            $i++
            $content = New-Object System.Collections.Generic.List[string]
            while ($i -lt $lines.Count -and -not $lines[$i].StartsWith('*** ')) {
                $l = $lines[$i]
                if ($l.StartsWith('+')) {
                    $content.Add($l.Substring(1))
                }
                $i++
            }
            Write-Lines -path $path -lines $content.ToArray()
            continue
        }

        if ($line.StartsWith('*** Delete File: ')) {
            $rawPath = $line.Substring('*** Delete File: '.Length)
            $path = Normalize-RepoPath -rawPath $rawPath -repoRoot $repoRoot
            if (Test-Path $path) {
                Remove-Item -LiteralPath $path -Force
            }
            $i++
            continue
        }

        if ($line.StartsWith('*** Update File: ')) {
            $rawPath = $line.Substring('*** Update File: '.Length)
            $path = Normalize-RepoPath -rawPath $rawPath -repoRoot $repoRoot
            $i++

            if ($i -lt $lines.Count -and $lines[$i].StartsWith('*** Move to: ')) {
                $moveToRaw = $lines[$i].Substring('*** Move to: '.Length)
                $moveTo = Normalize-RepoPath -rawPath $moveToRaw -repoRoot $repoRoot
                $moveDir = Split-Path -Parent $moveTo
                if ($moveDir -and -not (Test-Path $moveDir)) {
                    New-Item -ItemType Directory -Force -Path $moveDir | Out-Null
                }
                if (Test-Path $path) {
                    Move-Item -LiteralPath $path -Destination $moveTo -Force
                }
                $path = $moveTo
                $i++
            }

            $content = Get-Lines -path $path
            $cursor = 0

            while ($i -lt $lines.Count -and -not $lines[$i].StartsWith('*** ')) {
                if (-not $lines[$i].StartsWith('@@')) {
                    $i++
                    continue
                }
                $i++
                $chunk = New-Object System.Collections.Generic.List[string]
                while ($i -lt $lines.Count -and -not $lines[$i].StartsWith('@@') -and -not $lines[$i].StartsWith('*** ')) {
                    $cl = $lines[$i]
                    if ($cl -eq '') {
                        $chunk.Add(' ')
                    } else {
                        $p = $cl.Substring(0,1)
                        if ($p -eq ' ' -or $p -eq '+' -or $p -eq '-') {
                            $chunk.Add($cl)
                        }
                    }
                    $i++
                }
                $content = Apply-Chunk -content $content -chunkLines $chunk.ToArray() -cursor ([ref]$cursor)
            }

            Write-Lines -path $path -lines $content
            continue
        }

        $i++
    }
}

function Replay-Patches([string]$jsonPath, [string]$threadId, [string]$repoRoot) {
    if (-not (Test-Path $jsonPath)) {
        return
    }
    $entries = Get-Content -LiteralPath $jsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($entry in ($entries | Sort-Object id)) {
        $msg = [string]$entry.message
        $idx = $msg.IndexOf('*** Begin Patch')
        if ($idx -lt 0) { continue }
        $patch = $msg.Substring($idx)
        Apply-PatchText -patchText $patch -repoRoot $repoRoot
    }
    Write-Host "Replayed patch history for $threadId"
}

$repoRoot = 'C:\Users\98789\Desktop\d_video'
$sqlite = 'C:\Users\98789\Desktop\d_video\recovery_tools\sqlite3.exe'
$db = 'C:\Users\98789\.codex\state_5.sqlite'

$threads = @(
    '019cc60e-aa95-70e1-86ae-97a0db02dc3f',
    '019cc8af-0440-7981-a76a-a2c3050b3823'
)

foreach ($tid in $threads) {
    $jsonPath = "C:\Users\98789\Desktop\d_video\recovery_tools\patches_$tid.json"
    & $sqlite $db '.mode json' "select id,message from logs where thread_id='$tid' and target='codex_core::stream_events_utils' and message like 'ToolCall: apply_patch%' order by id;" | Set-Content -Path $jsonPath -Encoding UTF8
    Replay-Patches -jsonPath $jsonPath -threadId $tid -repoRoot $repoRoot
}

Write-Host 'Patch replay finished.'
