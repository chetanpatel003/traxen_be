#!/bin/bash
# =============================================================================
# Traxen - Migrate Data from Railway to AWS RDS
# =============================================================================
# Run this on your LOCAL machine (not EC2).
#
# Usage:
#   chmod +x migrate-data.sh
#   ./migrate-data.sh <RAILWAY_DATABASE_URL> <RDS_DATABASE_URL> <EC2_IP> <PEM_FILE>
#
# Example:
#   ./migrate-data.sh \
#     "postgresql://user:pass@host:5432/railway" \
#     "postgresql://traxen_admin:pass@traxen-db.xxx.rds.amazonaws.com:5432/traxen_db" \
#     "54.123.45.67" \
#     "traxen-key.pem"
# =============================================================================

set -euo pipefail

if [ $# -lt 4 ]; then
    echo "Usage: $0 <RAILWAY_DB_URL> <RDS_DB_URL> <EC2_IP> <PEM_FILE>"
    exit 1
fi

RAILWAY_DB_URL="$1"
RDS_DB_URL="$2"
EC2_IP="$3"
PEM_FILE="$4"
BACKUP_FILE="traxen_backup_$(date +%Y%m%d_%H%M%S).sql"

echo "Step 1: Dumping data from Railway..."
pg_dump "$RAILWAY_DB_URL" --no-owner --no-acl > "$BACKUP_FILE"
echo "  Backup saved to $BACKUP_FILE ($(du -h "$BACKUP_FILE" | cut -f1))"

echo ""
echo "Step 2: Copying backup to EC2..."
scp -i "$PEM_FILE" "$BACKUP_FILE" "ubuntu@${EC2_IP}:/home/ubuntu/"

echo ""
echo "Step 3: Restoring to RDS via EC2..."
ssh -i "$PEM_FILE" "ubuntu@${EC2_IP}" "psql '$RDS_DB_URL' < /home/ubuntu/$BACKUP_FILE"

echo ""
echo "Step 4: Cleaning up remote backup..."
ssh -i "$PEM_FILE" "ubuntu@${EC2_IP}" "rm /home/ubuntu/$BACKUP_FILE"

echo ""
echo "Migration complete!"
echo "Local backup kept at: $BACKUP_FILE"
echo ""
echo "Verify by checking: https://api.mytraxen.com/api/categories/"
