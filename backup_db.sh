#!/bin/bash
# Daily backup of local.db using sqlite3 .backup for consistency
BACKUP_DIR="/root/nobitex-bot/backups"
DB_FILE="/root/nobitex-bot/instance/local.db"
KEEP_DAYS=14

mkdir -p "$BACKUP_DIR"
DATE=$(date +%Y-%m-%d_%H%M)
BACKUP_FILE="$BACKUP_DIR/local_${DATE}.db"

if [ ! -f "$DB_FILE" ]; then
    echo "❌ DB not found: $DB_FILE"
    exit 1
fi

sqlite3 "$DB_FILE" ".backup '$BACKUP_FILE'"

if [ -f "$BACKUP_FILE" ]; then
    SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
    echo "✅ Backup created: $BACKUP_FILE ($SIZE)"
    DEL=$(find "$BACKUP_DIR" -name "local_*.db" -mtime +$KEEP_DAYS -delete -print | wc -l)
    echo "🗑 Removed $DEL old backups (>$KEEP_DAYS days)"
else
    echo "❌ Backup failed"
    exit 1
fi
