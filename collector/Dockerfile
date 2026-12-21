# Builds the shared custom collector, including the local receivers and processors.
FROM golang:1.26 AS build
WORKDIR /build
RUN go install go.opentelemetry.io/collector/cmd/builder@v0.167.0
COPY builder-config.yaml .
COPY receivers ./receivers
COPY processors ./processors
RUN CGO_ENABLED=0 builder --config=builder-config.yaml

FROM gcr.io/distroless/static-debian12
COPY --from=build /build/_build/otelcol-langsmith-examples /otelcol-langsmith-examples
ENTRYPOINT ["/otelcol-langsmith-examples"]
CMD ["--config=/etc/otelcol/config.yaml"]
