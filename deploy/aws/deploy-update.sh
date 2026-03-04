#!/bin/bash
# =============================================================================
# Traxen - Deploy Code Updates to EC2
# =============================================================================
# Run this ON the EC2 instance after pushing code changes.
#
# Usage:
#   cd /home/ubuntu/traxen/traxen_be
#   ./deploy/aws/deploy-update.sh
# =============================================================================

set -euo pipefail

APP_DIR="/home/ubuntu/traxen/traxen_be"
cd "$APP_DIR"

echo "Pulling latest code..."
git pull

echo "Activating virtual environment..."
source venv/bin/activate
export DJANGO_ENV=production

echo "Installing dependencies..."
pip install -r requirements.txt

echo "Running migrations..."
python manage.py migrate

echo "Collecting static files..."
python manage.py collectstatic --noinput

echo "Restarting Gunicorn..."
sudo systemctl restart traxen

echo ""
echo "Deploy complete! Checking status..."
sleep 2
sudo systemctl status traxen --no-pager
