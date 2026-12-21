"""Offline check: what each vendor's fixture becomes in LangSmith, raw and mapped.

  python -m harness.check                       # every vendor, both stages
  python -m harness.check livekit               # one vendor
  python -m harness.check --archive collector/data/traces.jsonl
      # check what the shared collector actually exported (after harness/collector_check.sh)

Run types, inputs, outputs, and threads are predicted from span attributes (see
harness/core.py), then compared with the vendor's expected.json. No network needed.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from harness.core import compare, predict_runs, read_archive, summarize, vendors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("vendor", nargs="*", help="vendor folder names (default: all)")
    parser.add_argument("--archive", type=Path, help="collector file exporter output to check instead of fixtures")
    args = parser.parse_args()

    failed = False
    archive = read_archive(args.archive) if args.archive else None
    for vendor in vendors(args.vendor or None):
        stages = (
            {"collector": vendor.spans_from(archive)}
            if archive
            else {"raw": vendor.payload("raw"), "mapped": vendor.payload("mapped")}
        )
        for stage, payload in stages.items():
            runs = predict_runs(payload)
            expected = vendor.spec["mapped" if stage == "collector" else stage]
            errors = compare(expected, runs) if runs else ["no spans found"]
            failed |= bool(errors)
            status = "FAIL" if errors else "ok"
            print(f"{status:4}  {vendor.name:12} {stage:9} {json.dumps(summarize(runs))}")
            for e in errors:
                print(f"        - {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
