"""Send a vendor fixture to LangSmith, directly or through the shared collector.

  python -m harness.send livekit                    # through the collector at localhost:4318
  python -m harness.send livekit --via direct       # straight to LangSmith (needs LANGSMITH_API_KEY)
  python -m harness.send livekit --raw              # skip the vendor mapping, to see the raw result

By default the vendor's mapping is applied where it would run in production: in your
code ('bridge') before sending, or in the collector ('collector'). Sending direct applies
any mapping here, since there's no collector to do it. Each send gets fresh trace and span
IDs, so repeated sends show up as separate traces.

Reads LANGSMITH_* settings from the environment or the repo's .env (see .env.example).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

from harness.core import REPO_ROOT, Vendor, env, langsmith_otlp_endpoint, refresh_ids, trace_ids, vendors


def load_dotenv() -> None:
    """Minimal .env loader (KEY=value lines, optional quotes); real environment variables win."""
    import os

    path = REPO_ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            os.environ.setdefault(key.strip(), value)


def destination(via: str, project: str | None = None) -> tuple[str, dict[str, str]]:
    """URL and headers. LangSmith needs Content-Type exactly application/json."""
    headers = {"Content-Type": "application/json"}
    if via == "collector":
        return env("OTEL_COLLECTOR_URL", "http://localhost:4318").rstrip("/") + "/v1/traces", headers
    key = env("LANGSMITH_API_KEY")
    if not key:
        raise SystemExit("LANGSMITH_API_KEY is not set (needed for --via direct)")
    headers["x-api-key"] = key
    headers["Langsmith-Project"] = project or env("LANGSMITH_PROJECT", "langsmith-otel-examples")
    if env("LANGSMITH_WORKSPACE_ID"):
        headers["X-Tenant-Id"] = env("LANGSMITH_WORKSPACE_ID")
    return langsmith_otlp_endpoint(), headers


def prepare(vendor: Vendor, via: str, raw: bool = False) -> tuple[dict, str]:
    """The payload to send, with fresh IDs, and a label for where mapping happens."""
    payload, label = vendor.fixture, "raw"
    if not vendor.mapping_runs_in:
        label = "no mapping needed"
    elif not raw and (via == "direct" or vendor.mapping_runs_in == "bridge"):
        payload, label = vendor.map(payload), "mapped here"
    elif not raw:
        label = "raw, the collector maps it"
    return refresh_ids(payload), label


def post(url: str, headers: dict[str, str], payload: dict) -> int:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status


def send(vendor: Vendor, via: str, raw: bool = False, project: str | None = None) -> dict:
    """Send one vendor's fixture; return the payload sent (with its new IDs)."""
    payload, label = prepare(vendor, via, raw)
    url, headers = destination(via, project)
    status = post(url, headers, payload)
    ids = trace_ids(payload)
    print(f"{vendor.name}: HTTP {status} -> {url} ({label}), trace {', '.join(ids)}")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vendor", nargs="*", help="vendor folder names (default: all)")
    parser.add_argument("--via", choices=["collector", "direct"], default="collector")
    parser.add_argument("--raw", action="store_true", help="don't apply the vendor mapping")
    parser.add_argument("--project", help="LangSmith project (direct only; default LANGSMITH_PROJECT)")
    args = parser.parse_args()
    load_dotenv()
    for vendor in vendors(args.vendor or None):
        send(vendor, args.via, args.raw, args.project)
    return 0


if __name__ == "__main__":
    sys.exit(main())
