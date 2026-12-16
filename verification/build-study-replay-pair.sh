#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -lt 1 || "$#" -gt 2 || ! "${2:-42}" =~ ^[0-9]+$ ]]; then
  echo 'Usage: bash verification/build-study-replay-pair.sh <evidence-directory> [seed]' >&2
  exit 2
fi

mkdir -p "$1"
output="$(cd "$1" && pwd)"
seed="${2:-42}"
cd "$(dirname "$0")/.."

python3.11 generator/generate.py --quiet --seed "$seed" --config generator/studies/asrs.json \
  --scenario generator/studies/asrs.shuttle.json --out "$output/generated-asrs"
python3.11 generator/generate.py --quiet --seed "$seed" --config generator/studies/asrs-before.json \
  --scenario generator/studies/asrs-before.carts.json --out "$output/generated-cart"
python3.11 generator/generate.py --quiet --seed "$seed" --config generator/studies/asrs-amr.json \
  --scenario generator/studies/asrs-amr.robots.json --out "$output/generated-robots"
node scripts/prepare-study-replay.mjs "$output/generated-asrs" "$output/replay-asrs"
node scripts/prepare-study-replay.mjs "$output/generated-cart" "$output/replay-cart"
node scripts/prepare-study-replay.mjs "$output/generated-robots" "$output/replay-robots"
TWIN_STUDY_REPLAY_ROOT="$output" TWIN_STUDY_SEED="$seed" npm test -- tests/study-replay.test.ts --testTimeout=120000
