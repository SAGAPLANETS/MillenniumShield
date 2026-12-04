# Run this once from an ordinary Windows PowerShell session.
[CmdletBinding()]
param([switch]$HandoffCheck)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($HandoffCheck) {
    throw 'The former one-use handoff authorization has ended. Use RUN.cmd with a new independent authorization.'
}
& (Join-Path $PSScriptRoot 'RUN.cmd')
exit $LASTEXITCODE
