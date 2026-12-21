package elevenlabsprocessor

import (
	"encoding/json"
	"os"
	"reflect"
	"testing"

	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
)

// The fixture and the expected output live with the Python reference mapping;
// tests/test_vendors.py checks that mapping.py produces the same file.
const (
	fixturePath = "../../../vendors/elevenlabs/fixtures/conversation_otlp.json"
	goldenPath  = "../../../vendors/elevenlabs/fixtures/conversation_mapped.json"
)

func load(t *testing.T, path string) ptrace.Traces {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	td, err := (&ptrace.JSONUnmarshaler{}).UnmarshalTraces(raw)
	if err != nil {
		t.Fatal(err)
	}
	return td
}

// spanView is what LangSmith reads from a span: its name and attributes, with
// JSON-string attributes decoded so key order and spacing don't matter.
type spanView struct {
	Name  string
	Attrs map[string]any
}

func view(td ptrace.Traces) map[string]spanView {
	out := map[string]spanView{}
	for _, rs := range td.ResourceSpans().All() {
		for _, ss := range rs.ScopeSpans().All() {
			for _, sp := range ss.Spans().All() {
				attrs := map[string]any{}
				for k, v := range sp.Attributes().All() {
					attrs[k] = decoded(v)
				}
				out[sp.SpanID().String()] = spanView{Name: sp.Name(), Attrs: attrs}
			}
		}
	}
	return out
}

func decoded(v pcommon.Value) any {
	if v.Type() == pcommon.ValueTypeStr {
		var out any
		if json.Unmarshal([]byte(v.Str()), &out) == nil {
			switch out.(type) {
			case map[string]any, []any:
				return out
			}
		}
	}
	return v.AsRaw()
}

func TestMappingMatchesPythonReference(t *testing.T) {
	td := load(t, fixturePath)
	if n := mapConversations(td); n != 1 {
		t.Fatalf("mapped %d conversations, want 1", n)
	}
	got, want := view(td), view(load(t, goldenPath))
	if len(got) != len(want) {
		t.Fatalf("got %d spans, want %d", len(got), len(want))
	}
	for id, w := range want {
		g := got[id]
		if g.Name != w.Name {
			t.Errorf("span %s: name %q, want %q", id, g.Name, w.Name)
		}
		for k, wv := range w.Attrs {
			if gv, ok := g.Attrs[k]; !ok || !reflect.DeepEqual(gv, wv) {
				t.Errorf("span %s (%s): %s = %#v, want %#v", id, w.Name, k, gv, wv)
			}
		}
		for k := range g.Attrs {
			if _, ok := w.Attrs[k]; !ok {
				t.Errorf("span %s (%s): unexpected attribute %s", id, w.Name, k)
			}
		}
	}
}

func TestMappingSkipsMappedAndOtherSpans(t *testing.T) {
	td := load(t, goldenPath) // already mapped, as if sent through the bridge
	before := view(td)
	if n := mapConversations(td); n != 0 {
		t.Fatalf("mapped %d conversations, want 0", n)
	}
	if !reflect.DeepEqual(view(td), before) {
		t.Fatal("an already-mapped trace changed")
	}

	other := ptrace.NewTraces()
	ss := other.ResourceSpans().AppendEmpty().ScopeSpans().AppendEmpty()
	ss.Scope().SetName("langsmith")
	ss.Spans().AppendEmpty().SetName(rootSpan)
	if n := mapConversations(other); n != 0 {
		t.Fatal("mapped spans from another scope")
	}
}
