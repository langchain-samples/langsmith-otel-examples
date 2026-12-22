# LiveKit Agents → LangSmith

[LiveKit Agents](https://docs.livekit.io/agents/) emits OpenTelemetry GenAI spans itself, so a voice agent built on it can trace to LangSmith with a tracer provider and an OTLP exporter. No bridge and no polling. Two small fix-ups make the raw spans read well in LangSmith.

Part of [langsmith-otel-examples](../../README.md).

> **Status:** prototype. The fixture is a real trace from `livekit-agents` 1.9.4, recorded offline with a scripted model. A run against a live LiveKit room has not been tested yet.

![LiveKit Agents to LangSmith data flow](../../docs/diagrams/livekit-dataflow.svg)

## What you get in LangSmith

| | Raw (no fix-ups) | With fix-ups |
| --- | --- | --- |
| LLM runs for 3 model calls | 10: each call shows up 3 times, plus agent startup | 3, each with messages, tool definitions and token usage |
| Tool runs | 1, with arguments and result | 1, same |
| Agent turns | chain runs with empty inputs and outputs (the text is in metadata) | chain runs with what the caller said as input and the reply as output |
| Thread | one per room (`thread_id` = room name) | same |

Raw output is already usable, which most vendors can't say. The extra LLM runs come from LiveKit putting `gen_ai.request.model` on spans that aren't model calls: the wrappers `llm_node`, `llm_request_run` and `start_agent_activity`, and in voice sessions `user_turn` (the STT model), `tts_node` and `tts_request` (the TTS model). LangSmith treats any span with a model name as an LLM run, so these inflate LLM counts and make cost and latency charts look wrong. The fixture is a text-only session, so it has no STT or TTS spans; a test covers them with synthetic spans.

## How it works

1. **Export.** [`langsmith_tracing.py`](langsmith_tracing.py) builds an OpenTelemetry SDK `TracerProvider` with an OTLP/HTTP exporter and hands it to LiveKit with `livekit.agents.telemetry.set_tracer_provider`.
2. **Threads.** The same call passes `metadata={"langsmith.metadata.thread_id": <room name>}`. LiveKit stamps it on every span, so one call becomes one LangSmith thread.
3. **Fix-ups.**
   - **Run types.** Real model calls set `gen_ai.operation.name` to `chat`, `generate_content` or `text_completion`. Every other `livekit-agents` span with a model name gets `langsmith.span.kind=chain`. Keying on the operation instead of span names keeps working when LiveKit adds wrapper spans.
   - **Turn text.** Copy each `agent_turn`'s `lk.pii.user_input` and `lk.pii.response.text` to `input.value` and `output.value`.

   Where they run depends on `TRACE_VIA`:
   - **`collector`** (default): `transform/livekit` in the [shared collector](../../collector/config.yaml) applies both. The collector also tags spans `source=livekit`, removes SIP attributes, participant identity and room name, and holds the LangSmith key.
   - **`direct`**: `LangSmithFixups` in `langsmith_tracing.py` wraps the OTLP exporter and applies both just before export. It runs at export time because LiveKit sets the model and operation after a span starts, and ended spans are read-only.

[`mapping.py`](mapping.py) is the same rules in stdlib Python over OTLP JSON. The [harness](../../harness/) uses it to predict LangSmith's runs, Tests check that the three copies of the rule list the same operations, and `harness/collector_check.sh` sends voice-style spans (STT, TTS, a model call, an agent turn) through the real collector to check its result.

## Add it to your agent

Copy `langsmith_tracing.py` next to your agent and call it at the top of the entrypoint, before the session starts:

```python
from langsmith_tracing import setup_langsmith_tracing


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    provider = setup_langsmith_tracing(thread_id=ctx.room.name, service_name="my-voice-agent")

    async def flush_traces() -> None:
        provider.force_flush()

    ctx.add_shutdown_callback(flush_traces)
    ...
```

LiveKit runs each job in its own process by default, so the thread ID applies to one call. With the thread executor (`job_executor_type=JobExecutorType.THREAD`, the default on Windows and in Jupyter), jobs share one process and one tracer provider, so concurrent calls all get the thread ID of the call that started last. Use the process executor, or LangSmith's own LiveKit integration (see Limits). Flush on shutdown, or the last spans of a call can be lost when the job process exits.

[`example_agent.py`](example_agent.py) is a complete agent (STT, LLM and TTS on LiveKit Inference, plus a `lookup_order` tool):

```bash
cd vendors/livekit
cp .env.example .env   # LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET; LangSmith settings for direct
uv sync
docker compose -f ../../docker-compose.yml up -d --build   # skip with TRACE_VIA=direct
uv run python example_agent.py dev                         # join the room from the LiveKit Agents playground
```

With the collector, put your LangSmith key in the repo root `.env` (see [`../../.env.example`](../../.env.example)).

## Personal data

- `allow_pii=False` in `setup_langsmith_tracing` tells LiveKit to drop transcripts and tool payloads (`lk.pii.*`) before export. Agent turns then have no inputs or outputs in LangSmith.
- `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false` omits message content from LLM spans. It defaults to on. Set it in the environment or `.env`; `example_agent.py` loads `.env` before importing LiveKit, which reads the variable at import.
- Leave LiveKit's `RecordingOptions.input_delta` off (the default). With it on, each LLM span records only the messages added since the previous call, so LangSmith's LLM runs would show partial inputs.
- The collector's `transform/redact` removes `lk.sip.*`, `lk.pii.sip.*`, participant identity and room name from resource, span and span event attributes. It's an example policy, not complete: transcripts and tool payloads still go through. With `TRACE_VIA=direct` nothing is redacted.

## Re-record the fixture

[`fixtures/record.py`](fixtures/record.py) runs a text-only `AgentSession` with a scripted model and an in-memory exporter, so it needs no LiveKit server, model or keys. Re-record after upgrading `livekit-agents`, then run the checks and update `expected.json` if LiveKit's spans changed:

```bash
cd vendors/livekit
uv run python fixtures/record.py room-demo-0001 > fixtures/support_call.json
cd ../.. && uv run python -m harness.check livekit && uv run pytest
```

## Project layout

```
langsmith_tracing.py   tracer provider + OTLP exporter; LangSmithFixups exporter wrapper for direct mode
example_agent.py       minimal LiveKit voice agent wired to LangSmith
mapping.py             the fix-ups as stdlib Python over OTLP JSON (used by the harness)
expected.json          what LangSmith should show, raw and with fix-ups
fixtures/
  support_call.json    real livekit-agents 1.9.4 trace: 2 turns, 3 model calls, 1 tool call
  record.py            regenerates support_call.json offline
```

## Limits to know

- Not yet tested against a live LiveKit room, or read back from a real LangSmith project (`harness/verify.py` exists for that).
- The run-type rule depends on LiveKit setting `gen_ai.operation.name` only on real inference spans, as 1.9.4 does. Re-record the fixture and rerun the checks after upgrading.
- STT and TTS spans become chain runs, so speech timings show as latency and metadata only. LangSmith's own LiveKit integration (`langsmith.integrations.livekit`, beta) takes a different approach: it makes STT and TTS LLM runs with audio attached, and keeps thread IDs separate per conversation even with the thread executor. This sample uses chain runs so the token-bearing LLM runs count only real model calls, and so the same rule works in the collector without an SDK. Try the integration if you want audio in LangSmith; the two shouldn't be combined on one provider.
