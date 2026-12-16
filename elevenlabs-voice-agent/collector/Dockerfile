# Builds a custom collector that includes ./elevenlabsprocessor.
FROM golang:1.26 AS build
WORKDIR /build
RUN go install go.opentelemetry.io/collector/cmd/builder@v0.167.0
COPY builder-config.yaml .
COPY elevenlabsprocessor ./elevenlabsprocessor
RUN CGO_ENABLED=0 builder --config=builder-config.yaml

FROM gcr.io/distroless/static-debian12
COPY --from=build /build/_build/otelcol-elevenlabs /otelcol-elevenlabs
ENTRYPOINT ["/otelcol-elevenlabs"]
CMD ["--config=/etc/otelcol/config.yaml"]
