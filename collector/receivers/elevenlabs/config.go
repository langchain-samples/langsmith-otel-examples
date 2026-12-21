package elevenlabsreceiver

import (
	"errors"
	"time"

	"go.opentelemetry.io/collector/config/confighttp"
	"go.opentelemetry.io/collector/config/configopaque"
)

// Config is the receiver's block in collector/config.yaml:
//
//	elevenlabs_webhook:
//	  endpoint: 0.0.0.0:4319
//	  path: /elevenlabs/webhook
//	  secret: ${env:ELEVENLABS_WEBHOOK_SECRET}
type Config struct {
	// The standard collector HTTP server settings: endpoint, tls,
	// max_request_body_size, auth and so on. ElevenLabs only calls HTTPS URLs,
	// so set tls or terminate TLS in front (ngrok, a load balancer, an ingress).
	confighttp.ServerConfig `mapstructure:",squash"`
	// Path is the URL path ElevenLabs posts to.
	Path string `mapstructure:"path"`
	// Secret is the webhook's HMAC secret from ElevenLabs. When it's empty, the
	// receiver rejects every request, so the collector still starts without it.
	Secret configopaque.String `mapstructure:"secret"`
	// Tolerance is how old a signature's timestamp may be. ElevenLabs' SDKs use 30 minutes.
	Tolerance time.Duration `mapstructure:"tolerance"`
}

func (c *Config) Validate() error {
	if c.NetAddr.Endpoint == "" {
		return errors.New("endpoint must not be empty")
	}
	if c.Path == "" || c.Path[0] != '/' {
		return errors.New("path must start with /")
	}
	if c.Tolerance <= 0 {
		return errors.New("tolerance must be positive")
	}
	return nil
}
