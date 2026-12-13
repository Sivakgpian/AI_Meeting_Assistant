# MeetMind dev: run Ollama on the Windows host so the WSL2 worker can use it without eating the
# WSL memory cap. Run in an elevated PowerShell (the firewall rule needs it):
#   powershell -ExecutionPolicy Bypass -File infra\scripts\windows-ollama-setup.ps1
# Then put the gateway address printed at the end into .env as MM_LLM_BASE_URL.
param(
    [string]$Model = "qwen3.5:2b"
)
$ErrorActionPreference = "Stop"

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Ollama with winget..."
    winget install --id Ollama.Ollama --accept-source-agreements --accept-package-agreements
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
        [Environment]::GetEnvironmentVariable("Path", "User")
}

# Listen on every interface (WSL2 reaches Windows through the virtual switch, not localhost).
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "User")
$env:OLLAMA_HOST = "0.0.0.0:11434"

# Keep the LLM weights with the other models in <repo>\vendor\ollama (see vendor\README.md).
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$modelsDir = Join-Path $repoRoot "vendor\ollama"
New-Item -ItemType Directory -Force $modelsDir | Out-Null
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $modelsDir, "User")
$env:OLLAMA_MODELS = $modelsDir

# Allow WSL2 (private address space) to reach port 11434.
if (-not (Get-NetFirewallRule -DisplayName "Ollama (WSL2)" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "Ollama (WSL2)" -Direction Inbound -Protocol TCP `
        -LocalPort 11434 -RemoteAddress 172.16.0.0/12 -Action Allow | Out-Null
}

# Restart the Ollama service/app so OLLAMA_HOST takes effect, then pull the model.
Get-Process ollama* -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
Start-Sleep -Seconds 3
ollama pull $Model

$gateway = (wsl -e bash -c "ip route show default | awk '{print `$3}'").Trim()
Write-Host ""
Write-Host "Ollama is serving $Model on 0.0.0.0:11434 (weights in $modelsDir)."
Write-Host "From WSL2 the host is $gateway  ->  MM_LLM_BASE_URL=http://${gateway}:11434"
Write-Host "Check from WSL:  curl http://${gateway}:11434/api/tags"
