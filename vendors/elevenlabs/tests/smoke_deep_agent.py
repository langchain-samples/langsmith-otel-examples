"""Run the deep agent offline with a scripted model, nested under an ElevenLabs tool span."""

import os
import sys

from tests.fake_model import care_navigator_script

from demo.deep_agent.agent import ask, build_agent, flush_traces

conversation_id = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MOCK_CONVERSATION_ID", "conv_mock_0001")
# Match the first tool span in fixtures/conversation_otlp.json after mapping.
parent_tool = sys.argv[2] if len(sys.argv) > 2 else "lookup_appointments"
print(
    ask(
        "Does Gold PPO cover physical therapy and when is the next slot?",
        conversation_id=conversation_id,
        agent=build_agent(model=care_navigator_script()),
        parent_tool=parent_tool,
        tool_call_index=0,
    )
)
flush_traces()
