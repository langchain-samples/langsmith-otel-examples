# Strands Agents → LangSmith

[Strands Agents](https://strandsagents.com/) (AWS) emits OpenTelemetry GenAI spans itself, so an agent built on it can trace to LangSmith with a tracer provider and an OTLP exporter. One fix-up corrects the run types, and one environment variable keeps token usage on model runs only.

Part of [langsmith-otel-examples](../../README.md).

> **Status:** prototype. The fixture is a real trace from `strands-agents` 1.70.0, recorded offline with a scripted model. Tested live in December 2026 against self-hosted LangSmith 0.18, with `openai/gpt-5.4-mini` through the LangSmith LLM Gateway: `raw`, `collector` and `direct` sessions all matched `expected.json` (read back with `live_check.py`).

![Strands Agents to LangSmith data flow](../../docs/diagrams/strands-dataflow.svg)

## What you get in LangSmith

| | Strands defaults | With the semconv opt-in | Fix-up (with or without the opt-in) |
| --- | --- | --- | --- |
| LLM runs for 3 model calls | 8: every span except the tool call is an LLM run | 5: each agent call is an extra LLM run | 3, each with messages and token usage |
| Inputs and outputs | on model and agent runs, read from span events | on every run, from span attributes | same as before the fix-up |
| Token usage | on 5 runs: the 3 model calls, and again on the 2 agent runs that contain them | on the 3 model calls only | same as before the fix-up |
| Tool runs | 1, named `lookup_order`, with arguments and result | same | same |
| Agent runs | LLM runs with the user's message and the reply | same | chain runs, same contents |
| Thread | one per conversation (`trace_attributes`) | same | same |

By default Strands writes prompts and completions as GenAI **span events** (`gen_ai.user.message`, `gen_ai.choice` and so on). LangSmith reads those, so messages show up without any setting. Two things still need work:

- **Run types.** `invoke_agent` and the event-loop spans carry `gen_ai.request.model`, and LangSmith treats any span with a model name as an LLM run. The fix-up below marks them as chains.
- **Token usage on agent runs.** By default `invoke_agent` spans repeat the token counts of the model calls inside them. Setting

```bash
OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental,gen_ai_span_attributes_only,gen_ai_usage_on_model_spans_only
```

records token usage only on `chat` spans (`gen_ai_usage_on_model_spans_only`), switches to the current GenAI attribute names (`gen_ai_latest_experimental`), and puts messages in span attributes (`gen_ai_span_attributes_only`). `langsmith_tracing.py` adds these three values for you and keeps any others already in the variable.

Set all three or none. `gen_ai_latest_experimental` on its own moves messages into a `gen_ai.client.inference.operation.details` event that LangSmith doesn't read, so model runs lose their inputs. A test in this folder checks that.

The variable is process-wide: other OpenTelemetry GenAI instrumentation in the same process (OpenAI, Bedrock, LangChain instrumentors) reads it too and may change its attribute names.

## How it works

1. **Export.** [`langsmith_tracing.py`](langsmith_tracing.py) adds the semconv opt-in and installs a global `TracerProvider` with an OTLP/HTTP exporter. If an OTel SDK provider is already installed (ADOT, `opentelemetry-instrument`, `StrandsTelemetry`), it adds the exporter to that provider instead, because the global provider can only be set once. Strands picks up the global provider when the first `Agent` is created.
2. **Threads.** Pass `trace_attributes=thread_attributes(<conversation id>)` to the `Agent`. Strands copies trace attributes onto every span it creates, so the conversation becomes one LangSmith thread.
3. **Fix-up.** Only `chat` spans are model calls and only `execute_tool` spans are tool calls. Every other Strands operation (`invoke_agent`, `execute_event_loop_cycle`, multi-agent nodes) gets `langsmith.span.kind=chain`.

   Where it runs depends on `TRACE_VIA`:
   - **`collector`** (default): `transform/strands` in the [shared collector](../../collector/config.yaml). The collector also tags spans `source=strands` and holds the LangSmith key.
   - **`direct`** (comparison only): LangSmith's own Strands exporter, `LangSmithSpanExporter` from `langsmith[strands-agents]` ([docs](https://docs.langchain.com/langsmith/trace-with-strands-agents)), rewrites spans inside the agent process. With the opt-in it gives the same runs as the collector, and a test checks that.

   Direct mode puts translation code in your app's path. Use it only to compare with the collector. What it does differently:
   - It rewrites every span the provider exports, not only Strands' spans. Keep other instrumentation on a separate provider.
   - It sets `ls_provider=amazon_bedrock` on every LLM run that carries `gen_ai.system`, whatever the model. Without the opt-in, Strands sets `gen_ai.system` on its own model spans, so an OpenAI model shows as Bedrock. With the opt-in, Strands writes `gen_ai.provider.name` instead and the label is not set. Other instrumentors' spans that carry `gen_ai.system` are still labelled.
   - Its operation table is narrower. Without the opt-in, some multi-agent spans (`invoke_swarm`) stay LLM runs that the collector would mark as chains.
   - Nothing passes through the collector, so there are no source tags, no redaction and no other backends.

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

[`example_agent.py`](example_agent.py) is a complete agent with a `lookup_order` tool, the same conversation as the fixture. By default it uses Strands' default model, Claude on Amazon Bedrock. With `MODEL_PROVIDER=openai` it uses Strands' OpenAI model against any OpenAI-compatible endpoint (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`), such as the LangSmith LLM Gateway:

```bash
cd vendors/strands
cp .env.example .env   # model settings; LangSmith settings for direct and raw
uv sync
docker compose -f ../../docker-compose.yml up -d --build   # skip with TRACE_VIA=direct or raw
uv run python example_agent.py                             # prints the thread ID
```

With the collector, put your LangSmith key in the repo root `.env` (see [`../../.env.example`](../../.env.example)). `TRACE_VIA=raw` sends straight to LangSmith with no fix-up, to see the "With the semconv opt-in" column of the table above.

### Check a live session

[`live_check.py`](live_check.py) reads a session's runs back from LangSmith with `client.runs.query()`, compares them with the `raw` or `mapped` section of `expected.json`, and can make the trace with the tool call public:

```bash
TRACE_VIA=raw LANGSMITH_PROJECT=langsmith-otel-strands-raw uv run python example_agent.py chat-test-0001
uv run python live_check.py --project langsmith-otel-strands-raw --stage raw --thread chat-test-0001 --share
```

For the collector, the project is the collector's `LANGSMITH_PROJECT` and the stage is `mapped`. A real model can take another path than the scripted fixture (a second tool call, say), so read a count mismatch before treating it as a bug.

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

`uv run pytest` in this folder also re-records live: it checks the installed Strands version against `expected.json`, checks direct mode through LangSmith's exporter, and checks what Strands' defaults and a partial opt-in give.

## Project layout

```
langsmith_tracing.py   semconv opt-in, OTLP exporter on a new or existing tracer provider; LangSmith's exporter for direct mode
example_agent.py       minimal Strands agent wired to LangSmith (Bedrock, or any OpenAI-compatible endpoint)
live_check.py          reads a live session back from LangSmith, compares with expected.json, shares a trace
mapping.py             the fix-up as stdlib Python over OTLP JSON (used by the harness)
expected.json          what LangSmith should show, raw and with the fix-up
fixtures/
  support_chat.json    real strands-agents 1.70.0 trace: 2 agent calls, 3 model calls, 1 tool call
  record.py            regenerates support_chat.json offline
tests/test_tracing.py  records a live session and checks collector and direct results
tests/test_example_agent.py  the OpenAI-compatible model setup and live_check.py, offline
```

## Limits to know

- Tested live only with an OpenAI model through the LangSmith LLM Gateway. The default Bedrock model has not been run live.
- `OTEL_SEMCONV_STABILITY_OPT_IN` is read when Strands creates its tracer, so it has to be set before the first `Agent`. Setting it later has no effect until the process restarts.
- The opt-in tokens are experimental in Strands and may be renamed. Re-record and rerun the checks after upgrading.
- LangSmith's Strands exporter labels a model run's provider as Amazon Bedrock when the span carries `gen_ai.system`, which Strands only sets without the opt-in. Other instrumentation on the same provider gets the same label.
