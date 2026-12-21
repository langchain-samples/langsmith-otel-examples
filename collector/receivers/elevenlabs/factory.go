// Package elevenlabsreceiver receives ElevenLabs post-call webhooks in the
// collector. It checks the ElevenLabs-Signature header against the raw request
// body, accepts the OTLP export with or without ElevenLabs' webhook envelope,
// and passes the trace to the pipeline. The otlp receiver can't do this: the
// signature covers the exact bytes posted, and the envelope isn't OTLP.
package elevenlabsreceiver

import (
	"context"
	"time"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/config/confighttp"
	"go.opentelemetry.io/collector/consumer"
	"go.opentelemetry.io/collector/receiver"
)

// typeStr is the name used in collector/config.yaml.
var typeStr = component.MustNewType("elevenlabs_webhook")

// NewFactory is what the collector builder (ocb) registers; see builder-config.yaml.
func NewFactory() receiver.Factory {
	return receiver.NewFactory(
		typeStr,
		createDefaultConfig,
		receiver.WithTraces(createTracesReceiver, component.StabilityLevelDevelopment),
	)
}

func createDefaultConfig() component.Config {
	server := confighttp.NewDefaultServerConfig()
	server.NetAddr.Endpoint = "0.0.0.0:4319"
	server.MaxRequestBodySize = 32 << 20 // a long call with tool payloads is well under this
	// The signature covers the bytes as posted, so don't decompress them first.
	server.CompressionAlgorithms = []string{""}
	return &Config{ServerConfig: server, Path: "/elevenlabs/webhook", Tolerance: 30 * time.Minute}
}

func createTracesReceiver(
	_ context.Context,
	set receiver.Settings,
	cfg component.Config,
	next consumer.Traces,
) (receiver.Traces, error) {
	return &webhookReceiver{cfg: cfg.(*Config), settings: set.TelemetrySettings, logger: set.Logger, next: next}, nil
}
