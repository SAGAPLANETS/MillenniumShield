param([Parameter(Mandatory)][string]$Source)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$dest=Join-Path $root 'data/source'
New-Item -ItemType Directory $dest -Force | Out-Null
function Copy-ShieldFrozenDatabase($db,$file) {
    if ((Test-Path -LiteralPath "$db-wal") -and (Get-Item -LiteralPath "$db-wal").Length) {throw "Active WAL $db"}
    $target=Join-Path $dest $file
    if (-not (Test-Path -LiteralPath $target)){Copy-Item -LiteralPath $db -Destination $target}
    if ((Get-FileHash -LiteralPath $db).Hash -ne (Get-FileHash -LiteralPath $target).Hash){throw "Conflict: $file"}
}
Copy-ShieldFrozenDatabase (Join-Path $Source 'HISTORICAL_RESEARCH_DATA/okx_multiyear_2017_2026.sqlite') history.sqlite
$i=0
foreach($d in (Get-Content "$root/docs/audits/V1_0_CLOSEOUT_SUMMARY.json" -Raw|ConvertFrom-Json).completed_7_days) {
 $i++
 Copy-ShieldFrozenDatabase (Join-Path $Source "MS_REST_LIVE_RUNTIME/captures/$($d.run_id)/step02.sqlite") "day$i.sqlite"
}
