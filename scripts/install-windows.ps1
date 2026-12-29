$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$ChromePaths = @(
    (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
    (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
    (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
)
if (-not ($ChromePaths | Where-Object { Test-Path $_ })) {
    throw 'Install Google Chrome before continuing.'
}
if (Get-Command py -ErrorAction SilentlyContinue) {
    py -3 -c "import sys; sys.exit('Python 3.12 or newer is required' if sys.version_info < (3,12) else 0)"
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 or newer is required.' }
    py -3 -m venv .venv
} else {
    python -c "import sys; sys.exit('Python 3.12 or newer is required' if sys.version_info < (3,12) else 0)"
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 or newer is required.' }
    python -m venv .venv
}
if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
& .\.venv\Scripts\python.exe -m pip install -e '.[dev]'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
Write-Output 'Start AUTopilot with .\.venv\Scripts\pythonw.exe -m autopilot'
