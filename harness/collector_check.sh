#!/usr/bin/env bash
# Offline check of the shared collector: send every vendor fixture through it to a mock
# LangSmith, then check what it exported (source tags, vendor fix-ups, the ElevenLabs
# processor, redaction) against each vendor's expected.json. Needs Docker; no accounts.
# Run from the repo root:
#   bash harness/collector_check.sh
# Set SKIP_COLLECTOR_BUILD=1 to reuse an otelcol-langsmith-examples:dev image you
# already built (CI builds it with a layer cache first).
#
# Uses its own compose project, ports and data folder, so a collector you already run
# (ports 4317/4318, collector/data/traces.jsonl) is left alone.
set -euo pipefail
cd "$(dirname "$0")/.."

export OTLP_HTTP_PORT="${CHECK_OTLP_HTTP_PORT:-14318}" OTLP_GRPC_PORT="${CHECK_OTLP_GRPC_PORT:-14317}"
export ELEVENLABS_WEBHOOK_PORT="${CHECK_WEBHOOK_PORT:-14319}"
export MOCK_PORT="${CHECK_MOCK_PORT:-19999}"
export MOCK_LOG=/tmp/harness_mock_langsmith.$$.log
export COLLECTOR_DATA_DIR=./collector/data/harness-check
export OTEL_COLLECTOR_URL="http://localhost:$OTLP_HTTP_PORT"
COMPOSE=(docker compose -p harness-check)
BUILD=(--build)
[ "${SKIP_COLLECTOR_BUILD:-}" = 1 ] && BUILD=()
archive="$COLLECTOR_DATA_DIR/traces.jsonl"

fail() { echo "FAIL: $1"; exit 1; }
for port in "$OTLP_HTTP_PORT" "$OTLP_GRPC_PORT" "$MOCK_PORT"; do
  python3 -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1', $port)) == 0)" \
    || fail "port $port is in use; set CHECK_OTLP_HTTP_PORT, CHECK_OTLP_GRPC_PORT or CHECK_MOCK_PORT"
done
mkdir -p "$COLLECTOR_DATA_DIR"
rm -f "$archive" "$MOCK_LOG"

python3 -m harness.mock_langsmith &
MOCK=$!
cleanup() {
  kill "$MOCK" 2>/dev/null || true
  LANGSMITH_API_KEY=unused "${COMPOSE[@]}" down >/dev/null 2>&1 || true  # down needs the variable set
  rm -f "$MOCK_LOG"
}
trap cleanup EXIT

LANGSMITH_API_KEY=mock-key LANGSMITH_PROJECT=harness-check \
LANGSMITH_OTLP_TRACES_ENDPOINT="http://host.docker.internal:$MOCK_PORT/otel/v1/traces" \
  "${COMPOSE[@]}" up -d ${BUILD[@]+"${BUILD[@]}"}
for _ in $(seq 30); do
  curl -s -o /dev/null -X POST -H 'Content-Type: application/json' -d '{}' "$OTEL_COLLECTOR_URL/v1/traces" && break
  sleep 1
done

echo "== send every fixture, plus the probe spans, through the collector"
python3 -m harness.send --via collector
python3 -m harness.collector_probe send "$OTEL_COLLECTOR_URL/v1/traces"

# Wait until the archive holds every vendor's spans and the export reached the mock.
for _ in $(seq 30); do
  if [ -s "$archive" ] && grep -q '"path": "/otel/v1/traces"' "$MOCK_LOG" 2>/dev/null \
    && python3 -m harness.check --archive "$archive" >/dev/null 2>&1; then break; fi
  sleep 1
done

echo "== mock LangSmith received"
cat "$MOCK_LOG" 2>/dev/null || true
grep -q '"path": "/otel/v1/traces"' "$MOCK_LOG" || fail "nothing reached LangSmith (mock)"
grep -q '"project": "harness-check"' "$MOCK_LOG" || fail "Langsmith-Project header missing"
grep -q '"has_api_key": true' "$MOCK_LOG" || fail "x-api-key header missing"

echo "== ElevenLabs processor and the probe spans"
grep -q '"key":"langsmith.metadata.latency_bucket"' "$archive" || fail "elevenlabs processor did not add latency_bucket"
grep -q 'slow-turn' "$archive" || fail "elevenlabs processor did not tag the slow turn"
python3 -m harness.collector_probe check "$archive"

echo "== what the collector exported, per vendor"
python3 -m harness.check --archive "$archive"
echo "PASS: every vendor's spans were tagged, fixed up, and exported as expected"
