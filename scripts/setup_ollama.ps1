param(
    [string]$Model = "qwen2.5:3b"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $Root "data\logs"
$TmpDir = Join-Path $Root "data\tmp"
$Log = Join-Path $LogDir "setup-ollama.log"
$Installer = Join-Path $TmpDir "OllamaSetup.exe"
$PidFile = Join-Path $Root "data\ollama.pid"

New-Item -ItemType Directory -Path $LogDir, $TmpDir -Force | Out-Null

function Write-Log([string]$Message) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Message"
    Write-Host $line
    $line | Out-File -FilePath $Log -Append -Encoding utf8
}

function Find-Ollama {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        (Join-Path $env:ProgramFiles "Ollama\ollama.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Ollama\ollama.exe")
    )
    foreach ($path in $candidates) {
        if ($path -and (Test-Path -LiteralPath $path)) { return $path }
    }
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function Test-OllamaApi([string]$Url = "http://127.0.0.1:11434") {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/tags" -TimeoutSec 2
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

try {
    Write-Log "Ollama setup started"

    $ollama = Find-Ollama
    if (-not $ollama) {
        Write-Log "Ollama not found, downloading installer (about 1.8 GB)"
        & curl.exe -L --retry 3 --retry-delay 3 -o $Installer "https://ollama.com/download/OllamaSetup.exe"
        if ($LASTEXITCODE -ne 0) {
            throw "Installer download failed (curl exit code $LASTEXITCODE)"
        }
        Write-Log "Running silent installation"
        $proc = Start-Process -FilePath $Installer -ArgumentList "/S" -PassThru -Wait
        Write-Log "Installer exit code: $($proc.ExitCode)"
        $ollama = Find-Ollama
    } else {
        Write-Log "Ollama already installed: $ollama"
    }

    if (-not $ollama) {
        throw "ollama.exe was not found after installation"
    }

    if (-not (Test-OllamaApi)) {
        Write-Log "Starting Ollama server"
        $serve = Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $LogDir "ollama.out.log") `
            -RedirectStandardError (Join-Path $LogDir "ollama.err.log")
        Set-Content -LiteralPath $PidFile -Value $serve.Id -Encoding ascii
        for ($i = 0; $i -lt 120; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-OllamaApi) { break }
        }
    } else {
        Write-Log "Ollama server is already running"
    }

    if (-not (Test-OllamaApi)) {
        throw "Ollama API is not reachable on port 11434"
    }
    Write-Log "Ollama API is online"

    $models = (& $ollama list) 2>&1 | Out-String
    if ($models -notmatch [regex]::Escape($Model)) {
        Write-Log "Downloading model $Model (about 2 GB)"
        & $ollama pull $Model 2>&1 | Tee-Object -FilePath $Log -Append
        if ($LASTEXITCODE -ne 0) {
            throw "Model download failed (ollama exit code $LASTEXITCODE)"
        }
    } else {
        Write-Log "Model $Model is already installed"
    }

    Write-Log "Ollama setup finished successfully"
    exit 0
} catch {
    Write-Log "FAILED: $($_.Exception.Message)"
    exit 1
}
