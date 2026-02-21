#!/bin/bash

VENV_DIR="venv"
REQ_FILE="requirements.txt"

# Create venv if missing
echo "Checking for virtual environment..."
if [ ! -d "$VENV_DIR" ]; then
    echo "Creating venv..."
    python3 -m venv "$VENV_DIR"
else
    echo "venv already exists."
fi

# Activate venv
echo "Activating venv..."
source "$VENV_DIR/bin/activate"

# Install requirements
echo "Installing dependencies..."
pip install -r "$REQ_FILE"

echo "Setup complete."
