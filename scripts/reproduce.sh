#!/usr/bin/env bash
# One command, no API key, no payment. Reproduces every decision.
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m pip install --quiet -e .
python3 -m pytest -q
python3 -m submit_warden demo

echo
echo "산출물 예시: runs/01_deadline_moved/artifacts/langchain-2026/"
echo "판단 기록:   runs/06_late_approval_blocked/trace.jsonl"
echo "데모 러너:   bash scripts/run_video_demo.sh  (장면 6개, 확인 7개)"
