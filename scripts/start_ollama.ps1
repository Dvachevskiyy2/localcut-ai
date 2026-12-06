$ErrorActionPreference = "SilentlyContinue"
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Root "data\logs"
$PidFile = Join-Path $Root "data\ollama.pid"

function Test-OllamaApi {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

if (Test-OllamaApi) { exit 0 }

$candidates = @(
    (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
    (Join-Path $env:ProgramFiles "Ollama\ollama.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Ollama\ollama.exe")
)
$ollama = $null
foreach ($path in $candidates) {
    if ($path -and (Test-Path -LiteralPath $path)) { $ollama = $path; break }
}
if (-not $ollama) {
    $cmd = Get-Command ollama
    if ($cmd) { $ollama = $cmd.Source }
}
if (-not $ollama) { exit 0 }

New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$serve = Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $LogDir "ollama.out.log") `
    -RedirectStandardError (Join-Path $LogDir "ollama.err.log")
Set-Content -LiteralPath $PidFile -Value $serve.Id -Encoding ascii

for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-OllamaApi) { exit 0 }
}
exit 0
