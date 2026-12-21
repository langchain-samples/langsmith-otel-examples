package elevenlabsprocessor

import "errors"

// Config is the processor's block in collector/config.yaml:
//
//	elevenlabs:
//	  slow_turn_threshold_ms: 1200
//	  slow_turn_tag: slow-turn
type Config struct {
	// SlowTurnThresholdMs flags agent turns whose end-to-end response latency
	// (elevenlabs.metric.convai_ttf_audio_since_silence_ms) is above this value.
	SlowTurnThresholdMs float64 `mapstructure:"slow_turn_threshold_ms"`
	// SlowTurnTag is added to langsmith.span.tags on slow turns, so you can
	// filter for them in LangSmith.
	SlowTurnTag string `mapstructure:"slow_turn_tag"`
}

func (c *Config) Validate() error {
	if c.SlowTurnThresholdMs <= 0 {
		return errors.New("slow_turn_threshold_ms must be positive")
	}
	if c.SlowTurnTag == "" {
		return errors.New("slow_turn_tag must not be empty")
	}
	return nil
}
