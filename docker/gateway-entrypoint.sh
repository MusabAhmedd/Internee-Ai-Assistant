#!/bin/sh
# Build the knowledge index on first boot (or when it is missing), then hand over to
# the CMD (gunicorn). Re-indexing later is available at POST /admin/reindex.
set -e

INDEX_DIR="${INDEX_DIR:-/data/index}"
KNOWLEDGE_DIR="${KNOWLEDGE_DIR:-/knowledge}"

if [ ! -f "$INDEX_DIR/manifest.json" ]; then
  echo "[gateway] no index found in $INDEX_DIR - ingesting $KNOWLEDGE_DIR"
  python -m gateway.services.ingest --knowledge "$KNOWLEDGE_DIR" --index "$INDEX_DIR" || {
    echo "[gateway] WARNING: ingestion failed; the gateway will start in FAQ-only mode"
  }
else
  echo "[gateway] reusing existing index at $INDEX_DIR"
fi

exec "$@"
