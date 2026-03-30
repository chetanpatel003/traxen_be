#!/bin/bash
# CodeDeploy ValidateService hook
# Verify the application is responding correctly.
set -euo pipefail

echo "[ValidateService] Checking health endpoint..."

HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" http://localhost/health/ || true)

if [ "$HTTP_CODE" = "200" ]; then
    echo "[ValidateService] Health check passed (HTTP $HTTP_CODE)."
else
    echo "[ValidateService] ERROR: Health check failed (HTTP $HTTP_CODE)."
    echo "  Gunicorn status:"
    sudo systemctl status traxen --no-pager || true
    echo "  Nginx status:"
    sudo systemctl status nginx --no-pager || true
    exit 1
fi

echo "[ValidateService] Deployment validated successfully."
