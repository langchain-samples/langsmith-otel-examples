# Deploy the collector

`docker compose up` runs the collector on your machine, with its ports on localhost only. This page covers running it as a shared service: what to build, what to configure, what to expose, and how to run and watch it.

You deploy one container image, built from this folder, plus [`config.yaml`](config.yaml) and five environment variables. The image is a small custom build (see [`builder-config.yaml`](builder-config.yaml)), because the ElevenLabs receiver and processor are custom code in this repo. Everything else is standard [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/) configuration.

## Ports

| Port | What | Who reaches it |
| --- | --- | --- |
| 4317 | OTLP gRPC receiver | Your agents and apps, on a private network only. It has no auth |
| 4318 | OTLP HTTP receiver | Same as 4317 |
| 4319 | ElevenLabs post-call webhook, at `/elevenlabs/webhook` | ElevenLabs, from the internet, over HTTPS. Requests must carry a valid `ElevenLabs-Signature` |
| 13133 | Health check: `GET /` returns 200 once the pipeline is running | Your orchestrator's probes |

Outbound, the collector needs HTTPS to your LangSmith endpoint and to any other exporter you add.

## Build and publish the image

Build from this folder for the platform you deploy to, and push to your registry. Pin a version tag rather than `latest`:

```bash
docker buildx build --platform linux/amd64 \
  -t <registry>/otelcol-langsmith-examples:<version> --push collector/
```

`--platform linux/amd64,linux/arm64` builds both, but compiles the other architecture under emulation, which is several times slower.

Rebuild when `builder-config.yaml`, a receiver or a processor changes. A `config.yaml` change needs no rebuild: mount the file and restart the collector, which does not reload config on its own.

To upgrade the collector, move `OCB_VERSION` in the [`Dockerfile`](Dockerfile) and every `gomod` version in `builder-config.yaml` to one release together, and bump `go.opentelemetry.io/collector/*` in the custom components' `go.mod` files to match.

## Configure

The image ships no config: mount [`config.yaml`](config.yaml) at `/etc/otelcol/config.yaml`, or the collector will not start. These variables fill it in:

| Variable | Required | Notes |
| --- | --- | --- |
| `LANGSMITH_API_KEY` | Yes | Secret. Only the collector holds it; apps sending through it do not need one |
| `LANGSMITH_OTLP_TRACES_ENDPOINT` | Yes | `https://api.smith.langchain.com/otel/v1/traces` (US), `https://eu.api.smith.langchain.com/otel/v1/traces` (EU), or `https://<your-host>/api/v1/otel/v1/traces` (self-hosted). `config.yaml` has no default |
| `LANGSMITH_PROJECT` | Yes | Project the traces land in |
| `LANGSMITH_WORKSPACE_ID` | Org-scoped keys only | Sent as `X-Tenant-Id`. Leave empty otherwise |
| `ELEVENLABS_WEBHOOK_SECRET` | If you use ElevenLabs push | Secret. The webhook's HMAC secret. Without it the receiver rejects every request |

Keep the two secrets in your platform's secret store (a Kubernetes Secret, Azure Key Vault, AWS Secrets Manager and so on), not in the image or the config file.

## Change before production

`config.yaml` is written for the examples. Before you send real traffic through it:

- **Replace `file/archive`.** It writes to `/data/traces.jsonl` as a stand-in for object storage. Swap it for an object-storage exporter, or remove it from the pipeline. The contrib options are [`azureblob`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/azureblobexporter), [`awss3`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/awss3exporter) and [`googlecloudstorage`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/googlecloudstorageexporter). Add the one you choose to `builder-config.yaml` and rebuild.
- **Remove `debug`, or keep it at `verbosity: basic`.** At `basic` it logs one line per batch. `detailed` logs every attribute, including anything sensitive.
- **Extend `transform/redact`.** It removes only the phone-number and caller-identity keys these samples know about. Transcripts and tool payloads still go through. Add your own PII and PHI rules before data leaves your network.
- **Add auth to the OTLP receiver** if anything outside a trusted network can reach 4317 or 4318. The collector sends whatever it receives to LangSmith with your key. Add the [`bearertokenauth`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/bearertokenauthextension) extension to `builder-config.yaml`, then:

  ```yaml
  extensions:
    bearertokenauth:
      token: ${env:OTLP_INGEST_TOKEN}

  receivers:
    otlp:
      protocols:
        http:
          endpoint: 0.0.0.0:4318
          auth:
            authenticator: bearertokenauth

  service:
    extensions: [health_check, bearertokenauth]
  ```

  Senders using the OTel SDK set `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer%20<token>"` (the space is percent-encoded).
- **Decide whether queued spans must survive a restart.** The LangSmith exporter retries and queues in memory, so spans queued during a LangSmith outage are lost if the collector restarts. To keep them, add the [`file_storage`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/extension/storage/filestorage) extension on a persistent volume and set `sending_queue.storage: file_storage`.
- **Set `slow_turn_threshold_ms`** on the `elevenlabs` processor to what counts as slow for your agents.

## Expose it

- **4317 and 4318:** private only. In Kubernetes, a `ClusterIP` Service; agents in the cluster send to `http://otel-collector:4318`. Elsewhere, a private load balancer or VNet/VPC address.
- **4319:** behind an HTTPS ingress or load balancer that terminates TLS and forwards only `/elevenlabs/webhook`. The receiver can also terminate TLS itself with a `tls:` block; it takes the standard collector HTTP server settings. Point the ElevenLabs workspace webhook at `https://<your-host>/elevenlabs/webhook` and choose **Send directly to an OpenTelemetry collector**.
- **13133:** do not expose it outside the cluster or host.

## Run it

### One host

```bash
docker run -d --name otel-collector --restart unless-stopped \
  --env-file collector.env \
  -v "$PWD/collector/config.yaml:/etc/otelcol/config.yaml:ro" \
  -v otelcol-data:/data \
  -p 127.0.0.1:4318:4318 -p 127.0.0.1:4319:4319 \
  <registry>/otelcol-langsmith-examples:<version>
```

Ports are published on localhost only. Put a TLS-terminating reverse proxy on the host in front of 4319, and publish 4318 on an interface your agents use if they run on other hosts.

### Kubernetes

A starting point: two replicas, the config from a ConfigMap, secrets from a Secret, and health-check probes. Create the ConfigMap with `kubectl create configmap otel-collector-config --from-file=config.yaml=collector/config.yaml`, and the Secret `otel-collector-secrets` with the `LANGSMITH_API_KEY` and `ELEVENLABS_WEBHOOK_SECRET` keys.

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: otel-collector
spec:
  replicas: 2
  selector:
    matchLabels: {app: otel-collector}
  template:
    metadata:
      labels: {app: otel-collector}
    spec:
      containers:
        - name: otel-collector
          image: <registry>/otelcol-langsmith-examples:<version>
          ports:
            - {name: otlp-grpc, containerPort: 4317}
            - {name: otlp-http, containerPort: 4318}
            - {name: webhook, containerPort: 4319}
            - {name: health, containerPort: 13133}
          env:
            - {name: LANGSMITH_OTLP_TRACES_ENDPOINT, value: "https://api.smith.langchain.com/otel/v1/traces"}
            - {name: LANGSMITH_PROJECT, value: "<project>"}
            - {name: LANGSMITH_WORKSPACE_ID, value: ""}
            - {name: GOMEMLIMIT, value: "400MiB"} # about 80% of the memory limit
          envFrom:
            - secretRef: {name: otel-collector-secrets}
          resources:
            requests: {cpu: 250m, memory: 512Mi}
            limits: {memory: 512Mi}
          livenessProbe:
            httpGet: {path: /, port: health}
          readinessProbe:
            httpGet: {path: /, port: health}
          volumeMounts:
            - {name: config, mountPath: /etc/otelcol, readOnly: true}
            - {name: data, mountPath: /data} # for file/archive; drop it with that exporter
      volumes:
        - name: config
          configMap: {name: otel-collector-config}
        - name: data
          emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: otel-collector
spec:
  selector: {app: otel-collector}
  ports:
    - {name: otlp-grpc, port: 4317}
    - {name: otlp-http, port: 4318}
---
apiVersion: v1
kind: Service
metadata:
  name: otel-collector-webhook # route your HTTPS ingress here
spec:
  selector: {app: otel-collector}
  ports:
    - {name: webhook, port: 4319}
```

The image is distroless and runs as root by default so the file exporter can write to `/data`. Once you have replaced that exporter, add `securityContext: {runAsNonRoot: true, runAsUser: 65532}`. Restart the Deployment after you change the ConfigMap.

## Scale

- **Replicas need no trace-aware routing.** Every processor here works on one request at a time: an ElevenLabs webhook carries a whole conversation in one request, and the `transform` rules work one span at a time. Any load balancer works. If you later add tail sampling, or a processor that needs spans from more than one request, route by trace ID with the [`loadbalancing`](https://github.com/open-telemetry/opentelemetry-collector-contrib/tree/main/exporter/loadbalancingexporter) exporter.
- **gRPC connections are long-lived**, so a plain Kubernetes Service sends each client to one replica. Prefer OTLP HTTP (4318), or use a gRPC-aware load balancer.
- **Set a memory limit.** `memory_limiter` works from a percentage of the container's memory limit, and refuses data instead of crashing when it is reached. Set `GOMEMLIMIT` to about 80% of the limit.
- Tune the Deployment's CPU and memory requests under real traffic, using memory use and the queue metrics in [Watch it](#watch-it).

## Watch it

- **Health:** `GET :13133/` for probes.
- **Collector metrics:** the collector reports its own metrics, configured under `service::telemetry` (see [internal telemetry](https://opentelemetry.io/docs/collector/internal-telemetry/)). The ones that matter here:
  - `otelcol_exporter_send_failed_spans`: spans LangSmith or another backend did not accept after retries.
  - `otelcol_exporter_queue_size` against `otelcol_exporter_queue_capacity`: a full queue drops spans.
  - `otelcol_receiver_refused_spans`: spans refused at the door, usually by `memory_limiter`.
- **Logs:** the collector logs to stdout. Exporter errors from LangSmith (a bad key or a wrong endpoint) show up there first.
