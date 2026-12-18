"""Minimal LiveKit voice agent with traces in LangSmith.

  uv run python example_agent.py dev        # then join the room from the LiveKit playground

Needs LIVEKIT_URL, LIVEKIT_API_KEY, and LIVEKIT_API_SECRET (a LiveKit Cloud project; the
models below run on LiveKit Inference), plus the TRACE_VIA settings in .env.example.
"""

from __future__ import annotations

from dotenv import load_dotenv

# Before importing LiveKit: it reads OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT at import.
load_dotenv()

from livekit.agents import Agent, AgentServer, AgentSession, JobContext, RunContext, cli, function_tool  # noqa: E402

from langsmith_tracing import check_config, setup_langsmith_tracing  # noqa: E402

ORDERS = {"1042": "shipped Tuesday, arriving Friday"}

server = AgentServer()


class SupportAgent(Agent):
    def __init__(self) -> None:
        super().__init__(instructions="You are a phone support agent for an online store. Keep replies short.")

    @function_tool
    async def lookup_order(self, context: RunContext, order_id: str) -> str:
        """Look up the shipping status of an order."""
        return ORDERS.get(order_id, "not found")


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    # One LangSmith thread per room. Set this up before the session starts.
    provider = setup_langsmith_tracing(thread_id=ctx.room.name, service_name="livekit-support-agent")

    async def flush_traces() -> None:
        provider.force_flush()

    ctx.add_shutdown_callback(flush_traces)

    session = AgentSession(stt="deepgram/nova-3", llm="openai/gpt-4.1-mini", tts="cartesia/sonic-3")
    await session.start(agent=SupportAgent(), room=ctx.room)
    await session.generate_reply(instructions="Greet the caller and ask how you can help.")


if __name__ == "__main__":
    check_config()
    cli.run_app(server)
