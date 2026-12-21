"""Minimal Strands agent with traces in LangSmith.

  uv run python example_agent.py

Uses Strands' default model, Claude on Amazon Bedrock, so it needs AWS credentials with
Bedrock model access and AWS_REGION, plus the TRACE_VIA settings in .env.example.
"""

from __future__ import annotations

import uuid

from dotenv import load_dotenv

from langsmith_tracing import setup_langsmith_tracing, thread_attributes

load_dotenv()
provider = setup_langsmith_tracing(service_name="strands-support-agent")

from strands import Agent, tool  # noqa: E402  (import after tracing is set up)

ORDERS = {"1042": "shipped Tuesday, arriving Friday"}


@tool
def lookup_order(order_id: str) -> str:
    """Look up the shipping status of an order."""
    return ORDERS.get(order_id, "not found")


def main() -> None:
    agent = Agent(
        name="support_agent",
        system_prompt="You are a support agent for an online store. Keep replies short.",
        tools=[lookup_order],
        trace_attributes=thread_attributes(f"chat-{uuid.uuid4().hex[:8]}"),
    )
    agent("Hi, where is my order 1042?")
    print()
    agent("Great, thanks.")
    print()
    provider.force_flush()


if __name__ == "__main__":
    main()
