#!/usr/bin/env bash
set -euo pipefail

pip install --upgrade pip
pip install -r backend/requirements.txt

cd frontend
npm install
npm run build
cd ..

test -f frontend/dist/index.html
echo "Render build verified: frontend/dist/index.html present."
