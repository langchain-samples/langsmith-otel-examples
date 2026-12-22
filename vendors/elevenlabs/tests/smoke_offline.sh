#!/usr/bin/env bash
# End-to-end check with no accounts: mock ElevenLabs + mock LangSmith, real bridge,
# real deep agent (scripted model), and the shared collector from the repo root.
# Run from vendors/elevenlabs:
#   bash tests/smoke_offline.sh            # through the collector (TRACE_VIA=collector)
#   bash tests/smoke_offline.sh direct     # straight to LangSmith, no collector
set -euo pipefail
cd "$(dirname "$0")/.."
REPO_ROOT=../..
COMPOSE=(docker compose -f "$REPO_ROOT/docker-compose.yml" -p smoke)

MODE="${1:-collector}"
export TRACE_VIA="$MODE"
MOCK_CONVERSATION_ID="conv_smoke_$(date +%s)"
export MOCK_CONVERSATION_ID
export MOCK_LOG=/tmp/mock_langsmith.log
export LANGSMITH_PROJECT=smoke-project
# Own ports and data folder, so a collector you already run is left alone.
export OTLP_HTTP_PORT=24318 OTLP_GRPC_PORT=24317 ELEVENLABS_WEBHOOK_PORT=24319 COLLECTOR_DATA_DIR=./collector/data/smoke
archive="$REPO_ROOT/collector/data/smoke/traces.jsonl"
for port in 9998 9999 "$OTLP_HTTP_PORT" "$OTLP_GRPC_PORT"; do
  python3 -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1', $port)) == 0)" \
    || { echo "FAIL: port $port is in use"; exit 1; }
done
mkdir -p "$REPO_ROOT/collector/data/smoke"
rm -f "$archive"  # check only this run's spans

uv run python tests/mock_services.py >/tmp/mock_services.log 2>&1 &
MOCKS=$!
cleanup() {
  kill "$MOCKS" 2>/dev/null || true
  # down still interpolates the compose file, which requires LANGSMITH_API_KEY
  [ "$MODE" = collector ] && LANGSMITH_API_KEY=unused "${COMPOSE[@]}" down >/dev/null 2>&1 || true
}
trap cleanup EXIT

if [ "$MODE" = collector ]; then
  LANGSMITH_API_KEY=smoke-key \
  LANGSMITH_OTLP_TRACES_ENDPOINT=http://host.docker.internal:9999/otel/v1/traces \
    "${COMPOSE[@]}" up -d --build
  # Apps talk only to the collector; they never get the LangSmith key or URL.
  APP_ENV=(env -u LANGSMITH_API_KEY -u LANGSMITH_ENDPOINT "OTEL_COLLECTOR_URL=http://localhost:$OTLP_HTTP_PORT")
elif [ "$MODE" = direct ]; then
  # Pin every LangSmith URL to the mock so nothing reaches a real workspace.
  APP_ENV=(env LANGSMITH_API_KEY=smoke-key LANGSMITH_ENDPOINT=http://localhost:9999
    LANGSMITH_OTLP_TRACES_ENDPOINT=http://localhost:9999/otel/v1/traces)
else
  echo "usage: $0 [collector|direct]"; exit 2
fi
sleep 3

echo "== bridge ($MODE): pull from mock ElevenLabs"
"${APP_ENV[@]}" BRIDGE_STATE_FILE=/tmp/smoke_bridge_state.json ELEVENLABS_API_KEY=fake \
  ELEVENLABS_API_BASE=http://localhost:9998 \
  uv run python -m demo.bridge.sync --agent-id '' --since-hours 1
rm -f /tmp/smoke_bridge_state.json

echo "== deep agent ($MODE): scripted model, same conversation ID"
"${APP_ENV[@]}" PYTHONPATH=. uv run python tests/smoke_deep_agent.py "$MOCK_CONVERSATION_ID"

sleep 5
echo "== mock LangSmith received"
cat "$MOCK_LOG"
fail() { echo "FAIL: $1"; exit 1; }
grep -q '"path": "/otel/v1/traces"' "$MOCK_LOG" || fail "no OTLP export reached LangSmith"
grep -q '"project": "smoke-project"' "$MOCK_LOG" || fail "Langsmith-Project header missing"

if [ "$MODE" = direct ]; then
  grep -q '"content_type": "application/json"' "$MOCK_LOG" || fail "bridge did not post OTLP JSON"
  grep -q '"path": "/otel/v1/traces"' "$MOCK_LOG" || fail "no OTLP export reached LangSmith"
  [ "$(grep -c '"has_conversation_id": true' "$MOCK_LOG")" -ge 1 ] || fail "conversation ID missing from a payload"
  grep -q '"has_trace_id": true' "$MOCK_LOG" || fail "deterministic traceId missing from a payload"
  grep -q '"has_parent_span_id": true' "$MOCK_LOG" || fail "deep agent did not parent under the mapped tool span"
  echo "PASS (direct): bridge and deep agent posted OTLP to LangSmith (mock) with nested trace IDs"
  exit 0
fi

echo "== collector processors (checked in the file archive)"
grep -q '"key":"langsmith.metadata.source","value":{"stringValue":"elevenlabs"}' "$archive" \
  || fail "transform/tag_source did not tag ElevenLabs spans"
grep -q '"key":"langsmith.metadata.latency_bucket"' "$archive" || fail "elevenlabs processor did not add latency_bucket"
grep -q 'slow-turn' "$archive" || fail "elevenlabs processor did not tag the slow turn"
grep -q 'elevenlabs.telephony' "$archive" && fail "telephony attributes not redacted"
# Nested IDs: same traceId on both sources, deep agent parentSpanId = mapped tool spanId.
TRACE_ID=$(python3 -c "import hashlib,os; print(hashlib.sha256(os.environ['MOCK_CONVERSATION_ID'].encode()).hexdigest()[:32])")
PARENT_SPAN=$(python3 -c "import hashlib,os; print(hashlib.sha256(f\"{os.environ['MOCK_CONVERSATION_ID']}:tool:lookup_appointments:0\".encode()).hexdigest()[:16])")
grep -q "$TRACE_ID" "$archive" || fail "deterministic traceId missing from collector archive"
grep -q "$PARENT_SPAN" "$archive" || fail "mapped tool spanId / deep-agent parentSpanId missing from collector archive"
echo "source tag, slow-turn tag, redaction, and nested trace IDs all applied"
echo "PASS (collector): both sources reached LangSmith (mock) via the collector"
