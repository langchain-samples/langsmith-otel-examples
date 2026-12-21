package elevenlabsprocessor

import (
	"encoding/json"
	"math"
	"strings"

	"go.opentelemetry.io/collector/pdata/pcommon"
)

// Longest first, so "input_cache_read" wins over "input".
var usageCategories = []string{
	"output_total_reasoning_portion", "input_cache_write", "input_cache_read", "output_total", "input",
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
