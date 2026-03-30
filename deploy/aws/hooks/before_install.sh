#!/bin/bash
# CodeDeploy BeforeInstall hook
# Stop the running application gracefully before new code is placed.
set -euo pipefail

echo "[BeforeInstall] Stopping Gunicorn service..."
sudo systemctl stop traxen || true

echo "[BeforeInstall] Done."
