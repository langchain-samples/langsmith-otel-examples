# <Vendor> → LangSmith

<One or two sentences: how this vendor's traces get out, and what it takes to make them read well in LangSmith.>

Part of [langsmith-otel-examples](../../README.md).

<Delete this line: the repo-level steps (tag_source, redaction, diagram, CI job, CODEOWNERS) are under "Add a vendor" in the root README.>

> **Status:** prototype | maintained. <Say what the fixture is (recorded from version X, or synthetic) and what hasn't been tested live.>

<Embed a data-flow diagram: ![<Vendor> to LangSmith data flow](../../docs/diagrams/<vendor>-dataflow.svg). See docs/diagrams/README.md.>

## What you get in LangSmith

| | Raw (no fix-ups) | With fix-ups |
| --- | --- | --- |
| Run types | | |
| Inputs and outputs | | |
| Token usage and cost | | |
| Thread | | |

<Copy the numbers from expected.json. If raw is good enough, say so and skip the second column.>

## How it works

<How traces leave the vendor (SDK exporter, webhook, API pull, live stream), the format and auth, and where the fix-ups run: in the collector, in your code before export, or both. Say why.>

## Prerequisites

<Accounts, API keys and scopes, tools. Link to where each key is created.>

## Run it

```bash
cd vendors/<vendor>
cp .env.example .env   # fill in keys
# ...
```

## Personal data

<Which attributes carry transcripts, phone numbers or user identity, and how to drop them: vendor settings, the collector's transform/redact, or both.>

## Re-record the fixture

<How fixtures/ was made and how to regenerate it after a vendor upgrade.>

## Project layout

<Folder tree with a one-line description per file.>

## Limits to know

<Truncation, latency, missing fields, anything not tested live.>
