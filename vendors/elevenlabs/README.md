# ElevenLabs voice agent + deep agent → one LangSmith, through an OTel Collector

A voice agent built on [ElevenLabs Agents](https://elevenlabs.io/docs/eleven-agents/overview) hands harder questions to a [LangChain deep agent](https://docs.langchain.com/oss/python/deepagents/overview). Both send OpenTelemetry traces to one [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/), which maps ElevenLabs' attributes to LangSmith's and forwards everything to LangSmith and anywhere else you need. ElevenLabs posts each finished call to the collector itself, so nothing else runs in the path. In LangSmith, the phone call and the deep agent work it triggered show up in the **same thread**. Use the collector. One setting, `TRACE_VIA`, also lets the apps send straight to LangSmith, so you can show what the collector adds (see [With or without a collector](#with-or-without-a-collector)).

![ElevenLabs to LangSmith data flow](../../docs/diagrams/elevenlabs-dataflow.svg)

Part of [langsmith-otel-examples](../../README.md). The collector is the repo's [shared collector](../../collector/), and [`mapping.py`](mapping.py) and [`expected.json`](expected.json) plug this vendor into the repo's [test harness](../../harness/).

> **Status:** prototype, tested live against self-hosted LangSmith 0.18 in December 2026, through the collector and direct. The synthetic clinic data is not real; don't put real health information into the demo agent.

## What you get in LangSmith

- **One thread per call.** Every span from both systems carries `thread_id = <ElevenLabs conversation ID>`, so the Threads view shows the call transcript and the deep agent traces side by side.
- **Readable voice traces.** The collector's `elevenlabs` processor maps ElevenLabs' `elevenlabs.*` attributes to LangSmith fields. The conversation becomes a chain run with the transcript as input and the post-call analysis (success, summary, evaluation criteria) as output. Each agent reply becomes an LLM run with the conversation so far as input, plus model, token usage, and cost. Each tool call becomes a tool run with its parameters and result. Latency metrics such as `convai_ttf_audio_since_silence_ms` land in metadata.
- **One place for evals and monitoring.** Run online evaluators or annotation queues over whole calls, filter by `agent_id` or `elevenlabs_conversation_id`, and compare voice-layer cost with deep agent cost in one project.

Without the translation step, LangSmith still accepts ElevenLabs traces, but every run has empty inputs and outputs and the data only appears as `otel.span.elevenlabs.*` metadata.

## Ways to get ElevenLabs traces out (with and without webhooks)

| Mode | How | Needs a public endpoint? | Notes |
| --- | --- | --- | --- |
| **Push to the collector** (recommended) | Post-call webhook → the collector's `elevenlabs_webhook` receiver | Yes, the collector | Nothing to run but the collector, which checks the signature. One complete trace per call, seconds after analysis finishes. See [Push mode](#push-mode-webhook-to-the-collector). |
| **Pull** | `demo/bridge/sync.py` polls `GET /v1/convai/conversations/{id}?format=opentelemetry` and forwards each trace to the collector unchanged | No, outbound HTTPS only | For local runs without a tunnel, and for backfill. |
| **Push, straight to LangSmith** | Post-call webhook to LangSmith's `/otel/v1/traces` with custom headers | Yes (LangSmith's) | Nothing to run at all, but nothing maps the trace: every run is a generic chain with no inputs, outputs, tokens or thread. |
| **Live** | Monitoring WebSocket with `events_format=opentelemetry` | No | Enterprise or feature flag. Lower fidelity: no latency metrics or durations, tool results only on request. Not implemented here. |

All modes share one trace ID per conversation, so you can mix them (for example, live monitoring plus pull for the durable record).

Push to the collector is the target setup. Pull is the easiest way to try it locally, because push needs a tunnel so ElevenLabs can reach your collector. Both deliver the same OTLP export, and the collector maps it either way. Sending straight to LangSmith is the "nothing in between" option. It works today, but until LangSmith reads `elevenlabs.*` attributes itself, you get the bare runs described above.

## With or without a collector

Use the collector. Set `TRACE_VIA` in `.env`, or per command (a shell value overrides `.env`):

- **`TRACE_VIA=collector`** (default, recommended): ElevenLabs traces (pushed by ElevenLabs, or forwarded unchanged by the pull bridge) and the deep agent's traces go to the shared collector (see Quickstart step 1). The collector maps the ElevenLabs traces, adds LangSmith auth, tags and redaction, then fans out.
- **`TRACE_VIA=direct`**: no collector and no Docker. The bridge runs [`mapping.py`](mapping.py) itself and posts OTLP JSON straight to LangSmith's `/otel/v1/traces`, and the deep agent uses normal LangSmith SDK tracing.

Direct puts translation code in your own path: something has to fetch or receive every call, map it, and post it. That's the architecture to avoid. It's here to show what translation LangSmith needs, not as a deployment option. It also drops the collector's tags and redaction, other backends, keeping the LangSmith key in one place, and one place for batching, retry, sampling and filtering rules. If you only trace the deep agent, LangSmith SDK tracing straight to LangSmith is the normal setup.

| | `collector` | `direct` |
| --- | --- | --- |
| What you run | the shared collector (plus the pull bridge, only if you don't push) | the bridge |
| LangSmith API key held by | the collector only | each app |
| Voice traces with inputs, outputs, usage, cost | yes (`elevenlabs` processor) | yes (bridge runs `mapping.py`) |
| Voice call and deep agent in one thread | yes | yes |
| `source=elevenlabs` metadata | yes (`transform/tag_source`) | no (`ls_provider=elevenlabs` from the bridge is still there) |
| `slow-turn` tag and `latency_bucket` | yes (custom processor) | no |
| Phone numbers removed | yes (`transform/redact`) | **no**, sent to LangSmith as-is |
| Other backends (object storage, Dynatrace, ...) | add exporters | LangSmith only |

### Show both side by side

Make one call (Quickstart steps 2–4), then send it to two projects and compare them in LangSmith:

```bash
docker compose -f ../../docker-compose.yml --env-file .env up -d --build
uv run python -m demo.bridge.sync --conversation-id <conversation_id>      # -> elevenlabs-deepagent-demo

TRACE_VIA=direct LANGSMITH_PROJECT=elevenlabs-deepagent-demo-direct \
  uv run python -m demo.bridge.sync --conversation-id <conversation_id>    # -> ...-direct
```

`--conversation-id` re-sends even if the call was sent before. The runs match except for what the collector adds: `source`, `latency_bucket`, the `slow-turn` tag, and redaction. To compare the deep agent too, run it once each way:

```bash
uv run python -m demo.deep_agent.agent "Does Gold PPO cover physical therapy?"
TRACE_VIA=direct LANGSMITH_PROJECT=elevenlabs-deepagent-demo-direct \
  uv run python -m demo.deep_agent.agent "Does Gold PPO cover physical therapy?"
```

For a full call without a collector, run `demo.voice.chat` and `demo.bridge.sync` with `TRACE_VIA=direct`.

## Prerequisites

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- Docker, for the collector (not needed with `TRACE_VIA=direct`). Go is only needed to run the processor's and receiver's unit tests.
- A LangSmith account and API key ([cloud](https://smith.langchain.com) or self-hosted)
- An ElevenLabs account (below)
- An API key for the deep agent's model provider (Anthropic by default; any `init_chat_model` string works)

### Set up an ElevenLabs account

1. Sign up at [elevenlabs.io](https://elevenlabs.io/app/sign-up). Any plan with ElevenAgents access works. This demo uses text-only sessions by default, which ElevenLabs bills without audio.
2. [Create an API key](https://elevenlabs.io/app/api/api-keys) in the dashboard.
   - If you restrict the key's scope, give it **ElevenAgents** write access. `demo/voice/setup_agent.py` creates a tool and an agent, and `demo/voice/chat.py` starts conversations.
   - The pull bridge only needs ElevenAgents **read** access (`CONVAI_READ`). In production, give the bridge its own read-only key.
3. If your workspace uses data residency, note its regional API host and set `ELEVENLABS_API_BASE`.

To use an **existing** agent instead of the demo one, skip `setup_agent`, set `ELEVENLABS_AGENT_ID`, and run only the bridge (step 5 below).

## Quickstart

```bash
cd vendors/elevenlabs        # all commands run from this folder
cp .env.example .env        # fill in LANGSMITH_API_KEY, ELEVENLABS_API_KEY, ANTHROPIC_API_KEY
uv sync

# 1. Build and start the shared collector with this folder's .env (skip with TRACE_VIA=direct)
docker compose -f ../../docker-compose.yml --env-file .env up -d --build

# 2. Create the ElevenLabs agent and its client tool (writes ELEVENLABS_AGENT_ID to .env)
uv run python -m demo.voice.setup_agent

# 3. Optional: check the deep agent on its own
uv run python -m demo.deep_agent.agent "Does the Gold PPO plan cover physical therapy?"

# 4. Talk to the voice agent (type; add --mic to speak, after `uv sync --extra mic`)
uv run python -m demo.voice.chat
#   you> Hi, does the Gold PPO plan cover physical therapy, and when's the next opening?
#   you> /quit

# 5. Send finished calls to the collector, which maps them (wait ~1 minute for post-call analysis)
uv run python -m demo.bridge.sync       # or --watch to keep polling
```

Step 5 pulls calls so you don't need a tunnel. With [push](#push-mode-webhook-to-the-collector) set up, ElevenLabs sends each call to the collector itself and you skip it.

Open your LangSmith project (`LANGSMITH_PROJECT`, default `elevenlabs-deepagent-demo`) and go to **Threads**. The thread ID is the conversation ID printed by `demo.voice.chat`.

### Why the deep agent runs locally

`ask_care_navigator` is an ElevenLabs **client tool**. ElevenLabs sends the tool call over the conversation's WebSocket to the process holding the session (`demo/voice/chat.py`), which runs the deep agent and returns the answer. ElevenLabs never needs a URL for your code. To use the tool from the ElevenLabs dashboard's test widget or a phone number instead, make it a **server (webhook) tool** that calls an HTTPS endpoint hosting the deep agent.

## Push mode (webhook to the collector)

ElevenLabs posts the [OTLP export](https://elevenlabs.io/docs/eleven-agents/customization/opentelemetry-traces) for each finished call to the collector's `elevenlabs_webhook` receiver ([`collector/receivers/elevenlabs`](../../collector/receivers/elevenlabs)). The receiver checks `ElevenLabs-Signature` against the raw body and rejects anything unsigned, stale (over 30 minutes) or tampered with. It accepts the export with or without ElevenLabs' envelope, as JSON or protobuf, and ignores other post-call events. Each delivery is one complete trace, which is what the `elevenlabs` processor needs.

1. Expose the receiver's port 4319 over HTTPS. For a test: `ngrok http 4319`.
2. In ElevenLabs, create a workspace webhook pointing at `https://<host>/elevenlabs/webhook`, with HMAC auth. Copy its secret into `.env` as `ELEVENLABS_WEBHOOK_SECRET`, then restart the collector (Quickstart step 1). Without a secret, the receiver rejects every request.
3. In [Agents settings](https://elevenlabs.io/app/agents/settings), or on one agent with `platform_settings.workspace_overrides.webhooks`, set it as the post-call webhook, enable the **Transcript** event, turn on **Use OpenTelemetry format**, then turn on **Send directly to an OpenTelemetry collector**. Turn on **Enable retries** on the webhook.

Only port 4319 should be reachable from outside. The OTLP ports (4317, 4318) accept traces without auth, so keep them on localhost or a private network.

## The collector

The [shared collector](../../collector/config.yaml) has one traces pipeline for every vendor. The parts that matter here:

- **Receivers:** OTLP over HTTP (`:4318`) and gRPC (`:4317`), and `elevenlabs_webhook` (`:4319`) for signed ElevenLabs post-call webhooks.
- **`transform/tag_source`:** sets `langsmith.metadata.source=elevenlabs` on every span whose resource has `service.name=elevenlabs-convai`. A live ElevenLabs export (December 2026) uses that name and the `elevenlabs.convai` scope the Go processor matches, the same as the synthetic fixture (`fixtures/make_sample.py`). LangSmith shows it as run metadata, so you can filter on `source = elevenlabs`. The deep agent's spans already carry `source=deep-agent` from the LangSmith SDK, and a source your app set is kept. ElevenLabs' own conversation source (for example `post_call_webhook`) lands in `elevenlabs_source` so it doesn't collide.
- **`transform/livekit`:** only touches LiveKit spans; ElevenLabs spans pass through.
- **`elevenlabs`:** the custom processor described below.
- **`transform/redact`:** an example policy that deletes `elevenlabs.telephony.*` (phone numbers) before anything leaves the collector. Add your own PII rules here.
- **Exporters:** LangSmith (`otlp_http/langsmith`, with auth headers added here so apps never hold the LangSmith key), a rotating JSON file as an object-storage stand-in, and `debug`.

To fan out further, add exporters (for example `awss3`, `googlecloudstorage`, Dynatrace or Datadog OTLP endpoints) and list them in the pipeline. To send different sources to different places, add a `routing` connector keyed on `service.name` (`elevenlabs-convai` vs `care-navigator-deep-agent`).

**Self-hosted LangSmith:** set `LANGSMITH_OTLP_TRACES_ENDPOINT=https://<your-host>/api/v1/otel/v1/traces`. If you use an org-scoped key, set `LANGSMITH_WORKSPACE_ID` in the root `.env`; the collector sends it as `X-Tenant-Id`.

**Agents instead of projects:** LangSmith can route traces to an Agent with `Langsmith-Agent-Id` and `Langsmith-Agent-Environment` headers. Use those instead of `Langsmith-Project`, never both.

### The custom processor

[`collector/processors/elevenlabs`](../../collector/processors/elevenlabs) is a Go processor that does what the built-in processors can't. It does two things.

**Maps ElevenLabs traces to LangSmith's conventions** ([`mapping.go`](../../collector/processors/elevenlabs/mapping.go)): run types, the transcript as the conversation's input, analysis as its output, each reply's conversation so far as input, model, token usage and cost, tool parameters and results, and `thread_id` = conversation ID. It's a port of [`mapping.py`](mapping.py); its tests check both produce [`fixtures/conversation_mapped.json`](fixtures/conversation_mapped.json). Traces that were already mapped pass through unchanged.

**Flags slow turns.** It finds ElevenLabs agent turns, reads `elevenlabs.metric.convai_ttf_audio_since_silence_ms` (time from the caller going silent to the agent's first audio), and adds:

- `langsmith.metadata.latency_bucket`: `fast`, `ok`, or `slow`
- `langsmith.metadata.slow_turn`: `true` or `false`
- the `slow-turn` tag on `langsmith.span.tags` when the turn is over the threshold, keeping existing tags

```yaml
processors:
  elevenlabs:
    slow_turn_threshold_ms: 1200
    slow_turn_tag: slow-turn
```

In LangSmith, filter the project by the `slow-turn` tag to see every slow reply in context, or build a monitoring chart on `latency_bucket`. The sample conversation has one slow turn (the one waiting on a tool call).

The collector is built with the [OpenTelemetry Collector Builder](https://opentelemetry.io/docs/collector/extend/ocb/) (ocb). `docker compose up --build` builds it from [`collector/Dockerfile`](../../collector/Dockerfile) and [`collector/builder-config.yaml`](../../collector/builder-config.yaml), which list only the components the repo uses plus the local processors. The first build takes about a minute.

To write your own processor, copy the folder and change three files:

| File | What it holds |
| --- | --- |
| `config.go` | The settings users put in `config.yaml`, with validation |
| `factory.go` | The name used in `config.yaml` (`component.MustNewType("elevenlabs")`), default settings, and which signals it handles |
| `processor.go` | `processTraces`: receives each batch as `ptrace.Traces`, changes it, and returns it |

Then add the module to `builder-config.yaml` with a `path:`, add the processor to `config.yaml` and the pipeline, and rebuild with `docker compose up -d --build` from the repo root. Run the processor's unit tests with `cd collector/processors/elevenlabs && go test ./...` (Go 1.26+).

To use the stock image instead, follow the comment in the root `docker-compose.yml` and remove `elevenlabs` from the pipeline. Everything else in the config works on `otel/opentelemetry-collector-contrib`.

## Why the mapping is a custom processor

The collector's transform processor works one span at a time. Giving each agent reply its conversation history as input means reading every transcript span in the call. A custom processor sees the whole batch, and ElevenLabs sends a whole call per request, so it can. Keep the `elevenlabs` processor ahead of any `batch` processor, which could split a call across batches. If a sender splits traces, put the contrib `groupbytrace` processor in front of it.

[`mapping.py`](mapping.py) stays as the readable reference for what LangSmith needs. The harness and `TRACE_VIA=direct` use it.

## Project layout

```
mapping.py          reference mapping, elevenlabs.* → LangSmith fields; the collector processor is its Go port
expected.json       what LangSmith should show for the fixture, raw and mapped (used by the harness)
fixtures/           synthetic ElevenLabs OTLP export, its generator, and the mapped result both mappings must produce
demo/
  bridge/
    sync.py         pull mode: poll the ElevenLabs API, export
    webhook.py      example receiver that verifies the post-call webhook signature, then exports
    otlp.py         post the export to the collector unchanged, or map it and post to LangSmith with TRACE_VIA=direct
  deep_agent/
    agent.py        care navigator deep agent; LangSmith SDK in OTel mode → collector (normal tracing when direct)
    clinic_data.py  synthetic policies, coverage, and slots
  voice/
    setup_agent.py  create/update the ElevenLabs agent + client tool via the API
    chat.py         text or mic session; runs the client tool locally
tests/              unit tests, offline smoke test, mocks
```

The collector and its custom processor live at the repo root in [`collector/`](../../collector/).

## Tests

```bash
uv run pytest                                              # mapping + webhook signature
bash tests/smoke_offline.sh                                # mock ElevenLabs + LangSmith, real collector and deep agent
bash tests/smoke_offline.sh direct                         # same, without the collector
(cd ../../collector/processors/elevenlabs && go test ./...) # custom processor, including the mapping
(cd ../../collector/receivers/elevenlabs && go test ./...)  # webhook receiver: signature, formats
(cd ../.. && uv run python -m harness.check elevenlabs)    # fixture vs expected.json
```

## Limits to know

- ElevenLabs truncates tool parameters, tool results, and reasoning at 4 KB per attribute, so long values may not parse as JSON.
- File URLs in exported spans are signed and expire after about 15 minutes.
- `demo/bridge/sync.py` records sent conversation IDs in `.bridge_state.json`. Use a database or the webhook in production.
- `transform/redact` only deletes known keys (telephony, caller ID). Anything said on the call, and tool parameters and results, still reach LangSmith as text. Redacting those needs pattern replacement (OTTL `replace_pattern`) or a PII detector in a custom processor, placed after the `elevenlabs` processor. Decide this before sending real patient calls.
- The receiver accepts any correctly signed request up to 30 minutes old, so a captured request can be replayed in that window. The body can't change, and LangSmith updates the same runs, but other exporters get duplicates. To block replays, remember seen signatures for 30 minutes and reject repeats (shared storage such as Redis if you run several collectors).
