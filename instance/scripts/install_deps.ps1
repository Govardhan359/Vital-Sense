# Create venv if missing, activate, upgrade pip tools, install a binary numpy wheel then install requirements.
$ErrorActionPreference = 'Stop'

Write-Host "Project root: $PWD"

# Create venv if missing
if (-not (Test-Path ".\venv\Scripts\Activate")) {
    Write-Host "Creating virtual environment 'venv'..."
    python -m venv venv
}

# Activate venv for this script
Write-Host "Activating venv..."
& .\venv\Scripts\Activate

# Show Python version (useful for troubleshooting)
Write-Host "Python executable:" (Get-Command python).Source
python -c "import sys; print('Python', sys.version)"

# Upgrade packaging tools
Write-Host "Upgrading pip, setuptools, wheel..."
python -m pip install --upgrade pip setuptools wheel

# Preferred binary versions (adjust if your Python needs other builds)
$numpyVersion = "1.24.4"
$matplotlibVersion = "3.8.0"

Write-Host "Attempting to install prebuilt binary wheels for numpy & matplotlib..."
try {
    python -m pip install --only-binary=:all: "numpy==$numpyVersion" "matplotlib==$matplotlibVersion"
    Write-Host "Binary numpy/matplotlib installed successfully."
} catch {
    Write-Warning "Failed to install numpy/matplotlib as binary wheels. Pip will now try to install remaining requirements but numpy may attempt to build from source and fail."
    Write-Warning "Error: $($_.Exception.Message)"
    # Fall through to attempt the rest, but advise user about conda
}

# Install remaining requirements preferring binary wheels
Write-Host "Installing remaining requirements (prefer binary wheels)..."
try {
    python -m pip install --prefer-binary -r .\requirements.txt
    Write-Host "All requirements installed."
    Write-Host "You can now run: & .\venv\Scripts\Activate ; python run.py"
    exit 0
} catch {
    Write-Warning "pip install failed. Common causes:"
    Write-Warning " - No prebuilt wheel available for your Python version/architecture (pip attempted to compile and failed)."
    Write-Warning "Options to resolve:"
    Write-Host ""
    Write-Host "1) Use conda (recommended on Windows) — it provides prebuilt numpy/matplotlib:"
    Write-Host "   a) Install Miniconda from https://docs.conda.io/en/latest/miniconda.html"
    Write-Host "   b) In a new shell: conda create -n vitals python=3.11"
    Write-Host "   c) conda activate vitals"
    Write-Host "   d) conda install numpy==$numpyVersion matplotlib==$matplotlibVersion"
    Write-Host "   e) pip install -r requirements.txt  (skip numpy/matplotlib in pip if already installed)"
    Write-Host ""
    Write-Host "2) Install Microsoft Visual C++ Build Tools (to compile from source):"
    Write-Host "   https://visualstudio.microsoft.com/visual-cpp-build-tools/"
    Write-Host ""
    Write-Host "3) If you want, run this script again after installing build tools or using conda."
    Write-Host ""
    Write-Host "Install error details:"
    Write-Host $_.Exception.Message
    exit 1
}

Write-Host "install_deps.ps1 is deprecated for this project."
Write-Host "If you need to install dependencies, activate your venv and run:"
Write-Host "  .\venv\Scripts\Activate"
Write-Host "  python -m pip install --upgrade pip setuptools wheel"
Write-Host "  python -m pip install -r .\requirements.txt"
Write-Host ""
Write-Host "For numpy/matplotlib on Windows prefer using conda (recommended) or install a compatible Python version."
exit 0
