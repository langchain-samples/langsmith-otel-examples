#!/usr/bin/env bash
# End-to-end check with no accounts: mock ElevenLabs + mock LangSmith, real collector,
# real bridge, real deep agent (scripted model). Run from the repo root:
#   bash tests/smoke_offline.sh
set -euo pipefail
cd "$(dirname "$0")/.."

export MOCK_CONVERSATION_ID="conv_smoke_$(date +%s)"
export MOCK_LOG=/tmp/mock_langsmith.log
mkdir -p collector/data

uv run python tests/mock_services.py >/tmp/mock_services.log 2>&1 &
MOCKS=$!
cleanup() {
  kill "$MOCKS" 2>/dev/null || true
  docker compose -p smoke down >/dev/null 2>&1 || true
}
trap cleanup EXIT

LANGSMITH_API_KEY=smoke-key LANGSMITH_PROJECT=smoke-project \
LANGSMITH_OTLP_TRACES_ENDPOINT=http://host.docker.internal:9999/otel/v1/traces \
  docker compose -p smoke up -d --build
sleep 3

echo "== bridge: pull from mock ElevenLabs"
BRIDGE_STATE_FILE=/tmp/smoke_bridge_state.json ELEVENLABS_API_KEY=fake \
ELEVENLABS_API_BASE=http://localhost:9998 OTEL_COLLECTOR_URL=http://localhost:4318 \
  uv run python -m bridge.sync --agent-id '' --since-hours 1
rm -f /tmp/smoke_bridge_state.json

echo "== deep agent: scripted model, same conversation ID"
env -u LANGSMITH_API_KEY OTEL_COLLECTOR_URL=http://localhost:4318 PYTHONPATH=. \
  uv run python tests/smoke_deep_agent.py "$MOCK_CONVERSATION_ID"

sleep 5
echo "== mock LangSmith received"
cat "$MOCK_LOG"
n=$(wc -l <"$MOCK_LOG")
if [ "$n" -lt 1 ]; then echo "FAIL: nothing reached mock LangSmith"; exit 1; fi
grep -q '"project": "smoke-project"' "$MOCK_LOG" || { echo "FAIL: project header missing"; exit 1; }

echo "== collector processors (checked in the file archive)"
archive=collector/data/traces.jsonl
grep -q '"key":"langsmith.metadata.source","value":{"stringValue":"elevenlabs"}' "$archive" \
  || { echo "FAIL: transform/tag_source did not tag ElevenLabs spans"; exit 1; }
grep -q '"key":"langsmith.metadata.latency_bucket"' "$archive" \
  || { echo "FAIL: elevenlabs processor did not add latency_bucket"; exit 1; }
grep -q 'slow-turn' "$archive" || { echo "FAIL: elevenlabs processor did not tag the slow turn"; exit 1; }
if grep -q 'elevenlabs.telephony' "$archive"; then echo "FAIL: telephony attributes not redacted"; exit 1; fi
echo "source tag, slow-turn tag, and redaction all applied"
echo "PASS: $n export(s) reached LangSmith (mock) via the collector"
