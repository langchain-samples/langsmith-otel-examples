"""Run the deep agent offline with a scripted model, tagged with a conversation ID."""

import os
import sys

from tests.fake_model import care_navigator_script

from demo.deep_agent.agent import ask, build_agent, flush_traces

conversation_id = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MOCK_CONVERSATION_ID", "conv_mock_0001")
print(
    ask(
        "Does Gold PPO cover physical therapy and when is the next slot?",
        conversation_id=conversation_id,
        agent=build_agent(model=care_navigator_script()),
    )
)
flush_traces()
