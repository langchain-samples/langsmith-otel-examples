# LangSmith OpenTelemetry examples

Tested examples of third-party vendors sending OpenTelemetry traces into [LangSmith](https://docs.langchain.com/langsmith/trace-with-opentelemetry). Each vendor gets a recorded trace, the fix-ups it needs (if any), and a statement of what LangSmith shows before and after. A shared test harness checks every vendor.

![How vendor traces reach LangSmith](docs/diagrams/architecture.svg)

## Vendors

| Vendor | How traces leave it | Raw result in LangSmith | Fix-ups needed, and where they run | Thread key | Tested live |
| --- | --- | --- | --- | --- | --- |
| [ElevenLabs Agents](vendors/elevenlabs/) | Post-call OTLP JSON, pulled from the API or pushed by webhook | 12 chain runs, no inputs or outputs; everything lands in metadata | Yes: `elevenlabs.*` → `gen_ai.*` / `langsmith.*`. In a custom collector processor, because each reply needs the whole conversation | Conversation ID | Yes, December 2026 (self-hosted 0.18) |
| [LiveKit Agents](vendors/livekit/) | OTel SDK tracer provider in the agent process, OTLP/HTTP | Usable: LLM runs with messages and usage, tool runs, threads. But 10 LLM runs for 3 model calls | Small: mark non-inference model spans as chains, copy turn text. In the collector (OTTL), or an exporter wrapper when sending direct | Room name, via `set_tracer_provider` metadata | No; fixture recorded from `livekit-agents` 1.9.4 |
| [Strands Agents](vendors/strands/) | OTel SDK tracer provider in the agent process, OTLP/HTTP | Usable: messages (read from span events), tool runs, threads. But 8 LLM runs for 3 model calls, and agent runs repeat the model calls' token usage | Mark non-model operations as chains; Strands' semconv opt-in keeps usage on model runs only. In the collector (OTTL), or LangSmith's own Strands exporter in the app when sending direct (comparison only) | Conversation ID, via `Agent(trace_attributes=...)` | Yes, December 2026 (self-hosted 0.18, `openai/gpt-5.4-mini` through the LangSmith LLM Gateway); fixture from `strands-agents` 1.70.0 |

"Raw" means sent straight to LangSmith with no changes. Each vendor's `expected.json` states the raw and fixed-up results exactly, and the harness checks them.

## Layout

```
vendors/<name>/      one folder per vendor
  README.md          how to export, what you get, fix-ups, limits
  fixtures/          recorded or synthetic OTLP JSON from the vendor
  mapping.py         fix-ups as stdlib Python, map_otlp(payload) -> payload (if needed)
  expected.json      what LangSmith should show, raw and fixed up
  ...                runnable demo or integration code, with its own pyproject.toml
collector/           shared OTel Collector: config, custom build, custom processors, deployment guide
harness/             checks every vendor offline, through the collector, or against real LangSmith
tests/               pytest over every vendor folder, plus repo-wide limits
docs/diagrams/       Excalidraw sources and SVG exports
docker-compose.yml   runs the shared collector on :4317 (gRPC), :4318 (HTTP) and :4319 (ElevenLabs webhooks)
CONTRIBUTING.md      the checks CI runs, to run before you push
```

## Test a vendor

![Testing a vendor with the harness](docs/diagrams/harness.svg)

From the repo root, with [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv run python -m harness.check        # predict LangSmith runs for every fixture, raw and fixed up
uv run pytest                         # the same, plus harness and consistency tests
uv run ruff check . && uv run ruff format --check .   # lint and format, as CI does
bash harness/collector_check.sh       # through the real collector to a mock LangSmith (Docker, no accounts)
```

The first two need no network. To check against a real LangSmith project:

```bash
cp .env.example .env                  # LANGSMITH_API_KEY, LANGSMITH_PROJECT
uv run python -m harness.verify --project otel-verify-$(date +%Y%m%d)
```

`verify` sends each fixture straight to LangSmith with fresh IDs, reads the runs back with the SDK's `client.runs.query()`, and compares them with `expected.json`. Use a dedicated project; every run adds traces.

To send fixtures somewhere without checking, use `harness.send`:

```bash
docker compose up -d --build                            # the shared collector, using .env
uv run python -m harness.send livekit                   # through the collector (it applies LiveKit's fix-ups)
uv run python -m harness.send --via direct elevenlabs   # straight to LangSmith, fix-ups applied here
uv run python -m harness.send --via direct --raw        # straight to LangSmith, unchanged
```

## The shared collector

[`collector/config.yaml`](collector/config.yaml) is one OTLP entry point for every vendor:

1. `transform/tag_source` adds `langsmith.metadata.source=<vendor>`, so you can filter by vendor in LangSmith.
2. Per-vendor fix-ups that work one span at a time, as `transform` processors such as `transform/livekit` and `transform/strands`. ElevenLabs does not need one.
3. Custom processors, such as [`processors/elevenlabs`](collector/processors/elevenlabs) (Go), which maps ElevenLabs conversations to LangSmith fields and tags slow agent turns.
4. `transform/redact` removes the phone-number and caller-identity keys these samples know about, from resource, span and span event attributes, before anything leaves. It is an example policy that removes only those keys: transcripts and tool payloads still go through.

To run it as a shared service (image, config, ports, Kubernetes, scaling and monitoring), see [collector/README.md](collector/README.md).

It exports to LangSmith, a file (object-storage stand-in) and `debug`. Add other OTLP backends as more exporters. The collector holds the LangSmith key, so apps sending through it do not need one. For the same reason, `docker-compose.yml` publishes its ports on localhost only: the receiver has no auth.

Fix-ups that need more than one span, like ElevenLabs' conversation history, cannot use the transform processor. Write a custom processor for them, as `processors/elevenlabs` does. Keep translation code out of the app: each vendor sends either straight to LangSmith or through a collector and its processors.

Each vendor can also send straight to LangSmith (`TRACE_VIA=direct`), but that drops everything above: source tags, per-vendor fix-ups done in the collector, redaction, other backends, and keeping the LangSmith key in one place. Use the collector, and treat direct as a comparison or a fallback where you cannot run one.

**Self-hosted LangSmith:** set `LANGSMITH_OTLP_TRACES_ENDPOINT=https://<your-host>/api/v1/otel/v1/traces`. With an org-scoped key, also set `LANGSMITH_WORKSPACE_ID`; the collector sends it as `X-Tenant-Id`. To send to a LangSmith Agent rather than a project, use the `Langsmith-Agent-Id` and `Langsmith-Agent-Environment` headers instead of `Langsmith-Project`, never both.

### Write a custom processor or receiver

The collector is built with the [OpenTelemetry Collector Builder](https://opentelemetry.io/docs/collector/extend/ocb/) (ocb) from [`collector/Dockerfile`](collector/Dockerfile) and [`collector/builder-config.yaml`](collector/builder-config.yaml), which list only the components the repo uses plus the local ones. Copy [`processors/elevenlabs`](collector/processors/elevenlabs) (or [`receivers/elevenlabs`](collector/receivers/elevenlabs)) and change:

| File | What it holds |
| --- | --- |
| `config.go` | The settings users put in `config.yaml`, with validation |
| `factory.go` | The name used in `config.yaml` (`component.MustNewType(...)`), default settings, and which signals it handles |
| `processor.go` | `processTraces`: receives each batch as `ptrace.Traces`, changes it, and returns it |

Then add the module to `builder-config.yaml` with a `path:`, add it to `config.yaml` and the pipeline, add its gofmt, vet and test steps to CI, and rebuild with `docker compose up -d --build`. To use the stock `otel/opentelemetry-collector-contrib` image instead, follow the comment in `docker-compose.yml` and remove the local components from the pipeline.

## Add a vendor

1. Create `vendors/<name>/` and start its README from [VENDOR_TEMPLATE.md](VENDOR_TEMPLATE.md).
2. Record a real trace into `fixtures/` (preferred), or write a synthetic one from the vendor's docs. Synthetic data only: no customer names, real transcripts or credentials.
3. Write `expected.json` for the raw result: `uv run python -m harness.check <name>` prints what LangSmith would show.
4. If the raw result needs work, write `mapping.py` as the reference and the `mapped` section of `expected.json`. Do the same fix-ups in the collector (transform rules, or a custom processor if they need more than one span), and set `mapping.runs_in` to `collector`.
5. Add a `transform/tag_source` line for the vendor in `collector/config.yaml`, and add any vendor keys that carry phone numbers or identity to `transform/redact`.
6. Draw `docs/diagrams/<name>-dataflow` (see [docs/diagrams](docs/diagrams/README.md)) and embed it in the vendor README.
7. Add a `<Name> vendor` job to [`.github/workflows/ci.yml`](.github/workflows/ci.yml) if the vendor has its own tests, and a `/vendors/<name>/` line to [`.github/CODEOWNERS`](.github/CODEOWNERS).
8. Run the checks in [CONTRIBUTING.md](CONTRIBUTING.md), then add a row to the table above.

## Related samples in other repos

- [langsmith-otel-redact](https://github.com/langchain-samples/langsmith-otel-redact): redact sensitive trace data with OTel
- [distributed-otel](https://github.com/langchain-samples/distributed-otel): distributed tracing with OTel
- [otel-multiagents](https://github.com/langchain-samples/otel-multiagents): multi-agent tracing with OTel
- [bedrock-otel-tracing-guide](https://github.com/langchain-samples/bedrock-otel-tracing-guide): AWS Bedrock models and agents
- [strands-otel-tracing-example](https://github.com/langchain-samples/strands-otel-tracing-example): Strands agents
- [voice-agent-tracing](https://github.com/langchain-samples/voice-agent-tracing): Pipecat voice agent

## License

[MIT](LICENSE)
