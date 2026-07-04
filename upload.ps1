$ErrorActionPreference = 'Stop'

# Uploads only the project files needed on the server.
# Run from any directory:
#   powershell -ExecutionPolicy Bypass -File C:\Users\Oleg\Projects\tg-vk-bridge\upload.ps1

$Remote    = 'root@78.17.114.254'
$RemoteDir = '/root/tg-vk-bridge'

# Project files live next to this script.
$Root = $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}

# Do not upload: store.json, *.session, login.py, tests, README, __pycache__, .git.
$Files = @(
    'bridge.py',
    'config.py',
    'vk.py',
    'store.py',
    'reactions.py',
    'requirements.txt',
    'Dockerfile',
    'docker-compose.yml',
    '.env',
    'run.sh'
)

foreach ($f in $Files) {
    $p = Join-Path $Root $f
    if (-not (Test-Path -LiteralPath $p)) {
        throw "Missing file: $p"
    }
}

Write-Host "-> creating $RemoteDir on $Remote"
ssh $Remote "mkdir -p '$RemoteDir'"

Write-Host "-> uploading $($Files.Count) files to ${Remote}:${RemoteDir}/"

# Use relative paths from $Root. Absolute Windows paths like C:\... can be
# misread by scp as remote paths because of the colon after the drive letter.
Push-Location $Root
try {
    scp $Files "${Remote}:${RemoteDir}/"
}
finally {
    Pop-Location
}

Write-Host "-> preparing run.sh on server"
ssh $Remote "sed -i 's/\r`$//' '$RemoteDir/run.sh' && chmod +x '$RemoteDir/run.sh'"

Write-Host ""
Write-Host "Done. Run on server:" -ForegroundColor Green
Write-Host "  ssh $Remote $RemoteDir/run.sh"
