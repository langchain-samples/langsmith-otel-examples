package elevenlabsreceiver

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"go.opentelemetry.io/collector/component/componenttest"
	"go.opentelemetry.io/collector/config/configopaque"
	"go.opentelemetry.io/collector/consumer/consumertest"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.uber.org/zap"
)

const secret = "wsec_test"

var fixture = func() []byte {
	b, err := os.ReadFile("../../../vendors/elevenlabs/fixtures/conversation_otlp.json")
	if err != nil {
		panic(err)
	}
	return b
}()

func sign(body []byte, key string, ts int64) string {
	mac := hmac.New(sha256.New, []byte(key))
	fmt.Fprintf(mac, "%d.", ts)
	mac.Write(body)
	return fmt.Sprintf("t=%d,v0=%s", ts, hex.EncodeToString(mac.Sum(nil)))
}

func post(t *testing.T, r *webhookReceiver, body []byte, contentType, signature string) int {
	t.Helper()
	req := httptest.NewRequest(http.MethodPost, "/elevenlabs/webhook", bytes.NewReader(body))
	req.Header.Set("Content-Type", contentType)
	if signature != "" {
		req.Header.Set("ElevenLabs-Signature", signature)
	}
	rec := httptest.NewRecorder()
	r.handle(rec, req)
	return rec.Code
}

func newReceiver(key string) (*webhookReceiver, *consumertest.TracesSink) {
	sink := &consumertest.TracesSink{}
	cfg := createDefaultConfig().(*Config)
	cfg.Secret = configopaque.String(key)
	return &webhookReceiver{cfg: cfg, settings: componenttest.NewNopTelemetrySettings(), logger: zap.NewNop(), next: sink}, sink
}

func TestAcceptsSignedExportsInEveryShape(t *testing.T) {
	now := time.Now().Unix()
	envelope := []byte(`{"type":"post_call_transcription_otel","event_timestamp":1,"data":{"conversation_id":"c","otlp_traces":` +
		string(fixture) + `}}`)
	td, err := (&ptrace.JSONUnmarshaler{}).UnmarshalTraces(fixture)
	if err != nil {
		t.Fatal(err)
	}
	proto, err := (&ptrace.ProtoMarshaler{}).MarshalTraces(td)
	if err != nil {
		t.Fatal(err)
	}
	for name, tc := range map[string]struct {
		body        []byte
		contentType string
	}{
		"bare JSON (Send directly to an OpenTelemetry collector)": {fixture, "application/json"},
		"envelope": {envelope, "application/json"},
		"protobuf": {proto, "application/x-protobuf"},
	} {
		t.Run(name, func(t *testing.T) {
			r, sink := newReceiver(secret)
			if code := post(t, r, tc.body, tc.contentType, sign(tc.body, secret, now)); code != http.StatusOK {
				t.Fatalf("status %d", code)
			}
			if got := sink.SpanCount(); got != 12 {
				t.Fatalf("got %d spans, want 12", got)
			}
		})
	}
}

func TestRejectsBadSignatures(t *testing.T) {
	now := time.Now().Unix()
	for name, sig := range map[string]string{
		"missing":    "",
		"malformed":  "v0=abc",
		"wrong key":  sign(fixture, "other", now),
		"stale":      sign(fixture, secret, now-3600),
		"future":     sign(fixture, secret, now+3600),
		"tampered":   sign(append([]byte(" "), fixture...), secret, now),
		"not hex":    fmt.Sprintf("t=%d,v0=zz", now),
		"no version": fmt.Sprintf("t=%d", now),
	} {
		t.Run(name, func(t *testing.T) {
			r, sink := newReceiver(secret)
			if code := post(t, r, fixture, "application/json", sig); code != http.StatusUnauthorized {
				t.Fatalf("status %d, want 401", code)
			}
			if sink.SpanCount() != 0 {
				t.Fatal("rejected request reached the pipeline")
			}
		})
	}
	r, _ := newReceiver("") // no secret configured: nothing gets in
	if code := post(t, r, fixture, "application/json", sign(fixture, "", now)); code != http.StatusUnauthorized {
		t.Fatalf("no secret: status %d, want 401", code)
	}
}

func TestIgnoresOtherEventsAndRejectsNonOTLP(t *testing.T) {
	now := time.Now().Unix()
	r, sink := newReceiver(secret)
	audio := []byte(`{"type":"post_call_audio","data":{"full_audio":"..."}}`)
	if code := post(t, r, audio, "application/json", sign(audio, secret, now)); code != http.StatusOK {
		t.Fatalf("audio event: status %d, want 200", code)
	}
	junk := []byte(`not json`)
	if code := post(t, r, junk, "application/json", sign(junk, secret, now)); code != http.StatusBadRequest {
		t.Fatalf("junk: status %d, want 400", code)
	}
	if sink.SpanCount() != 0 {
		t.Fatal("non-trace bodies reached the pipeline")
	}
}

func TestServesOnConfiguredEndpoint(t *testing.T) {
	r, sink := newReceiver(secret)
	r.cfg.NetAddr.Endpoint = "127.0.0.1:0"
	r.cfg.MaxRequestBodySize = int64(len(fixture))
	if err := r.Start(context.Background(), componenttest.NewNopHost()); err != nil {
		t.Fatal(err)
	}
	defer r.Shutdown(context.Background())
	send := func(body []byte) int {
		req, _ := http.NewRequest(http.MethodPost, "http://"+r.addr+r.cfg.Path, bytes.NewReader(body))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("ElevenLabs-Signature", sign(body, secret, time.Now().Unix()))
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		return resp.StatusCode
	}
	if code := send(fixture); code != http.StatusOK || sink.SpanCount() != 12 {
		t.Fatalf("status %d, %d spans", code, sink.SpanCount())
	}
	if code := send(append(fixture, ' ')); code != http.StatusRequestEntityTooLarge {
		t.Fatalf("over max_request_body_size: status %d, want 413", code)
	}
}

func TestConfigValidate(t *testing.T) {
	if err := createDefaultConfig().(*Config).Validate(); err != nil {
		t.Fatalf("default config: %v", err)
	}
	bad := createDefaultConfig().(*Config)
	bad.Path = "webhook"
	if bad.Validate() == nil {
		t.Fatal("path without a leading slash passed")
	}
}
