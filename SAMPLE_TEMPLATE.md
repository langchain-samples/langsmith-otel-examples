# <Sample name>

<One or two sentences: what this sample sends where, and why someone would care.>

Part of [langsmith-otel-examples](../README.md).

> **Status:** prototype | maintained. <Note any synthetic data or safety caveats.>

## What you get in LangSmith

<What appears in LangSmith: run types, inputs and outputs, threads, metadata, tags. A screenshot helps.>

## How it works

<A small diagram: sources → (collector, processors) → destinations. Say which parts are optional.>

## Prerequisites

<Accounts, API keys and scopes, tools (Docker, uv, Go). Link to where each key is created.>

## Run it offline

<The mock-based test that needs no accounts, e.g. `bash tests/smoke_offline.sh`.>

## Run it live

```bash
cd <sample-folder>
cp .env.example .env   # fill in keys
# ...
```

## Configuration

<Environment variables and collector settings worth changing. Self-hosted LangSmith: `https://<host>/api/v1/otel/v1/traces`.>

## Project layout

<Folder tree with a one-line description per file.>

## Limits to know

<Truncation, latency, missing fields, PII handling, anything not tested live.>
