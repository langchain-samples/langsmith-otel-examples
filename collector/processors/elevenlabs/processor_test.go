package elevenlabsprocessor

import (
	"context"
	"testing"

	"go.opentelemetry.io/collector/component/componenttest"
	"go.opentelemetry.io/collector/consumer/consumertest"
	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.opentelemetry.io/collector/processor/processortest"
)

func span(ss ptrace.ScopeSpans, name string, latency float64, tags string) {
	s := ss.Spans().AppendEmpty()
	s.SetName(name)
	if latency >= 0 {
		s.Attributes().PutDouble(latencyAttr, latency)
	}
	if tags != "" {
		s.Attributes().PutStr(tagsAttr, tags)
	}
}

func TestFlagsSlowTurns(t *testing.T) {
	td := ptrace.NewTraces()
	ss := td.ResourceSpans().AppendEmpty().ScopeSpans().AppendEmpty()
	ss.Scope().SetName(elevenlabsScope)
	span(ss, agentSpanName, 2500, "interrupted") // slow, keeps existing tag
	span(ss, agentSpanName, 300, "")             // fast
	span(ss, "user_turn", 9999, "")              // not an agent span
	span(ss, agentSpanName, -1, "")              // no metric
	str := ss.Spans().AppendEmpty()              // latency sent as a string
	str.SetName(agentSpanName)
	str.Attributes().PutStr(latencyAttr, "1500")

	other := td.ResourceSpans().AppendEmpty().ScopeSpans().AppendEmpty()
	other.Scope().SetName("langsmith")
	span(other, agentSpanName, 9999, "") // not from ElevenLabs

	sink := new(consumertest.TracesSink)
	f := NewFactory()
	p, err := f.CreateTraces(context.Background(), processortest.NewNopSettings(f.Type()), f.CreateDefaultConfig(), sink)
	if err != nil {
		t.Fatal(err)
	}
	if err := p.Start(context.Background(), componenttest.NewNopHost()); err != nil {
		t.Fatal(err)
	}
	if err := p.ConsumeTraces(context.Background(), td); err != nil {
		t.Fatal(err)
	}

	got := sink.AllTraces()[0].ResourceSpans()
	spans := got.At(0).ScopeSpans().At(0).Spans()
	if tags, _ := spans.At(0).Attributes().Get(tagsAttr); tags.Str() != "interrupted,slow-turn" {
		t.Errorf("slow span tags = %q", tags.Str())
	}
	if b, _ := spans.At(1).Attributes().Get(bucketAttr); b.Str() != "fast" {
		t.Errorf("fast span bucket = %q", b.Str())
	}
	for i := 2; i < 4; i++ {
		if _, ok := spans.At(i).Attributes().Get(slowAttr); ok {
			t.Errorf("span %d should be untouched", i)
		}
	}
	if b, _ := spans.At(4).Attributes().Get(bucketAttr); b.Str() != "slow" {
		t.Errorf("string latency bucket = %q", b.Str())
	}
	if _, ok := got.At(1).ScopeSpans().At(0).Spans().At(0).Attributes().Get(slowAttr); ok {
		t.Error("non-ElevenLabs span should be untouched")
	}
}

func TestConfigValidate(t *testing.T) {
	if err := (&Config{SlowTurnThresholdMs: 0, SlowTurnTag: "x"}).Validate(); err == nil {
		t.Error("expected error for zero threshold")
	}
	if err := createDefaultConfig().(*Config).Validate(); err != nil {
		t.Error(err)
	}
}

func TestAddTagKeepsArrayTags(t *testing.T) {
	td := ptrace.NewTraces()
	attrs := td.ResourceSpans().AppendEmpty().ScopeSpans().AppendEmpty().Spans().AppendEmpty().Attributes()
	tags := attrs.PutEmptySlice(tagsAttr)
	tags.AppendEmpty().SetStr("interrupted")
	addTag(attrs, "slow-turn")
	addTag(attrs, "slow-turn")
	got, _ := attrs.Get(tagsAttr)
	if got.Type() != pcommon.ValueTypeSlice || got.Slice().Len() != 2 || got.Slice().At(1).Str() != "slow-turn" {
		t.Errorf("array tags = %v", got.AsRaw())
	}
}
