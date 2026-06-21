#!/usr/bin/env bash

# Script to switch Frigate hardware acceleration type
# Usage: ./switch-frigate.sh {intel|amd|nvidia}

set -e

TYPE=$1
VALID_TYPES=("intel" "amd" "nvidia")

if [[ ! " ${VALID_TYPES[@]} " =~ " ${TYPE} " ]]; then
    echo "Error: Invalid type '$TYPE'. Valid options are: ${VALID_TYPES[*]}"
    exit 1
fi

FRIGATE_DIR="/home/haitv/my-server/services/frigate"
CONFIG_DIR="/home/haitv/.config/frigate"
BACKUP_FILE="$CONFIG_DIR/config.yaml.backup$TYPE"

if [ ! -d "$FRIGATE_DIR" ]; then
    echo "Error: Frigate directory $FRIGATE_DIR not found."
    exit 1
fi

cd "$FRIGATE_DIR"

echo "Stopping Frigate..."
docker compose down

echo "Updating compose.yml to use $TYPE..."
# Specifically targeting the service line under extends
sed -i "/extends:/,/service:/ s/service: [a-z]*/service: $TYPE/" compose.yml

echo "Updating config.yaml from $BACKUP_FILE..."
if [ -f "$BACKUP_FILE" ]; then
    cp "$BACKUP_FILE" "$CONFIG_DIR/config.yaml"
    echo "Config updated."
else
    echo "Warning: Backup file $BACKUP_FILE not found! Keeping current config.yaml."
fi

echo "Starting Frigate with $TYPE acceleration..."
docker compose up -d

echo "Done."
