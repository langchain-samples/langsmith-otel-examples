# syntax=docker/dockerfile:1
# Builds the shared custom collector, including the local receivers and processors.
FROM golang:1.26 AS build
ARG OCB_VERSION=0.167.0
ARG TARGETARCH
WORKDIR /build
# The prebuilt collector builder (ocb), rather than compiling it with go install.
ADD --chmod=755 https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/cmd%2Fbuilder%2Fv${OCB_VERSION}/ocb_${OCB_VERSION}_linux_${TARGETARCH} /usr/local/bin/builder
COPY builder-config.yaml .
COPY receivers ./receivers
COPY processors ./processors
# Cache mounts keep Go modules and compiled packages between builds on the same
# machine, so a processor change only recompiles what changed.
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 builder --config=builder-config.yaml

FROM gcr.io/distroless/static-debian12
COPY --from=build /build/_build/otelcol-langsmith-examples /otelcol-langsmith-examples
ENTRYPOINT ["/otelcol-langsmith-examples"]
CMD ["--config=/etc/otelcol/config.yaml"]
