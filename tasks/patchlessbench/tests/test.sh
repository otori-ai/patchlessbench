#!/bin/sh
set -eu
exec python3 -B /tests/grade.py \
  --labels /tests/labels.json \
  --events /tests/events.json \
  --calls /export/calls.jsonl \
  --out /logs/verifier
