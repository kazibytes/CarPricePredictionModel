#!/usr/bin/env bash
# One-shot WSL2 setup for TensorFlow with CUDA (GPU) support.
#
# Usage (from inside WSL, in this project directory):
#   bash wsl_setup_gpu.sh
#
# It creates a Linux virtualenv (.venv-wsl) and installs TensorFlow with the
# `and-cuda` extra, which pulls all required CUDA 12.5 / cuDNN libraries from
# pip - no manual CUDA toolkit installation needed. The Windows NVIDIA driver
# provides GPU access to WSL2 automatically.
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Installing system prerequisites"
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip

VENV=".venv-wsl"
echo "==> Creating virtualenv at ${VENV}"
if [ ! -d "${VENV}" ]; then
    python3 -m venv "${VENV}"
# shellcheck disable=SC1091
source "${VENV}/bin/activate"

echo "==> Upgrading pip"
python -m pip install --upgrade pip

echo "==> Installing TensorFlow with CUDA support (large download, ~2-3 GB)"
python -m pip install "tensorflow[and-cuda]"

echo "==> Installing project dependencies"
python -m pip install pandas matplotlib scikit-learn ipython six

echo "==> Verifying GPU"
python check_gpu.py

echo
echo "Done. Activate this environment with:"
echo "    source ${VENV}/bin/activate"
