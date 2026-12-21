package elevenlabsreceiver

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"go.opentelemetry.io/collector/component"
	"go.opentelemetry.io/collector/component/componentstatus"
	"go.opentelemetry.io/collector/consumer"
	"go.opentelemetry.io/collector/pdata/ptrace"
	"go.uber.org/zap"
)

type webhookReceiver struct {
	cfg      *Config
	settings component.TelemetrySettings
	logger   *zap.Logger
	next     consumer.Traces
	server   *http.Server
	addr     string           // the address it listens on, once started
	now      func() time.Time // for tests
}

func (r *webhookReceiver) Start(ctx context.Context, host component.Host) error {
	if r.cfg.Secret == "" {
		r.logger.Warn("no ElevenLabs webhook secret set; every request will be rejected")
	}
	mux := http.NewServeMux()
	mux.HandleFunc(r.cfg.Path, r.handle)
	server, err := r.cfg.ToServer(ctx, host.GetExtensions(), r.settings, mux)
	if err != nil {
		return err
	}
	ln, err := r.cfg.ToListener(ctx)
	if err != nil {
		return err
	}
	r.server, r.addr = server, ln.Addr().String()
	go func() {
		if err := server.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
			componentstatus.ReportStatus(host, componentstatus.NewFatalErrorEvent(err))
		}
	}()
	return nil
}

func (r *webhookReceiver) Shutdown(ctx context.Context) error {
	if r.server == nil {
		return nil
	}
	return r.server.Shutdown(ctx)
}

func (r *webhookReceiver) handle(w http.ResponseWriter, req *http.Request) {
	if req.Method != http.MethodPost {
		http.Error(w, "POST only", http.StatusMethodNotAllowed)
		return
	}
	body, err := io.ReadAll(req.Body) // the server caps it at max_request_body_size
	if tooLarge := (*http.MaxBytesError)(nil); errors.As(err, &tooLarge) {
		http.Error(w, "body too large", http.StatusRequestEntityTooLarge)
		return
	} else if err != nil {
		http.Error(w, "unreadable body", http.StatusBadRequest)
		return
	}
	if err := r.verify(body, req.Header.Get("ElevenLabs-Signature")); err != nil {
		r.logger.Warn("rejected ElevenLabs webhook", zap.Error(err))
		http.Error(w, "unauthorized", http.StatusUnauthorized) // the reason is in the log; 4xx: no retry
		return
	}
	td, skip, err := decode(body, req.Header.Get("Content-Type"))
	switch {
	case err != nil:
		r.logger.Warn("ElevenLabs webhook isn't an OTLP trace", zap.Error(err))
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	case skip != "":
		w.WriteHeader(http.StatusOK) // audio, JSON transcripts and other events: acknowledge, ignore
		return
	}
	if err := r.next.ConsumeTraces(req.Context(), td); err != nil {
		r.logger.Error("pipeline refused ElevenLabs trace", zap.Error(err))
		http.Error(w, "pipeline refused the trace", http.StatusServiceUnavailable) // 5xx: retried
		return
	}
	r.logger.Debug("received ElevenLabs trace", zap.Int("spans", td.SpanCount()))
	w.WriteHeader(http.StatusOK)
}

// verify checks ElevenLabs-Signature: t={unix},v0={hex hmac_sha256(secret, "{t}.{body}")}.
func (r *webhookReceiver) verify(body []byte, header string) error {
	if r.cfg.Secret == "" {
		return errors.New("no webhook secret configured")
	}
	if header == "" {
		return errors.New("missing ElevenLabs-Signature")
	}
	var ts, sig string
	for _, part := range strings.Split(header, ",") {
		k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
		switch k {
		case "t":
			ts = v
		case "v0":
			sig = v
		}
	}
	unix, err := strconv.ParseInt(ts, 10, 64)
	if err != nil || sig == "" {
		return errors.New("malformed ElevenLabs-Signature")
	}
	now := time.Now
	if r.now != nil {
		now = r.now
	}
	if age := now().Sub(time.Unix(unix, 0)); age > r.cfg.Tolerance || age < -r.cfg.Tolerance {
		return errors.New("stale ElevenLabs-Signature")
	}
	mac := hmac.New(sha256.New, []byte(r.cfg.Secret))
	mac.Write([]byte(ts + "."))
	mac.Write(body)
	got, err := hex.DecodeString(sig)
	if err != nil || !hmac.Equal(got, mac.Sum(nil)) {
		return errors.New("bad ElevenLabs-Signature")
	}
	return nil
}

// decode returns the trace in a webhook body: OTLP protobuf, the bare OTLP JSON
// export ("Send directly to an OpenTelemetry collector"), or the JSON envelope
// with the export at data.otlp_traces. skip names an event type that isn't an
// OpenTelemetry transcript.
func decode(body []byte, contentType string) (td ptrace.Traces, skip string, err error) {
	if strings.HasPrefix(contentType, "application/x-protobuf") {
		td, err = (&ptrace.ProtoUnmarshaler{}).UnmarshalTraces(body)
		return td, "", err
	}
	var envelope struct {
		Type string `json:"type"`
		Data *struct {
			OTLP json.RawMessage `json:"otlp_traces"`
		} `json:"data"`
	}
	if err := json.Unmarshal(body, &envelope); err != nil {
		return td, "", fmt.Errorf("invalid JSON: %w", err)
	}
	if envelope.Type != "" {
		if !strings.HasSuffix(envelope.Type, "_otel") {
			return td, envelope.Type, nil
		}
		if envelope.Data == nil || len(envelope.Data.OTLP) == 0 {
			return td, "", errors.New("envelope has no data.otlp_traces")
		}
		body = envelope.Data.OTLP
	}
	td, err = (&ptrace.JSONUnmarshaler{}).UnmarshalTraces(body)
	if err == nil && td.SpanCount() == 0 {
		err = errors.New("no spans")
	}
	return td, "", err
}
