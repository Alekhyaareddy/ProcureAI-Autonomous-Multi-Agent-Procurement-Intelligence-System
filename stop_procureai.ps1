$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.procureai-run'
$state = Join-Path $runtime 'services.json'
if (-not (Test-Path -LiteralPath $state)) { return }
$guard = [IO.File]::Open((Join-Path $runtime 'launch.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    $remaining = @()
    $entries = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
    foreach ($entry in $entries) {
        $process = Get-Process -Id $entry.Id -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.Started) {
            taskkill.exe /PID $entry.Id /T /F | Out-Null
            if ($LASTEXITCODE -ne 0 -and (Get-Process -Id $entry.Id -ErrorAction SilentlyContinue)) {
                $remaining += $entry
            }
        }
    }
    ConvertTo-Json -InputObject @($remaining) | Set-Content -LiteralPath $state -Encoding UTF8
    if ($remaining.Count) { throw 'Some ProcureAI processes could not be stopped.' }
    Write-Output 'ProcureAI services stopped.'
} finally {
    $guard.Dispose()
}
