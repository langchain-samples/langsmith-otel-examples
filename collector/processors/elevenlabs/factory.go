// Package elevenlabsprocessor is an example custom OpenTelemetry Collector
// processor. It maps ElevenLabs post-call traces to LangSmith's conventions
// (run types, inputs, outputs, token usage, threads) and flags slow agent turns
// so they are easy to find. Use it as a template for your own processors.
package elevenlabsprocessor

import (
	"context"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/consumer"
	"go.opentelemetry.io/collector/processor"
	"go.opentelemetry.io/collector/processor/processorhelper"
)

// typeStr is the name used in collector/config.yaml.
var typeStr = component.MustNewType("elevenlabs")

// NewFactory is what the collector builder (ocb) registers; see builder-config.yaml.
func NewFactory() processor.Factory {
	return processor.NewFactory(
		typeStr,
		createDefaultConfig,
		processor.WithTraces(createTracesProcessor, component.StabilityLevelDevelopment),
	)
}

func createDefaultConfig() component.Config {
	return &Config{SlowTurnThresholdMs: 1200, SlowTurnTag: "slow-turn"}
}

func createTracesProcessor(
	ctx context.Context,
	set processor.Settings,
	cfg component.Config,
	next consumer.Traces,
) (processor.Traces, error) {
	p := &elevenlabsProcessor{cfg: cfg.(*Config), logger: set.Logger}
	return processorhelper.NewTraces(ctx, set, cfg, next, p.processTraces,
		processorhelper.WithCapabilities(consumer.Capabilities{MutatesData: true}))
}
