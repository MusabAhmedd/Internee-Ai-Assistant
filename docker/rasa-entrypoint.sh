#!/bin/bash
# Train on first boot (models volume empty), then serve the API and the REST channel.
set -euo pipefail

MODEL_DIR="${MODEL_DIR:-/app/models}"

if [ -z "$(ls -A "$MODEL_DIR" 2>/dev/null)" ]; then
  echo "[rasa] no model in $MODEL_DIR - training now (this takes a few minutes)"
  rasa train --out "$MODEL_DIR" --fixed-model-name intern-assistant --force
else
  echo "[rasa] existing model found in $MODEL_DIR"
fi

exec rasa run \
  --model "$MODEL_DIR" \
  --enable-api \
  --endpoints /app/endpoints.yml \
  --credentials /app/credentials.yml \
  --port 5005
