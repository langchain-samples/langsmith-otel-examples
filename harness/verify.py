"""Live check: send each vendor fixture to a real LangSmith project, read the runs back, and
compare them with expected.json. The offline check predicts; this one asks LangSmith.

  python -m harness.verify                          # every vendor, raw and mapped
  python -m harness.verify elevenlabs --stage mapped
  python -m harness.verify --project otel-verify-$(date +%Y%m%d)

Needs LANGSMITH_API_KEY (and LANGSMITH_WORKSPACE_ID for org-scoped keys) in the environment
or the repo's .env. Use a dedicated project: every run adds traces to it. Sends straight to
LangSmith, not through the collector. Reads runs with the SDK's `client.runs.query()`.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid

from harness.core import THREAD_KEYS, compare, env, iter_spans, langsmith_otlp_endpoint, summarize, vendors
from harness.send import load_dotenv, send

SELECTS = ["ID", "NAME", "RUN_TYPE", "INPUTS", "OUTPUTS", "METADATA", "TOTAL_TOKENS", "THREAD_ID", "TRACE_ID"]


def otel_trace_to_langsmith(trace_id_hex: str) -> str:
    """The OTel trace ID as a UUID, one form LangSmith uses for a run's trace ID."""
    return str(uuid.UUID(hex=trace_id_hex))


def langsmith_trace_ids(otlp: dict) -> dict[str, list[str]]:
    """Map each OTel trace ID to the trace IDs LangSmith may have given its runs.

    Depending on the LangSmith version, runs from an OTel trace get the trace ID as a UUID,
    or the root run's ID: the root span ID, zero-padded (self-hosted 0.18 does this). Try both.
    """
    out: dict[str, list[str]] = {}
    for _, _, sp in iter_spans(otlp):
        ids = out.setdefault(sp["traceId"], [otel_trace_to_langsmith(sp["traceId"])])
        if not sp.get("parentSpanId"):
            ids.append(str(uuid.UUID(int=int(sp["spanId"], 16))))
    return out


def _get(run, field):
    return run.get(field) if isinstance(run, dict) else getattr(run, field, None)


def summarize_run(run) -> dict:
    """Turn a LangSmith run into the same summary shape harness.core.predict_runs returns."""
    metadata = _get(run, "metadata") or {}
    thread = _get(run, "thread_id") or next(
        (
            metadata.get(k.removeprefix("langsmith.metadata."))
            for k in THREAD_KEYS
            if metadata.get(k.removeprefix("langsmith.metadata."))
        ),
        None,
    )
    return {
        "name": _get(run, "name"),
        "run_type": str(_get(run, "run_type") or "").split(".")[-1].lower(),
        "inputs": bool(_get(run, "inputs")),
        "outputs": bool(_get(run, "outputs")),
        "usage": bool(_get(run, "total_tokens")),
        "thread_id": thread,
    }


async def read_runs(
    client, project: str, trace_ids: dict[str, list[str]], expected_count: int, timeout: float
) -> list[dict]:
    project_id = None
    deadline = time.monotonic() + timeout
    runs: list[dict] = []
    while time.monotonic() < deadline:
        try:
            project_id = project_id or str(client.read_project(project_name=project).id)
            runs = []
            for candidates in trace_ids.values():
                for tid in candidates:
                    found = [
                        summarize_run(run)
                        async for run in client.runs.query(project_ids=[project_id], trace_id=tid, selects=SELECTS)
                    ]
                    if found:
                        runs.extend(found)
                        break
            if len(runs) >= expected_count:
                return runs
        except Exception as exc:  # project not created yet, or ingestion still running
            if "not found" not in str(exc).lower() and "404" not in str(exc):
                raise
        await asyncio.sleep(3)
    return runs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vendor", nargs="*", help="vendor folder names (default: all)")
    parser.add_argument("--stage", choices=["raw", "mapped", "both"], default="both")
    parser.add_argument("--project", help="LangSmith project (default LANGSMITH_PROJECT)")
    parser.add_argument("--timeout", type=float, default=90, help="seconds to wait for ingestion")
    args = parser.parse_args()
    load_dotenv()

    from langsmith import Client  # only the live check needs the SDK

    project = args.project or env("LANGSMITH_PROJECT", "langsmith-otel-examples")
    endpoint = langsmith_otlp_endpoint()
    api_url = env("LANGSMITH_ENDPOINT") or endpoint.removesuffix("/otel/v1/traces")
    client = Client(api_url=api_url, api_key=env("LANGSMITH_API_KEY"), workspace_id=env("LANGSMITH_WORKSPACE_ID"))

    failed = False
    stages = ["raw", "mapped"] if args.stage == "both" else [args.stage]
    for vendor in vendors(args.vendor or None):
        for stage in stages:
            ids = langsmith_trace_ids(send(vendor, "direct", raw=(stage == "raw"), project=project))
            n_spans = sum(1 for _ in iter_spans(vendor.fixture))
            runs = asyncio.run(read_runs(client, project, ids, n_spans, args.timeout))
            errors = (
                compare(vendor.spec[stage], runs) if runs else [f"no runs found in {project!r} within {args.timeout}s"]
            )
            failed |= bool(errors)
            print(f"{'FAIL' if errors else 'ok':4}  {vendor.name:12} {stage:7} {summarize(runs) if runs else {}}")
            for e in errors:
                print(f"        - {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
