#!/bin/bash
# CodeDeploy AfterInstall hook
# Install dependencies, run migrations, collect static files.
set -euo pipefail

APP_DIR="/home/ubuntu/traxen/traxen_be"
cd "$APP_DIR"

echo "[AfterInstall] Activating virtual environment..."
source venv/bin/activate
export DJANGO_ENV=production

echo "[AfterInstall] Installing Python dependencies..."
pip install --quiet -r requirements.txt

echo "[AfterInstall] Running database migrations..."
python manage.py migrate --noinput

echo "[AfterInstall] Collecting static files..."
python manage.py collectstatic --noinput

echo "[AfterInstall] Done."
