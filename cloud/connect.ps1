<#
Connects Sill on this PC to Qwen4 on your Vultr GPU server.

First time (copies setup_server.sh to the server and runs it; ~20-30 min):
    .\cloud\connect.ps1 -Server 203.0.113.10 -Setup
    (32 GB server such as 2x A16: add  -Quant IQ3_XXS)

Every time after that (opens the secure tunnel; leave this window open):
    .\cloud\connect.ps1 -Server 203.0.113.10

Then, in another PowerShell window in the sill folder:
    $env:SILL_BACKEND = "server"
    .\.venv\Scripts\python.exe app.py

The model server only listens inside the server (127.0.0.1). This script forwards
port 8080 on your PC to it over SSH, so nothing is exposed to the internet.
#>
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [string]$User = "root",
    [int]$Port = 8080,
    [switch]$Setup,
    # Model size: Q4_K_M for 48 GB GPUs; IQ3_XXS for 32 GB (2x A16).
    [string]$Quant = "Q4_K_M",
    [int]$Context = 32768,
    # SSH key to log in with: ~/.ssh/sill_vultr (no passphrase), or another ~/.ssh/*_vultr key, when one exists.
    [string]$Key = (Join-Path $HOME ".ssh\sill_vultr")
)
if (-not (Test-Path $Key)) {
    $found = Get-ChildItem (Join-Path $HOME ".ssh") -Filter "*_vultr" -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $Key = $found.FullName }
}
$ErrorActionPreference = "Stop"
$target = "$User@$Server"
$sshOpts = @("-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4", "-o", "ExitOnForwardFailure=yes")
if (Test-Path $Key) { $sshOpts += @("-i", $Key, "-o", "IdentitiesOnly=yes") }

if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    Write-Error "ssh isn't installed. Add it in Settings > System > Optional features > OpenSSH Client."
}

if ($Setup) {
    $script = Join-Path $PSScriptRoot "setup_server.sh"
    Write-Host "Sending setup_server.sh to $target and running it (builds llama.cpp, downloads the $Quant model)."
    Write-Host "Type your SSH key passphrase now if asked. The setup then takes 20-30 minutes..."
    # One login: the script travels inside the command itself (base64), so the passphrase is
    # asked once and nothing is piped into ssh while it waits for you to type it.
    $text = (Get-Content -Raw $script) -replace "`r", ""
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($text))
    ssh @sshOpts $target "echo $b64 | base64 -d > /root/setup_server.sh && QUANT=$Quant CTX=$Context bash /root/setup_server.sh"
    if ($LASTEXITCODE -ne 0) { Write-Error "Setup failed; see the messages above." }
}

Write-Host ""
Write-Host "Opening the tunnel: localhost:$Port on this PC -> Qwen4 on $Server."
Write-Host "Leave this window open while you use Sill. Press Ctrl+C to close it."
Write-Host "Remember: destroy the server in Vultr when you're done; stopped servers are still billed."
ssh @sshOpts -N -L "${Port}:127.0.0.1:${Port}" $target
