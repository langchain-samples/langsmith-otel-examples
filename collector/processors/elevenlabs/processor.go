package elevenlabsprocessor

import (
	"context"
	"strconv"
	"strings"

	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.uber.org/zap"
)

const (
	agentSpanName   = "agent_response"                                      // name after mapping
	rawAgentSpan    = "elevenlabs.recv.agent_response"                      // name before mapping
	latencyAttr     = "elevenlabs.metric.convai_ttf_audio_since_silence_ms" // end-to-end response latency
	tagsAttr        = "langsmith.span.tags"                                 // comma-separated LangSmith tags
	slowAttr        = "langsmith.metadata.slow_turn"
	bucketAttr      = "langsmith.metadata.latency_bucket"
	elevenlabsScope = "elevenlabs.convai"
)

type slowTurnProcessor struct {
	cfg    *Config
	logger *zap.Logger
}

// processTraces runs once per batch. It maps ElevenLabs post-call traces to
// LangSmith's conventions (mapping.go), then flags slow agent turns. Spans
// from other sources pass through unchanged.
func (p *slowTurnProcessor) processTraces(_ context.Context, td ptrace.Traces) (ptrace.Traces, error) {
	if n := mapConversations(td); n > 0 {
		p.logger.Debug("mapped ElevenLabs conversations", zap.Int("count", n))
	}
	flagged := 0
	for _, rs := range td.ResourceSpans().All() {
		for _, ss := range rs.ScopeSpans().All() {
			if ss.Scope().Name() != elevenlabsScope {
				continue
			}
			for _, span := range ss.Spans().All() {
				if span.Name() != agentSpanName && span.Name() != rawAgentSpan {
					continue
				}
				latency, ok := number(span.Attributes(), latencyAttr)
				if !ok {
					continue
				}
				slow := latency > p.cfg.SlowTurnThresholdMs
				span.Attributes().PutBool(slowAttr, slow)
				span.Attributes().PutStr(bucketAttr, bucket(latency, p.cfg.SlowTurnThresholdMs))
				if slow {
					addTag(span.Attributes(), p.cfg.SlowTurnTag)
					flagged++
				}
			}
		}
	}
	if flagged > 0 {
		p.logger.Debug("flagged slow ElevenLabs turns", zap.Int("count", flagged))
	}
	return td, nil
}

func number(attrs pcommon.Map, key string) (float64, bool) {
	v, ok := attrs.Get(key)
	if !ok {
		return 0, false
	}
	switch v.Type() {
	case pcommon.ValueTypeDouble:
		return v.Double(), true
	case pcommon.ValueTypeInt:
		return float64(v.Int()), true
	case pcommon.ValueTypeStr:
		f, err := strconv.ParseFloat(v.Str(), 64)
		return f, err == nil
	}
	return 0, false
}

// bucket groups latency relative to the threshold: under half is fast.
func bucket(latency, threshold float64) string {
	switch {
	case latency > threshold:
		return "slow"
	case latency > threshold/2:
		return "ok"
	default:
		return "fast"
	}
}

// addTag appends a tag to langsmith.span.tags, keeping tags already there. The
// attribute can be a comma-separated string or a string array; other types are
// replaced with the tag.
func addTag(attrs pcommon.Map, tag string) {
	existing, ok := attrs.Get(tagsAttr)
	switch {
	case ok && existing.Type() == pcommon.ValueTypeSlice:
		tags := existing.Slice()
		for i := 0; i < tags.Len(); i++ {
			if strings.TrimSpace(tags.At(i).AsString()) == tag {
				return
			}
		}
		tags.AppendEmpty().SetStr(tag)
	case ok && existing.Type() == pcommon.ValueTypeStr && existing.Str() != "":
		for _, t := range strings.Split(existing.Str(), ",") {
			if strings.TrimSpace(t) == tag {
				return
			}
		}
		attrs.PutStr(tagsAttr, existing.Str()+","+tag)
	default:
		attrs.PutStr(tagsAttr, tag)
	}
}
