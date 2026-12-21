"""A scripted chat model so the deep agent runs offline (smoke test only)."""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


class ScriptedToolModel(GenericFakeChatModel):
    """Replays fixed AIMessages and accepts bind_tools like a real model."""

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self


def care_navigator_script() -> ScriptedToolModel:
    return ScriptedToolModel(
        messages=iter(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "check_coverage",
                            "args": {"plan": "Gold PPO", "service": "physical therapy"},
                            "id": "call_1",
                        },
                        {"name": "find_slots", "args": {"specialty": "physical therapy"}, "id": "call_2"},
                    ],
                    usage_metadata={"input_tokens": 1200, "output_tokens": 40, "total_tokens": 1240},
                ),
                AIMessage(
                    content="Gold PPO covers physical therapy with a $20 copay and no referral. "
                    "The next opening is Tuesday at 11 AM.",
                    usage_metadata={"input_tokens": 1400, "output_tokens": 30, "total_tokens": 1430},
                ),
            ]
        )
    )
