package elevenlabsprocessor

import (
	"bytes"
	"encoding/json"
	"math"
	"sort"
	"strings"

	"go.opentelemetry.io/collector/pdata/pcommon"
	"go.opentelemetry.io/collector/pdata/ptrace"
)

// This file translates an ElevenLabs post-call trace into LangSmith's OTel
// conventions, the same way vendors/elevenlabs/mapping.py does. ElevenLabs
// emits elevenlabs.* attributes only; LangSmith reads gen_ai.* and langsmith.*
// keys for run types, inputs, outputs, token usage and threads. The original
// attributes stay on the span.
//
//	elevenlabs.conversation         -> chain (root); inputs = transcript, outputs = analysis
//	elevenlabs.recv.user_transcript -> chain "user_turn"; inputs = user message
//	elevenlabs.recv.agent_response  -> llm "agent_response"; inputs = conversation so far,
//	                                   outputs = reply, usage + cost from elevenlabs.llm_usage.*
//	elevenlabs.tool.{name}          -> tool; inputs = params, outputs = result
//
// It needs the whole conversation in one batch: the root's inputs and each
// response's inputs are built from every transcript span. ElevenLabs' post-call
// webhook sends one complete trace per request, so keep this processor ahead
// of any batch processor that could split a request.

const (
	attrPrefix  = "elevenlabs."
	usagePrefix = "elevenlabs.llm_usage."
	rootSpan    = "elevenlabs.conversation"
	userSpan    = "elevenlabs.recv.user_transcript"
	recvPrefix  = "elevenlabs.recv."
	toolPrefix  = "elevenlabs.tool."
	metricPref  = "elevenlabs.metric."
	metaPrefix  = "langsmith.metadata."
)

// Longest first, so "input_cache_read" wins over "input".
var usageCategories = []string{
	"output_total_reasoning_portion", "input_cache_write", "input_cache_read", "output_total", "input",
}

var rootMetadataKeys = map[string]bool{
	"agent_id": true, "agent_name": true, "conversation_id": true, "conversation_product": true,
	"status": true, "session.duration_ms": true, "source": true, "user_id": true, "environment": true,
	"cost": true, "cost_fiat": true, "authorization_method": true, "termination_reason": true,
}

var rootMetadataPrefixes = []string{"analysis.", "dynamic_variable.", "telephony.", "batch.", "visited_agents."}

var agentMetadataKeys = []string{
	"voice_id", "interrupted", "ignored_as_backchannel", "platform_event", "reasoning_content",
	"rag.retrieval_query", "rag.latency_ms", "turn.workflow_node_id", "turn.branch_id",
	"turn.version_id", "turn.index",
}

type message struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type turn struct {
	span ptrace.Span
	msg  message
}

// mapConversations maps every ElevenLabs post-call trace in the batch. Spans
// that were already mapped (sent through the bridge) or come from the live
// monitoring stream have other names and pass through unchanged.
func mapConversations(td ptrace.Traces) int {
	mapped := 0
	for _, rs := range td.ResourceSpans().All() {
		var spans []ptrace.Span
		for _, ss := range rs.ScopeSpans().All() {
			if ss.Scope().Name() == elevenlabsScope {
				for _, sp := range ss.Spans().All() {
					spans = append(spans, sp)
				}
			}
		}
		if len(spans) > 0 && mapResource(rs.Resource().Attributes(), spans) {
			mapped++
		}
	}
	return mapped
}

func mapResource(resource pcommon.Map, spans []ptrace.Span) bool {
	var root ptrace.Span
	hasRoot := false
	for _, sp := range spans {
		if sp.Name() == rootSpan {
			root, hasRoot = sp, true
			break
		}
	}
	rootAttrs := pcommon.NewMap()
	if hasRoot {
		rootAttrs = root.Attributes()
	}
	conversationID := firstStr(rootAttrs, resource, "elevenlabs.conversation_id")
	agentID := firstStr(rootAttrs, resource, "elevenlabs.agent_id")
	agentName := str(rootAttrs, "elevenlabs.agent_name")

	// The transcript in order, from the transcript spans.
	var transcript []turn
	for _, sp := range spans {
		if !strings.HasPrefix(sp.Name(), recvPrefix) {
			continue
		}
		t := turn{span: sp, msg: message{Role: "assistant", Content: str(sp.Attributes(), "elevenlabs.agent.text")}}
		if sp.Name() == userSpan {
			t.msg = message{Role: "user", Content: str(sp.Attributes(), "elevenlabs.user.text")}
		}
		transcript = append(transcript, t)
	}
	if !hasRoot && len(transcript) == 0 {
		return false
	}
	sort.SliceStable(transcript, func(i, j int) bool {
		a, b := transcript[i].span, transcript[j].span
		ai, bi := intOr0(a.Attributes(), "elevenlabs.turn.index"), intOr0(b.Attributes(), "elevenlabs.turn.index")
		if ai != bi {
			return ai < bi
		}
		return a.StartTimestamp() < b.StartTimestamp()
	})

	for _, sp := range spans {
		a := sp.Attributes()
		w := newWriter()
		w.metaStr("thread_id", conversationID)
		w.metaStr("conversation_id", conversationID)
		if v := str(a, "elevenlabs.turn.agent_id"); v != "" {
			w.metaStr("agent_id", v)
		} else {
			w.metaStr("agent_id", agentID)
		}
		w.metaStr("ls_provider", "elevenlabs")

		switch {
		case hasRoot && sp.Name() == rootSpan:
			name := agentName
			if name == "" {
				name = "ElevenLabs conversation"
			}
			w.str("langsmith.span.kind", "chain")
			w.str("langsmith.trace.name", name)
			sp.SetName(name)
			w.json("gen_ai.prompt", map[string]any{"messages": messages(transcript)})
			w.json("gen_ai.completion", rootOutputs(a))
			for key, v := range a.All() {
				short, ok := strings.CutPrefix(key, attrPrefix)
				if !ok || !(rootMetadataKeys[short] || hasAnyPrefix(short, rootMetadataPrefixes)) {
					continue
				}
				// "source" is the collector's vendor tag; keep ElevenLabs' own value apart.
				name := strings.ReplaceAll(short, ".", "_")
				if short == "source" {
					name = "elevenlabs_source"
				}
				w.meta(name, v)
			}

		case sp.Name() == userSpan:
			w.str("langsmith.span.kind", "chain")
			sp.SetName("user_turn")
			w.json("gen_ai.prompt", map[string]any{
				"messages": []message{{Role: "user", Content: str(a, "elevenlabs.user.text")}},
			})
			w.metaFrom(a, "turn_index", "elevenlabs.turn.index")
			w.metaFrom(a, "interrupted", "elevenlabs.interrupted")

		case sp.Name() == "elevenlabs.recv.agent_response":
			w.str("langsmith.span.kind", "llm")
			usage, usageModel := usageMetadata(a)
			model := str(a, "elevenlabs.producing_llm")
			if model == "" {
				model = str(a, "elevenlabs.llm_override")
			}
			if model == "" {
				model = usageModel
			}
			sp.SetName("agent_response")
			var history []turn
			for i, t := range transcript {
				if t.span == sp {
					history = transcript[:i]
					break
				}
			}
			w.json("gen_ai.prompt", map[string]any{"messages": messages(history)})
			w.json("gen_ai.completion", map[string]any{
				"messages": []message{{Role: "assistant", Content: str(a, "elevenlabs.agent.text")}},
			})
			if model != "" {
				w.str("gen_ai.request.model", model)
				w.str("gen_ai.response.model", model)
				w.metaStr("ls_model_name", model)
			}
			if usage != nil {
				w.json("langsmith.usage_metadata", usage)
			}
			for key, v := range a.All() {
				if name, ok := strings.CutPrefix(key, metricPref); ok {
					w.meta(name, v)
				}
			}
			for _, key := range agentMetadataKeys {
				w.metaFrom(a, strings.ReplaceAll(key, ".", "_"), attrPrefix+key)
			}
			if v, ok := a.Get("elevenlabs.interrupted"); ok && truthy(v) {
				w.str("langsmith.span.tags", "interrupted")
			}

		case strings.HasPrefix(sp.Name(), toolPrefix):
			w.str("langsmith.span.kind", "tool")
			name := str(a, "elevenlabs.tool.name")
			if name == "" {
				name = strings.TrimPrefix(sp.Name(), toolPrefix)
			}
			sp.SetName(name)
			if v, ok := a.Get("elevenlabs.tool.params"); ok {
				w.set("gen_ai.prompt", v)
			}
			if v, ok := a.Get("elevenlabs.tool.result"); ok {
				w.set("gen_ai.completion", v)
			}
			w.metaFrom(a, "tool_latency_ms", "elevenlabs.tool.latency_ms")
		}
		w.apply(a)
	}
	return true
}

func rootOutputs(a pcommon.Map) map[string]any {
	out := map[string]any{}
	for key, attr := range map[string]string{
		"status":             "elevenlabs.status",
		"termination_reason": "elevenlabs.termination_reason",
		"call_successful":    "elevenlabs.analysis.call_successful",
		"summary":            "elevenlabs.analysis.transcript_summary",
	} {
		if v, ok := a.Get(attr); ok {
			out[key] = v.AsRaw()
		}
	}
	for key, prefix := range map[string]string{
		"evaluation":      "elevenlabs.analysis.evaluation_criteria_results.",
		"data_collection": "elevenlabs.analysis.data_collection_results.",
	} {
		group := map[string]any{}
		for k, v := range a.All() {
			if strings.HasPrefix(k, prefix) {
				group[k[strings.LastIndex(k, ".")+1:]] = maybeJSON(v)
			}
		}
		if len(group) > 0 {
			out[key] = group
		}
	}
	return out
}

// usageMetadata folds elevenlabs.llm_usage.{model}.{category} = {"tokens", "price"}
// into LangSmith usage_metadata. Model IDs can contain dots (gpt-4.1-mini), so
// match the category suffix. ElevenLabs' input excludes cache reads and writes;
// LangSmith's input_tokens includes them.
func usageMetadata(a pcommon.Map) (map[string]any, string) {
	tokens, price := map[string]int64{}, map[string]float64{}
	found, model := false, ""
	for key, raw := range a.All() {
		rest, ok := strings.CutPrefix(key, usagePrefix)
		if !ok {
			continue
		}
		category := ""
		for _, c := range usageCategories {
			if strings.HasSuffix(rest, "."+c) {
				category = c
				break
			}
		}
		if category == "" {
			continue
		}
		if model == "" {
			model = rest[:len(rest)-len(category)-1]
		}
		value, ok := maybeJSON(raw).(map[string]any)
		if !ok {
			continue
		}
		found = true
		tokens[category] += int64(toFloat(value["tokens"]))
		price[category] += toFloat(value["price"])
	}
	if !found {
		return nil, model
	}
	in := tokens["input"] + tokens["input_cache_read"] + tokens["input_cache_write"]
	out := tokens["output_total"]
	inCost := price["input"] + price["input_cache_read"] + price["input_cache_write"]
	usage := map[string]any{
		"input_tokens":  in,
		"output_tokens": out,
		"total_tokens":  in + out,
		"input_cost":    round8(inCost),
		"output_cost":   round8(price["output_total"]),
		"total_cost":    round8(inCost + price["output_total"]),
	}
	details := map[string]any{}
	if v := tokens["input_cache_read"]; v != 0 {
		details["cache_read"] = v
	}
	if v := tokens["input_cache_write"]; v != 0 {
		details["cache_creation"] = v
	}
	if len(details) > 0 {
		usage["input_token_details"] = details
	}
	if v := tokens["output_total_reasoning_portion"]; v != 0 {
		usage["output_token_details"] = map[string]any{"reasoning": v}
	}
	return usage, model
}

// writer collects attributes to add to one span. Empty strings are skipped,
// like mapping.py, and later writes to a key win.
type writer struct {
	attrs pcommon.Map
}

func newWriter() *writer { return &writer{attrs: pcommon.NewMap()} }

func (w *writer) set(key string, v pcommon.Value) {
	if v.Type() == pcommon.ValueTypeEmpty || (v.Type() == pcommon.ValueTypeStr && v.Str() == "") {
		return
	}
	v.CopyTo(w.attrs.PutEmpty(key))
}

func (w *writer) str(key, v string) {
	if v != "" {
		w.attrs.PutStr(key, v)
	}
}

func (w *writer) json(key string, v any) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if enc.Encode(v) == nil {
		w.str(key, strings.TrimSuffix(buf.String(), "\n"))
	}
}

func (w *writer) meta(name string, v pcommon.Value) { w.set(metaPrefix+name, v) }
func (w *writer) metaStr(name, v string)            { w.str(metaPrefix+name, v) }

func (w *writer) metaFrom(a pcommon.Map, name, key string) {
	if v, ok := a.Get(key); ok {
		w.meta(name, v)
	}
}

func (w *writer) apply(a pcommon.Map) {
	for k, v := range w.attrs.All() {
		v.CopyTo(a.PutEmpty(k))
	}
}

func messages(turns []turn) []message {
	out := []message{}
	for _, t := range turns {
		if t.msg.Content != "" {
			out = append(out, t.msg)
		}
	}
	return out
}

func str(a pcommon.Map, key string) string {
	if v, ok := a.Get(key); ok {
		return v.AsString()
	}
	return ""
}

func firstStr(a, b pcommon.Map, key string) string {
	if v := str(a, key); v != "" {
		return v
	}
	return str(b, key)
}

func intOr0(a pcommon.Map, key string) int64 {
	if f, ok := number(a, key); ok {
		return int64(f)
	}
	return 0
}

func hasAnyPrefix(s string, prefixes []string) bool {
	for _, p := range prefixes {
		if strings.HasPrefix(s, p) {
			return true
		}
	}
	return false
}

func truthy(v pcommon.Value) bool {
	switch v.Type() {
	case pcommon.ValueTypeBool:
		return v.Bool()
	case pcommon.ValueTypeStr:
		return v.Str() != ""
	case pcommon.ValueTypeInt:
		return v.Int() != 0
	case pcommon.ValueTypeDouble:
		return v.Double() != 0
	}
	return false
}

// maybeJSON decodes a JSON string attribute. ElevenLabs truncates long values
// at 4 KB, so a value that doesn't parse stays a string.
func maybeJSON(v pcommon.Value) any {
	if v.Type() != pcommon.ValueTypeStr {
		return v.AsRaw()
	}
	var out any
	if err := json.Unmarshal([]byte(v.Str()), &out); err != nil {
		return v.Str()
	}
	return out
}

func toFloat(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case string:
		var f float64
		if json.Unmarshal([]byte(n), &f) == nil {
			return f
		}
	}
	return 0
}

func round8(f float64) float64 { return math.Round(f*1e8) / 1e8 }
