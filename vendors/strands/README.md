# Strands Agents → LangSmith

[Strands Agents](https://strandsagents.com/) (AWS) emits OpenTelemetry GenAI spans itself, so an agent built on it can trace to LangSmith with a tracer provider and an OTLP exporter. One environment variable makes the messages readable, and one fix-up corrects the run types.

Part of [langsmith-otel-examples](../../README.md).

> **Status:** prototype. The fixture is a real trace from `strands-agents` 1.70.0, recorded offline with a scripted model. A run against a real model, and a read-back from a real LangSmith project, have not been tested yet.

![Strands Agents to LangSmith data flow](../../docs/diagrams/strands-dataflow.svg)

## What you get in LangSmith

| | Strands defaults | With the semconv opt-in | Opt-in plus fix-up |
| --- | --- | --- | --- |
| LLM runs for 3 model calls | 8: every span is an LLM run | 5: each agent call is an extra LLM run | 3, each with messages and token usage |
| Inputs and outputs | none (messages are span events) | on every run | same |
| Tool runs | 1, empty | 1, with arguments and result | same |
| Agent runs | LLM runs, empty | LLM runs with the user's message and the reply | chain runs, same contents |
| Thread | one per conversation (`trace_attributes`) | same | same |

By default Strands writes prompts and completions as **span events**. LangSmith's OTLP endpoint reads span attributes, not events, so every run arrives empty. Setting

```bash
OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only
```

switches Strands to the current GenAI attribute names (`gen_ai_latest_experimental`), puts messages in span attributes (`gen_ai_span_attributes_only`), and records token usage only on `chat` spans so trace totals aren't counted twice (`gen_ai_usage_on_model_spans_only`). `langsmith_tracing.py` sets it for you unless it's already set.

The remaining problem is `invoke_agent`: it carries `gen_ai.request.model`, and LangSmith treats any span with a model name as an LLM run.

## How it works

1. **Export.** [`langsmith_tracing.py`](langsmith_tracing.py) sets the semconv opt-in and installs a global `TracerProvider` with an OTLP/HTTP exporter. Strands picks up the global provider when the first `Agent` is created.
2. **Threads.** Pass `trace_attributes=thread_attributes(<conversation id>)` to the `Agent`. Strands copies trace attributes onto every span it creates, so the conversation becomes one LangSmith thread.
3. **Fix-up.** Only `chat` spans are model calls and only `execute_tool` spans are tool calls. Every other Strands operation (`invoke_agent`, `execute_event_loop_cycle`, multi-agent nodes) gets `langsmith.span.kind=chain`.

   Where it runs depends on `TRACE_VIA`:
   - **`collector`** (default): `transform/strands` in the [shared collector](../../collector/config.yaml). The collector also tags spans `source=strands` and holds the LangSmith key.
   - **`direct`**: LangSmith's own Strands exporter, `LangSmithSpanExporter` from `langsmith[strands-agents]` ([docs](https://docs.langchain.com/langsmith/trace-with-strands-agents)). It sets the same run types, and also turns span events into attributes, so it works even without the opt-in.

[`mapping.py`](mapping.py) is the same rule in stdlib Python over OTLP JSON. The [harness](../../harness/) uses it to predict LangSmith's runs, and a test checks that it agrees with the collector.

## Add it to your agent

Copy `langsmith_tracing.py` next to your agent and call it once at startup, before creating any `Agent`:

```python
from langsmith_tracing import setup_langsmith_tracing, thread_attributes

provider = setup_langsmith_tracing(service_name="my-agent")

from strands import Agent

agent = Agent(tools=[...], trace_attributes=thread_attributes(conversation_id))
agent("...")
provider.force_flush()  # before a short-lived process exits
```

[`example_agent.py`](example_agent.py) is a complete agent with a `lookup_order` tool. It uses Strands' default model, Claude on Amazon Bedrock:

```bash
cd vendors/strands
cp .env.example .env   # AWS_REGION and AWS credentials; LangSmith settings for direct
uv sync
docker compose -f ../../docker-compose.yml up -d --build   # skip with TRACE_VIA=direct
uv run python example_agent.py
```

With the collector, put your LangSmith key in the repo root `.env` (see [`../../.env.example`](../../.env.example)).

## Personal data

- Prompts, completions, system prompts, and tool arguments and results are exported in full. To leave them out, Strands supports a redaction token in the same variable: `gen_ai_unredacted_attributes=<list>`. Once it's present, sensitive attributes not on the list are redacted.
- Add your own rules to the collector's `transform/redact` for anything else. With `TRACE_VIA=direct` nothing passes through the collector.

## Re-record the fixture

[`fixtures/record.py`](fixtures/record.py) runs a Strands `Agent` with a scripted model and an in-memory exporter, so it needs no model, keys or network. Re-record after upgrading `strands-agents`, then run the checks and update `expected.json` if Strands' spans changed:

```bash
cd vendors/strands
OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only \
  uv run python fixtures/record.py chat-demo-0001 > fixtures/support_chat.json
uv run pytest
cd ../.. && uv run python -m harness.check strands && uv run pytest
```

`uv run pytest` in this folder also re-records live: it checks the installed Strands version against `expected.json`, checks direct mode through LangSmith's exporter, and checks that Strands' defaults still lose the messages.

## Project layout

```
langsmith_tracing.py   semconv opt-in, tracer provider + OTLP exporter; LangSmith's exporter for direct mode
example_agent.py       minimal Strands agent wired to LangSmith (Claude on Bedrock)
mapping.py             the fix-up as stdlib Python over OTLP JSON (used by the harness)
expected.json          what LangSmith should show, raw and with the fix-up
fixtures/
  support_chat.json    real strands-agents 1.70.0 trace: 2 agent calls, 3 model calls, 1 tool call
  record.py            regenerates support_chat.json offline
tests/test_tracing.py  records a live session and checks collector and direct results
```

## Limits to know

- Not yet tested against a real model, or read back from a real LangSmith project (`harness/verify.py` exists for that).
- `OTEL_SEMCONV_STABILITY_OPT_IN` is read when Strands creates its tracer, so it has to be set before the first `Agent`. Setting it later has no effect until the process restarts.
- The opt-in tokens are experimental in Strands and may be renamed. Re-record and rerun the checks after upgrading.
- LangSmith's Strands exporter labels every model run's provider as Amazon Bedrock when spans carry `gen_ai.system`, which only happens without the opt-in.
