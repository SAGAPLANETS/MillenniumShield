param(
    [string]$RunId,
    [switch]$TestNotice
)

$ErrorActionPreference = 'Stop'
if ($TestNotice -and $RunId) {
    throw 'Use -TestNotice without -RunId.'
}
$launchArgs = @('-B', '-X', 'utf8', '-m', 'development.step10.rest_alert_monitor')
if ($TestNotice) {
    $launchArgs += '--test-notice'
} else {
    $launchArgs += '--watch'
    if ($RunId) {
        $launchArgs += @('--run-id', $RunId)
    }
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & python @launchArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
