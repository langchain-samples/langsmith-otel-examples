# LangSmith OpenTelemetry examples

Runnable samples for getting OpenTelemetry traces into [LangSmith](https://docs.langchain.com/langsmith/trace-with-opentelemetry) from other systems, and from LangSmith-traced apps to other backends.

Each folder is self-contained: its own dependencies, lockfile, `.env.example`, Docker Compose file and tests. Copy one folder out and it still works.

## Samples

| Sample | Shows | Sources → destinations | Needs a collector? |
| --- | --- | --- | --- |
| [elevenlabs-voice-agent](elevenlabs-voice-agent/) | ElevenLabs voice agent and a LangChain deep agent in one LangSmith thread; translating vendor OTel attributes into LangSmith runs; a custom collector processor; pull (no webhooks) or webhook export | ElevenLabs Agents, deep agent (LangSmith SDK) → LangSmith, file archive | Optional (`TRACE_VIA=collector` or `direct`) |

## Related samples in other repos

These predate this repo and live on their own:

- [langsmith-otel-redact](https://github.com/langchain-samples/langsmith-otel-redact): redact sensitive trace data with OTel
- [distributed-otel](https://github.com/langchain-samples/distributed-otel): distributed tracing with OTel
- [otel-multiagents](https://github.com/langchain-samples/otel-multiagents): multi-agent tracing with OTel
- [bedrock-otel-tracing-guide](https://github.com/langchain-samples/bedrock-otel-tracing-guide): AWS Bedrock models and agents
- [strands-otel-tracing-example](https://github.com/langchain-samples/strands-otel-tracing-example): Strands agents
- [voice-agent-tracing](https://github.com/langchain-samples/voice-agent-tracing): Pipecat voice agent

## Running samples

- **One collector sample at a time.** Collector samples bind the standard OTLP ports, `4317` (gRPC) and `4318` (HTTP). Stop one (`docker compose down`) before starting another.
- Run commands from inside the sample's folder.
- Samples include an offline test that uses mocks instead of real accounts, so you can check a sample works before adding keys.

## Adding a sample

1. Create a folder named for what it shows: a source (`elevenlabs-voice-agent`) or a pattern (`collector-fanout`).
2. Keep it self-contained. Don't import from another sample. If two or more samples need the same code, discuss moving it to `shared/`.
3. Start the README from [SAMPLE_TEMPLATE.md](SAMPLE_TEMPLATE.md).
4. Use synthetic data only. No customer names, real transcripts or credentials.
5. Add a row to the table above and an owner in [CODEOWNERS](.github/CODEOWNERS).
