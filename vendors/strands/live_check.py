"""Check a live example_agent.py session in LangSmith against expected.json, and share a trace.

  uv run python live_check.py --project langsmith-otel-strands-processor --stage mapped \\
    --thread chat-1a2b3c4d --share

Reads the thread's runs back with the SDK's client.runs.query() and compares run types,
counts, inputs, outputs and usage with the raw or mapped section of expected.json, using the
session's thread ID instead of the fixture's. A real model can take another path than the
scripted fixture (a second tool call, say), so read a count mismatch before calling it a bug.
`--share` makes the trace with the tool call public and prints its link.

Needs LANGSMITH_API_KEY, LANGSMITH_ENDPOINT for self-hosted (https://<host>/api/v1: with the
bare host the SDK reads projects from the wrong path and builds share links on smith.langchain.com),
and LANGSMITH_WORKSPACE_ID for org-scoped keys.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from harness.core import compare, summarize  # noqa: E402
from harness.verify import SELECTS, summarize_run  # noqa: E402

EXPECTED = json.loads((HERE / "expected.json").read_text())


def _get(run, field):
    return run.get(field) if isinstance(run, dict) else getattr(run, field, None)


def in_thread(runs: list, thread: str) -> list:
    return [r for r in runs if summarize_run(r)["thread_id"] == thread]


def check(stage: str, thread: str, runs: list) -> list[str]:
    """Differences between the thread's runs and expected.json's stage, with the session's thread ID."""
    return compare({**EXPECTED[stage], "thread_id": thread}, [summarize_run(r) for r in in_thread(runs, thread)])


def shared_root(runs: list):
    """The root run of the trace holding the tool call (OTel roots have id == trace_id)."""
    tool = next((r for r in runs if summarize_run(r)["run_type"] == "tool"), None)
    trace_id = str(_get(tool or runs[0], "trace_id"))
    return next((r for r in runs if str(_get(r, "id")) == trace_id), None)


async def read_thread(client, project_id: str, thread: str, since: dt.datetime, want: int, timeout: float) -> list:
    deadline = time.monotonic() + timeout
    mine: list = []
    while time.monotonic() < deadline:
        runs = [r async for r in client.runs.query(project_ids=[project_id], min_start_time=since, selects=SELECTS)]
        mine = in_thread(runs, thread)
        if len(mine) >= want:
            await asyncio.sleep(5)  # let any runs still in flight land, then read once more
            runs = [r async for r in client.runs.query(project_ids=[project_id], min_start_time=since, selects=SELECTS)]
            return in_thread(runs, thread)
        await asyncio.sleep(3)
    return mine


async def share(client, project_id: str, run) -> str:
    run_id, trace_id = str(_get(run, "id")), str(_get(run, "trace_id"))
    try:
        resp = await client.runs.share.create(run_id, session_id=project_id, trace_id=trace_id)
        return f"{client._host_url}/public/{resp.share_token}/r"
    except Exception as exc:  # older servers: the classic endpoint
        print(f"runs.share.create failed ({type(exc).__name__}); using client.share_run", file=sys.stderr)
        return client.share_run(run_id)


async def run(args) -> int:
    from langsmith import Client

    client = Client(
        api_url=os.environ.get("LANGSMITH_ENDPOINT") or None,
        api_key=os.environ["LANGSMITH_API_KEY"],
        workspace_id=os.environ.get("LANGSMITH_WORKSPACE_ID") or None,
    )
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=args.minutes)
    deadline = time.monotonic() + args.timeout
    project_id = None
    while project_id is None:
        try:
            project_id = str(client.read_project(project_name=args.project).id)
        except Exception:  # created on first ingest
            if time.monotonic() > deadline:
                print(f"FAIL  project {args.project!r} not found")
                return 1
            await asyncio.sleep(3)
    want = sum(EXPECTED[args.stage]["run_types"].values())
    runs = await read_thread(client, project_id, args.thread, since, want, max(deadline - time.monotonic(), 5))
    errors = check(args.stage, args.thread, runs) if runs else [f"no runs for thread {args.thread!r}"]
    summary = summarize([summarize_run(r) for r in runs]) if runs else {}
    print(f"{'FAIL' if errors else 'ok':4}  strands {args.stage:6} {args.project}: {summary}")
    for e in errors:
        print(f"        - {e}")
    if args.share and runs and (root := shared_root(runs)) is not None:
        print(f"share {args.stage}: {await share(client, project_id, root)}  (root run {_get(root, 'id')})")
    return 1 if errors else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True)
    parser.add_argument("--thread", required=True, help="thread ID printed by example_agent.py")
    parser.add_argument("--stage", choices=["raw", "mapped"], required=True)
    parser.add_argument("--share", action="store_true", help="make the tool-call trace public and print its link")
    parser.add_argument("--minutes", type=float, default=30, help="how far back to look for the thread's runs")
    parser.add_argument("--timeout", type=float, default=120, help="seconds to wait for ingestion")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
