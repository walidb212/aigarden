#!/bin/sh
set -eu

ROOT_DIR="${1:-/opt/aigarden}"
DB_PATH="${DB_PATH:-$ROOT_DIR/storage/aigarden.db}"
BACKUP_DIR="${BACKUP_DIR:-$ROOT_DIR/backups}"

mkdir -p "$BACKUP_DIR"
cp "$DB_PATH" "$BACKUP_DIR/aigarden-$(date +%Y%m%d-%H%M%S).db"
