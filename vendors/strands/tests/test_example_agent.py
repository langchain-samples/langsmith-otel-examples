"""Offline checks for example_agent.py's model choice and live_check.py's read-back logic."""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE / "fixtures"), str(HERE), str(HERE.parent.parent)]

import live_check  # noqa: E402
import record  # noqa: E402
from harness.core import predict_runs, vendors  # noqa: E402
from langsmith_tracing import SEMCONV_OPT_IN  # noqa: E402


def test_openai_compatible_model_uses_base_url_and_key():
    """MODEL_PROVIDER=openai builds Strands' OpenAI model without calling it (needs the openai extra)."""
    env = {
        **os.environ,
        "TRACE_VIA": "collector",
        "MODEL_PROVIDER": "openai",
        "OPENAI_BASE_URL": "https://gateway.example.test/v1",
        "OPENAI_API_KEY": "test-key",
        "OPENAI_MODEL": "openai/gpt-4.1-mini",
    }
    code = (
        "import example_agent; m = example_agent.build_model(); "
        "print(type(m).__name__, m.client_args['base_url'], m.get_config()['model_id'])"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["OpenAIModel", "https://gateway.example.test/v1", "openai/gpt-4.1-mini"]


def _as_langsmith_runs(otlp: dict, thread: str) -> list[dict]:
    """Fake client.runs.query() results with the run types and fields LangSmith would give."""
    return [
        {
            "id": f"run-{i}",
            "trace_id": "run-0",
            "name": r["name"],
            "run_type": r["run_type"],
            "inputs": {"messages": []} if r["inputs"] else {},
            "outputs": {"messages": []} if r["outputs"] else {},
            "total_tokens": 10 if r["usage"] else 0,
            "thread_id": thread,
            "metadata": {},
        }
        for i, r in enumerate(predict_runs(otlp))
    ]


def test_live_check_compares_one_thread_against_expected(monkeypatch):
    monkeypatch.setenv("OTEL_SEMCONV_STABILITY_OPT_IN", SEMCONV_OPT_IN)
    payload = record.main("chat-live-0001")
    strands = next(v for v in vendors() if v.name == "strands")
    raw = _as_langsmith_runs(payload, "chat-live-0001")
    mapped = _as_langsmith_runs(strands.map(payload), "chat-live-0001")
    other = _as_langsmith_runs(payload, "chat-other")
    assert live_check.check("raw", "chat-live-0001", raw + other) == []
    assert live_check.check("mapped", "chat-live-0001", mapped + other) == []
    assert live_check.check("mapped", "chat-live-0001", raw) != []
    assert live_check.shared_root(mapped)["id"] == "run-0"
