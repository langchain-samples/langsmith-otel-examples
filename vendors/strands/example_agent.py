"""Minimal Strands agent with traces in LangSmith.

  uv run python example_agent.py [thread-id]

MODEL_PROVIDER picks the model:
  bedrock (default)  Strands' default model, Claude on Amazon Bedrock. Needs AWS credentials
                     with Bedrock model access and AWS_REGION.
  openai             Any OpenAI-compatible endpoint: OPENAI_BASE_URL, OPENAI_API_KEY and
                     OPENAI_MODEL (for example the LangSmith LLM Gateway, see .env.example).
Where traces go is set by TRACE_VIA, see .env.example. The thread ID defaults to a new
chat-<hex> and is printed, so harness/verify.py-style checks can find its runs.
"""

from __future__ import annotations

import os
import sys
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


def build_model():
    """The Agent's model: None for Strands' default (Bedrock), or an OpenAI-compatible model."""
    name = os.environ.get("MODEL_PROVIDER", "bedrock").lower()
    if name == "bedrock":
        return None
    if name == "openai":
        from strands.models.openai import OpenAIModel

        client_args = {"api_key": os.environ["OPENAI_API_KEY"]}
        if os.environ.get("OPENAI_BASE_URL"):
            client_args["base_url"] = os.environ["OPENAI_BASE_URL"]
        return OpenAIModel(client_args=client_args, model_id=os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"))
    raise ValueError(f"MODEL_PROVIDER must be 'bedrock' or 'openai', not {name!r}")


def main(thread_id: str) -> None:
    print(f"thread: {thread_id}", flush=True)
    agent = Agent(
        name="support_agent",
        model=build_model(),
        system_prompt="You are a support agent for an online store. Keep replies short.",
        tools=[lookup_order],
        trace_attributes=thread_attributes(thread_id),
    )
    agent("Hi, where is my order 1042?")
    print()
    agent("Great, thanks.")
    print()
    provider.force_flush()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else f"chat-{uuid.uuid4().hex[:8]}")
