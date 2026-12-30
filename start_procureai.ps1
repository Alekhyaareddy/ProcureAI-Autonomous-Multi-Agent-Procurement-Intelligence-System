param([switch]$Offline)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$frontend = Join-Path $root 'frontend'
$vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
$node = (Get-Command node.exe -ErrorAction Stop).Source
if (-not (Test-Path -LiteralPath $vite -PathType Leaf)) {
    throw 'Frontend dependencies are missing. Run npm.cmd --prefix frontend ci first.'
}
$runtime = Join-Path $root '.procureai-run'
$state = Join-Path $runtime 'services.json'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The Python executable in .venv is missing.'
}
New-Item -ItemType Directory -Path $runtime -Force | Out-Null
$guard = [IO.File]::Open((Join-Path $runtime 'launch.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
$started = @()
try {
    $services = @(
        @{ Name='api'; Port=8000; Health='http://127.0.0.1:8000/health'; Executable=$python; Directory=$root;
           Arguments=@('-B','-m','uvicorn','procureai.api.main:app','--host','127.0.0.1','--port','8000') },
        @{ Name='frontend'; Port=5173; Health='http://localhost:5173/api/health'; Executable=$node; Directory=$frontend;
           Arguments=@('node_modules/vite/bin/vite.js','--host','localhost','--port','5173','--strictPort') }
    )
    $owned = @()
    if (Test-Path -LiteralPath $state) {
        $entries = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
        $owned = @($entries | Where-Object {
            $process = Get-Process -Id $_.Id -ErrorAction SilentlyContinue
            $process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $_.Started
        })
    }

    if ($Offline) {
        $env:LLM_PROVIDER = 'mock'
        $env:PYTHON_DOTENV_DISABLED = '1'
    }
    foreach ($service in $services) {
        $running = $owned | Where-Object Name -eq $service.Name
        if (-not $running) {
            $probe = [Net.Sockets.TcpClient]::new()
            try {
                $probe.Connect('127.0.0.1', $service.Port)
                throw "Port $($service.Port) is already occupied by another process."
            } catch [Net.Sockets.SocketException] {
                if ($_.Exception.SocketErrorCode -ne 'ConnectionRefused') { throw }
            } finally { $probe.Dispose() }

            $process = Start-Process -FilePath $service.Executable -ArgumentList $service.Arguments -WorkingDirectory $service.Directory `
                -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtime "$($service.Name).out.log") `
                -RedirectStandardError (Join-Path $runtime "$($service.Name).error.log")
            $running = @{ Name=$service.Name; Id=$process.Id; Started=$process.StartTime.ToUniversalTime().Ticks.ToString() }
            $started += $running
            $owned += $running
        }
        $ready = $false
        $until = (Get-Date).AddSeconds(45)
        while ((Get-Date) -lt $until) {
            if (-not (Get-Process -Id $running.Id -ErrorAction SilentlyContinue)) { break }
            try {
                $response = Invoke-WebRequest -Uri $service.Health -UseBasicParsing -TimeoutSec 3
                if ($response.StatusCode -eq 200) { $ready = $true; break }
            } catch {
                Start-Sleep -Milliseconds 400
            }
        }
        if (-not $ready) { throw "$($service.Name) did not become healthy. See its logs in $runtime." }
    }
    ConvertTo-Json -InputObject @($owned) | Set-Content -LiteralPath $state -Encoding UTF8
    Write-Output 'Website     http://localhost:5173'
    Write-Output 'Backend     http://127.0.0.1:8000'
    Write-Output 'API docs    http://127.0.0.1:8000/docs'
} catch {
    foreach ($entry in $started) {
        $process = Get-Process -Id $entry.Id -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.Started) {
            taskkill.exe /PID $entry.Id /T /F | Out-Null
        }
    }
    throw
} finally {
    $guard.Dispose()
}
