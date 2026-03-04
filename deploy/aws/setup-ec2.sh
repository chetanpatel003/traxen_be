#!/bin/bash
# =============================================================================
# Traxen Backend - EC2 Server Setup Script
# =============================================================================
# Run this script on a fresh Ubuntu 24.04 EC2 instance:
#   chmod +x setup-ec2.sh && ./setup-ec2.sh
#
# Prerequisites:
#   - EC2 instance with Ubuntu 24.04 LTS
#   - Security group allowing SSH (22), HTTP (80), HTTPS (443)
#   - RDS PostgreSQL instance created and accessible from this EC2
# =============================================================================

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; }

APP_DIR="/home/ubuntu/traxen/traxen_be"
VENV_DIR="$APP_DIR/venv"

# ---- Step 1: System packages ----
info "Installing system dependencies..."
sudo apt update && sudo apt upgrade -y
sudo apt install -y \
    python3.12 python3.12-venv python3-pip \
    nginx certbot python3-certbot-nginx \
    git postgresql-client curl

# ---- Step 2: Clone or verify code ----
if [ ! -d "$APP_DIR" ]; then
    error "Code not found at $APP_DIR"
    echo ""
    echo "You need to get the code onto this server first. Options:"
    echo ""
    echo "  Option A - Git clone:"
    echo "    git clone <YOUR_REPO_URL> /home/ubuntu/traxen"
    echo ""
    echo "  Option B - SCP from your local machine:"
    echo "    scp -i traxen-key.pem -r traxen_be/ ubuntu@<EC2_IP>:/home/ubuntu/traxen/traxen_be/"
    echo ""
    echo "Then re-run this script."
    exit 1
fi
info "Code found at $APP_DIR"

# ---- Step 3: Python virtual environment ----
info "Setting up Python virtual environment..."
cd "$APP_DIR"
python3.12 -m venv "$VENV_DIR"
source "$VENV_DIR/bin/activate"
pip install --upgrade pip
pip install -r requirements.txt

# ---- Step 4: Check .env file ----
if [ ! -f "$APP_DIR/.env" ]; then
    error ".env file not found at $APP_DIR/.env"
    echo ""
    echo "Create it from the template:"
    echo "  cp deploy/aws/.env.aws.example .env"
    echo "  nano .env    # fill in your actual values"
    echo ""
    echo "Then re-run this script."
    exit 1
fi
info ".env file found"

# ---- Step 5: Test database connection ----
info "Testing database connection..."
source "$VENV_DIR/bin/activate"
export DJANGO_ENV=production
if python -c "
import django, os
os.environ['DJANGO_SETTINGS_MODULE'] = 'spending_tracker.settings_prod'
django.setup()
from django.db import connection
connection.ensure_connection()
print('Database connection successful')
" 2>/dev/null; then
    info "Database connection OK"
else
    error "Cannot connect to database. Check DATABASE_URL in .env"
    exit 1
fi

# ---- Step 6: Run migrations and collectstatic ----
info "Running migrations..."
python manage.py migrate

info "Collecting static files..."
python manage.py collectstatic --noinput

# ---- Step 7: Set up Gunicorn systemd service ----
info "Configuring Gunicorn systemd service..."
sudo mkdir -p /var/log/traxen
sudo chown ubuntu:www-data /var/log/traxen
sudo cp "$APP_DIR/deploy/aws/traxen.service" /etc/systemd/system/traxen.service
sudo systemctl daemon-reload
sudo systemctl enable traxen
sudo systemctl start traxen

# Verify Gunicorn is running
sleep 2
if sudo systemctl is-active --quiet traxen; then
    info "Gunicorn service is running"
else
    error "Gunicorn service failed to start. Check: sudo journalctl -u traxen -n 50"
    exit 1
fi

# ---- Step 8: Configure Nginx ----
info "Configuring Nginx..."
sudo cp "$APP_DIR/deploy/aws/traxen-nginx.conf" /etc/nginx/sites-available/traxen
sudo ln -sf /etc/nginx/sites-available/traxen /etc/nginx/sites-enabled/traxen
sudo rm -f /etc/nginx/sites-enabled/default

if sudo nginx -t 2>/dev/null; then
    sudo systemctl restart nginx
    info "Nginx configured and running"
else
    error "Nginx configuration test failed. Check: sudo nginx -t"
    exit 1
fi

# ---- Step 9: SSL (manual step) ----
echo ""
info "============================================"
info "Server setup complete!"
info "============================================"
echo ""
echo "Remaining manual steps:"
echo ""
echo "1. Point DNS: Update the A record for api.mytraxen.com"
echo "   to your Elastic IP address."
echo ""
echo "2. SSL certificate (after DNS propagates):"
echo "   sudo certbot --nginx -d api.mytraxen.com"
echo ""
echo "3. Create Django superuser (optional):"
echo "   cd $APP_DIR && source venv/bin/activate"
echo "   DJANGO_ENV=production python manage.py createsuperuser"
echo ""
echo "4. Verify:"
echo "   curl http://localhost/api/categories/"
echo ""
echo "5. Migrate data from Railway (if needed):"
echo "   See deploy/aws/migrate-data.sh"
echo ""
