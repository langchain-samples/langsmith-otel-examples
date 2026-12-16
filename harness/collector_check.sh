#!/usr/bin/env bash
# Offline check of the shared collector: send every vendor fixture through it to a mock
# LangSmith, then check what it exported (source tags, vendor fix-ups, redaction) against
# each vendor's expected.json. Needs Docker; no accounts. Run from the repo root:
#   bash harness/collector_check.sh
set -euo pipefail
cd "$(dirname "$0")/.."

export MOCK_LOG=/tmp/harness_mock_langsmith.log
COMPOSE=(docker compose -p harness)
archive=collector/data/traces.jsonl
mkdir -p collector/data
rm -f "$archive" "$MOCK_LOG"

python3 -m harness.mock_langsmith &
MOCK=$!
cleanup() {
  kill "$MOCK" 2>/dev/null || true
  LANGSMITH_API_KEY=unused "${COMPOSE[@]}" down >/dev/null 2>&1 || true  # down needs the variable set
}
trap cleanup EXIT

LANGSMITH_API_KEY=mock-key LANGSMITH_PROJECT=harness-check \
LANGSMITH_OTLP_TRACES_ENDPOINT=http://host.docker.internal:9999/otel/v1/traces \
  "${COMPOSE[@]}" up -d --build
for _ in $(seq 30); do
  curl -s -o /dev/null -X POST -H 'Content-Type: application/json' -d '{}' http://localhost:4318/v1/traces && break
  sleep 1
done

echo "== send every fixture through the collector"
python3 -m harness.send --via collector
sleep 5

fail() { echo "FAIL: $1"; exit 1; }
echo "== mock LangSmith received"
cat "$MOCK_LOG" 2>/dev/null || true
grep -q '"path": "/otel/v1/traces"' "$MOCK_LOG" || fail "nothing reached LangSmith (mock)"
grep -q '"project": "harness-check"' "$MOCK_LOG" || fail "Langsmith-Project header missing"
grep -q '"has_api_key": true' "$MOCK_LOG" || fail "x-api-key header missing"

grep -q 'elevenlabs.telephony' "$archive" && fail "phone numbers not redacted"

echo "== what the collector exported, per vendor"
python3 -m harness.check --archive "$archive"
echo "PASS: every vendor's spans were tagged, fixed up, and exported as expected"
