#!/bin/sh
# Usage: sh backup.sh SRC_DIR DEST_DIR
SRC=$1
DEST=$2
NAME=backup-$(basename $SRC).tar.gz
tar -czf $DEST/$NAME $SRC --exclude=*.tmp
echo "wrote $DEST/$NAME"
