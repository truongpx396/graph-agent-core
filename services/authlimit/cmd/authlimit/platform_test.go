package main

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/pem"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/alicebob/miniredis/v2"
	"github.com/golang-jwt/jwt/v5"

	"authlimit/internal/config"
	"authlimit/internal/identity"
)

// platformEnv is a service configuration with one registered platform. The authorization server is unreachable on purpose: a platform's
// token is checked against the platform's own key and nothing else.
func platformEnv(t *testing.T, registry string) (map[string]string, *rsa.PrivateKey) {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	der, err := x509.MarshalPKIXPublicKey(&key.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	for name, data := range map[string][]byte{"acme.pem": pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der}), "platforms.json": []byte(registry)} {
		if err := os.WriteFile(filepath.Join(dir, name), data, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	keyDir := filepath.Join(t.TempDir(), "keys")
	if _, err := identity.InitKeyset(keyDir, time.Now().Add(-time.Minute)); err != nil {
		t.Fatal(err)
	}
	return map[string]string{
		"AUTHLIMIT_ISSUER": "https://auth.localhost:8443", "AUTHLIMIT_JWKS_URL": "http://127.0.0.1:1/jwks", "AUTHLIMIT_AUDIENCE": "https://api.localhost:8443",
		"AUTHLIMIT_KEYS_DIR": keyDir, "AUTHLIMIT_REDIS_URL": "redis://" + miniredis.RunT(t).Addr(), "AUTHLIMIT_LISTEN": "127.0.0.1:" + freePort(t),
		"AUTHLIMIT_REVOCATION_POLL_MS": "100", "AUTHLIMIT_REVOCATION_MAX_STALENESS_SECONDS": "5",
		"AUTHLIMIT_MCP_METADATA_URL_TEMPLATE": "https://mcp.localhost:8443/.well-known/oauth-protected-resource{path}",
		"AUTHLIMIT_LOG_LEVEL":                 "error",
		"AUTHLIMIT_PLATFORMS_FILE":            filepath.Join(dir, "platforms.json"),
	}, key
}

func TestServeRefusesToStartOnARegistrationItCannotRead(t *testing.T) {
	env, _ := platformEnv(t, `{"platforms":[{"name":"acme","public_key_file":"acme.pem","tenants":["*"],"domains":["support"],"per_minute":5}]}`)
	cfg, err := config.Load(func(k string) string { return env[k] })
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if code := run(ctx, cfg); code != 2 {
		t.Fatalf("run returned %d, want 2 (fail closed at start)", code)
	}
}

func TestTheRealServiceServesARegisteredPlatformLimitsItAndBlocksAUser(t *testing.T) {
	env, key := platformEnv(t, `{"platforms":[{"name":"acme","public_key_file":"acme.pem","tenants":["north"],"domains":["support"],"per_minute":3}]}`)
	for k, v := range env {
		t.Setenv(k, v) // the operator commands read the environment, as inside the container
	}
	cfg, err := config.Load(os.Getenv)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan int, 1)
	go func() { done <- run(ctx, cfg) }()
	defer func() {
		cancel()
		<-done
	}()
	base := "http://" + cfg.Listen

	check := func(method, uri, user string) int {
		now := time.Now()
		token, err := jwt.NewWithClaims(jwt.SigningMethodRS256, jwt.MapClaims{
			"iss": "acme", "aud": "https://api.localhost:8443", "tenant": "north", "sub": user, "iat": now.Unix(), "exp": now.Add(time.Minute).Unix(),
		}).SignedString(key)
		if err != nil {
			t.Fatal(err)
		}
		req, _ := http.NewRequest(http.MethodGet, base+"/v1/check", nil)
		req.Header.Set("X-Forwarded-Method", method)
		req.Header.Set("X-Forwarded-Uri", uri)
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("X-Domain", "support")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		_ = resp.Body.Close()
		if resp.StatusCode == 200 && resp.Header.Get("X-Internal-Identity") == "" {
			t.Fatal("served with no identity")
		}
		return resp.StatusCode
	}
	waitFor := func(what string, ok func() bool) {
		for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(50 * time.Millisecond) {
			if ok() {
				return
			}
		}
		t.Fatalf("never happened: %s", what)
	}
	waitFor("the service answers", func() bool {
		resp, err := http.Get(base + "/healthz")
		if err != nil {
			return false
		}
		_ = resp.Body.Close()
		return true
	})
	// A cancel is never limited, so it is the probe that costs no token. 503 until the revocation list has loaded.
	waitFor("the revocation list loads", func() bool { return check("POST", "/chat/cancel", "alice") == 200 })

	// The platform's bucket holds three, shared by all its users: the fourth turn is refused though that user has sent nothing.
	for i, user := range []string{"u1", "u2", "u3"} {
		if code := check("POST", "/chat/stream/queued", user); code != 200 {
			t.Fatalf("turn %d: %d", i+1, code)
		}
	}
	if code := check("POST", "/chat/stream/queued", "u4"); code != 429 {
		t.Fatalf("over the platform's limit: %d", code)
	}

	// Block, through the operator's command: refused although every token here is newer than the block.
	who := []string{"--tenant", "acme~north", "--sub", "acme~alice"}
	if out, code := captureStdout(t, func() int { return blockCmd("block", who) }); code != 0 || !strings.Contains(out, "blocked acme~north/acme~alice") {
		t.Fatalf("block: %d %q", code, out)
	}
	waitFor("the block applies", func() bool { return check("POST", "/chat/cancel", "alice") == 401 })
	time.Sleep(1100 * time.Millisecond) // a token issued a second later is still refused
	if code := check("POST", "/chat/cancel", "alice"); code != 401 {
		t.Fatalf("a newer token of a blocked person: %d", code)
	}
	if code := check("POST", "/chat/cancel", "bob"); code != 200 {
		t.Fatalf("a colleague: %d", code)
	}
	if out, code := captureStdout(t, func() int { return revokeCmd([]string{"--list"}) }); code != 0 || !strings.Contains(out, "acme~north/acme~alice  blocked until") {
		t.Fatalf("list: %d %q", code, out)
	}
	if out, code := captureStdout(t, func() int { return blockCmd("unblock", who) }); code != 0 {
		t.Fatalf("unblock: %d %q", code, out)
	}
	waitFor("the unblock applies", func() bool { return check("POST", "/chat/cancel", "alice") == 200 })
	if code := blockCmd("unblock", who); code == 0 {
		t.Fatal("unblocking someone who is not blocked must say so")
	}
}
