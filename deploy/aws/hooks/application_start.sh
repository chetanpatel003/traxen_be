#!/bin/bash
# CodeDeploy ApplicationStart hook
# Start the application and verify it is running.
set -euo pipefail

echo "[ApplicationStart] Starting Gunicorn service..."
sudo systemctl daemon-reload
sudo systemctl start traxen

sleep 2

if sudo systemctl is-active --quiet traxen; then
    echo "[ApplicationStart] Gunicorn is running."
else
    echo "[ApplicationStart] ERROR: Gunicorn failed to start."
    sudo journalctl -u traxen -n 30 --no-pager
    exit 1
fi

echo "[ApplicationStart] Reloading Nginx..."
sudo systemctl reload nginx

echo "[ApplicationStart] Done."
