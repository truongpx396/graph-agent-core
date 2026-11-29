package server

import (
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/pem"
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"authlimit/internal/extjwt"
	"authlimit/internal/limiter"
	"authlimit/internal/revoke"
)

// platforms is a bed with two registrations: `acme` (two tenants, two domains, may approve) and `quiet` (the default domain only, may not).
type platforms struct {
	*bed
	key *rsa.PrivateKey
}

func newPlatforms(t *testing.T) *platforms {
	t.Helper()
	b := &platforms{bed: newBed(t)}
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	b.key = key
	der, err := x509.MarshalPKIXPublicKey(&key.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	registry := `{"platforms":[
		{"name":"acme","public_key_file":"k.pem","tenants":["north","south"],"domains":["support","sales"],"per_minute":120},
		{"name":"quiet","public_key_file":"k.pem","tenants":["north"],"domains":["ecorp"],"approve":false,"per_minute":5}]}`
	for name, data := range map[string][]byte{"k.pem": pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der}), "platforms.json": []byte(registry)} {
		if err := os.WriteFile(filepath.Join(dir, name), data, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if b.srv.Platforms, err = extjwt.LoadRegistry(filepath.Join(dir, "platforms.json")); err != nil {
		t.Fatal(err)
	}
	return b
}

// sign makes a platform's token; `over` replaces or (with nil) removes a claim.
func (b *platforms) sign(t *testing.T, platform string, over map[string]any) string {
	t.Helper()
	claims := jwt.MapClaims{
		"iss": platform, "aud": b.cfg.Audience, "tenant": "north", "sub": "alice", "iat": b.vf.Now - 5, "exp": b.vf.Now + 60,
	}
	for k, v := range over {
		if v == nil {
			delete(claims, k)
		} else {
			claims[k] = v
		}
	}
	raw, err := jwt.NewWithClaims(jwt.SigningMethodRS256, claims).SignedString(b.key)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func domain(values ...string) func(*http.Request) {
	return func(r *http.Request) {
		for _, v := range values {
			r.Header.Add(DomainHeader, v)
		}
	}
}

func TestAPlatformsUserIsServedUnderTheNamesMarkedWithThePlatform(t *testing.T) {
	b := newPlatforms(t)
	rec := b.check("POST", "/chat/stream/queued", b.sign(t, "acme", nil), domain("support"))
	if rec.Code != 200 {
		t.Fatalf("status %d: %s", rec.Code, rec.Body.String())
	}
	mc := jwt.MapClaims{}
	if _, _, err := jwt.NewParser().ParseUnverified(rec.Header().Get(IdentityHeader), mc); err != nil {
		t.Fatal(err)
	}
	if mc["tenant"] != "acme~north" || mc["sub"] != "acme~alice" {
		t.Fatalf("identity names %v / %v", mc["tenant"], mc["sub"])
	}
	if got := b.lim.calls; len(got) != 1 || got[0] != (call{"acme~north", "acme~alice", limiter.Turn}) {
		t.Fatalf("tenant and person buckets: %+v", got)
	}
	if got := b.lim.platforms; len(got) != 1 || got[0] != (platformCall{"acme", limiter.Bucket{Capacity: 120, PerMinute: 120}}) {
		t.Fatalf("platform bucket: %+v", got)
	}
}

func TestWhatAPlatformsRegistrationDoesNotGiveIsRefusedAndCostsNothing(t *testing.T) {
	type req struct{ method, uri string }
	turn := req{"POST", "/chat/stream/queued"}
	resume := req{"POST", "/chat/resume"}
	cases := []struct {
		name     string
		platform string
		claims   map[string]any
		req      req
		domains  []string
		status   int
		reason   string
	}{
		{"a tenant it was not registered for", "acme", map[string]any{"tenant": "ecorp"}, turn, []string{"support"}, 403, "tenant_not_listed"},
		{"a tenant already marked", "acme", map[string]any{"tenant": "acme~north"}, turn, []string{"support"}, 403, "tenant_not_listed"},
		{"a domain it was not given", "acme", nil, turn, []string{"ops"}, 403, "domain_not_listed"},
		{"no domain, which means the default one it was not given", "acme", nil, turn, nil, 403, "domain_not_listed"},
		{"an empty domain", "acme", nil, turn, []string{""}, 403, "domain_not_listed"},
		{"a second domain header the API might not read", "acme", nil, turn, []string{"support", "ops"}, 403, "domain_not_listed"},
		{"a domain it was not given, on a read", "acme", nil, req{"GET", "/chat/sessions"}, []string{"ops"}, 403, "domain_not_listed"},
		{"a route nobody listed", "acme", nil, req{"GET", "/brand-new-endpoint"}, []string{"support"}, 403, "route_not_allowed"},
		{"a path the door cannot read as the API does", "acme", nil, req{"POST", "/chat%2Fresume"}, []string{"support"}, 403, "route_not_allowed"},
		{"an approval with approval off", "quiet", nil, resume, nil, 403, "approval_not_allowed"},
		{"the same with a trailing slash", "quiet", nil, req{"POST", "/chat/resume/"}, nil, 403, "approval_not_allowed"},
		{"the same percent-encoded", "quiet", nil, req{"POST", "/chat/%72esume?x=1"}, nil, 403, "approval_not_allowed"},
		{"an expired token", "acme", map[string]any{"exp": int64(1)}, turn, []string{"support"}, 401, "expired"},
		{"a token that lives too long", "acme", map[string]any{"exp": int64(1_790_000_000 + 600)}, turn, []string{"support"}, 401, "lifetime_too_long"},
		{"no issue time", "acme", map[string]any{"iat": nil}, turn, []string{"support"}, 401, "no_issue_time"},
		{"another audience", "acme", map[string]any{"aud": "https://elsewhere.example"}, turn, []string{"support"}, 401, "bad_audience"},
		{"no person", "acme", map[string]any{"sub": nil}, turn, []string{"support"}, 401, "bad_claims"},
		{"a person id with the separator", "acme", map[string]any{"sub": "quiet~alice"}, turn, []string{"support"}, 401, "bad_claims"},
		{"a person id with a control character", "acme", map[string]any{"sub": "a\nb"}, turn, []string{"support"}, 401, "bad_claims"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			b := newPlatforms(t)
			rec := b.check(c.req.method, c.req.uri, b.sign(t, c.platform, c.claims), domain(c.domains...))
			if rec.Code != c.status || rec.Header().Get(IdentityHeader) != "" {
				t.Fatalf("status %d (want %d), identity %q", rec.Code, c.status, rec.Header().Get(IdentityHeader))
			}
			if b.lim.count() != 0 || len(b.lim.platforms) != 0 || b.rev.checks != 0 {
				t.Error("a refused request must reach neither the revocation list nor a bucket")
			}
			class := "turn"
			if c.req.method == "GET" && c.req.uri == "/chat/sessions" {
				class = "read"
			}
			if b.counted(t, class, "refused", c.reason) != 1 {
				t.Errorf("not counted under %q", c.reason)
			}
		})
	}
}

func TestAPlatformApprovesByDefaultAndOneWithApprovalOffStillCancels(t *testing.T) {
	b := newPlatforms(t)
	if rec := b.check("POST", "/chat/resume", b.sign(t, "acme", nil), domain("support")); rec.Code != 200 || rec.Header().Get(IdentityHeader) == "" {
		t.Fatalf("approval is allowed unless switched off: %d", rec.Code)
	}
	for _, r := range [][2]string{{"POST", "/chat/cancel"}, {"POST", "/chat/stream/queued"}, {"GET", "/chat/sessions/t1/pending_approval"}} {
		if rec := b.check(r[0], r[1], b.sign(t, "quiet", nil)); rec.Code != 200 {
			t.Errorf("%s %s with approval off: %d", r[0], r[1], rec.Code)
		}
	}
}

func TestThePlatformIsLimitedAsAWholeAndAfterThePersonsOwnBuckets(t *testing.T) {
	b := newPlatforms(t)
	b.lim.platformDecision = &limiter.Decision{Allowed: false, RetryAfter: 7 * time.Second}
	rec := b.check("POST", "/chat/stream/queued", b.sign(t, "acme", nil), domain("support"))
	if rec.Code != 429 || rec.Header().Get("Retry-After") != "7" || rec.Header().Get(IdentityHeader) != "" {
		t.Fatalf("status %d retry-after %q", rec.Code, rec.Header().Get("Retry-After"))
	}
	// A person over their own limit is refused before the platform's bucket is touched.
	b = newPlatforms(t)
	b.lim.decision = limiter.Decision{Allowed: false, RetryAfter: time.Second}
	if rec := b.check("POST", "/chat/stream/queued", b.sign(t, "acme", nil), domain("support")); rec.Code != 429 || len(b.lim.platforms) != 0 {
		t.Fatalf("status %d platform calls %+v", rec.Code, b.lim.platforms)
	}
	// Reading and cancelling are never limited, for a platform either.
	b = newPlatforms(t)
	b.lim.decision = limiter.Decision{Allowed: false, RetryAfter: time.Second}
	if rec := b.check("POST", "/chat/cancel", b.sign(t, "acme", nil), domain("support")); rec.Code != 200 || len(b.lim.platforms) != 0 {
		t.Fatalf("cancel: %d %+v", rec.Code, b.lim.platforms)
	}
}

func TestABlockedPlatformUserIsRefusedHoweverNewTheToken(t *testing.T) {
	b := newPlatforms(t)
	b.rev.verdict = revoke.Revoked
	rec := b.check("POST", "/chat/stream/queued", b.sign(t, "acme", nil), domain("support"))
	if rec.Code != 401 || b.lim.count() != 0 || len(b.lim.platforms) != 0 {
		t.Fatalf("status %d", rec.Code)
	}
}

func TestOnlyARegisteredPlatformsKeyMakesItsToken(t *testing.T) {
	b := newPlatforms(t)
	good := b.sign(t, "acme", nil)
	other := newPlatforms(t)
	forged := other.sign(t, "acme", nil) // the same claims, a key that is not registered
	unregistered := b.sign(t, "nobody", nil)
	for name, token := range map[string]string{"another key": forged, "an unregistered name": unregistered} {
		if rec := b.check("POST", "/chat/stream/queued", token, domain("support")); rec.Code != 401 {
			t.Errorf("%s: %d", name, rec.Code)
		}
	}
	// Removing the registration ends the platform's access.
	delete(b.srv.Platforms, "acme")
	if rec := b.check("POST", "/chat/stream/queued", good, domain("support")); rec.Code != 401 {
		t.Errorf("a removed platform: %d", rec.Code)
	}
}

func TestAPlatformsTokenGetsNoIdentityOnTheMCPRoutes(t *testing.T) {
	b := newPlatforms(t)
	rec := b.check("POST", "/ecorp/mcp", b.sign(t, "acme", nil))
	if rec.Code != 200 || rec.Header().Get(IdentityHeader) != "" || b.lim.count() != 0 {
		t.Fatalf("passed through for the MCP gateway to refuse: status %d identity %q", rec.Code, rec.Header().Get(IdentityHeader))
	}
}

func TestASignInTokenThatLooksLikeAPlatformsIsRefusedOnlyOnceAPlatformIsRegistered(t *testing.T) {
	b := newPlatforms(t)
	// The sign-in server's verifier, trusting this test's key, so a token can name any tenant and person.
	now := func() time.Time { return time.Unix(b.vf.Now, 0) }
	b.srv.Verifier = extjwt.NewVerifier(extjwt.Settings{
		Issuer: b.vf.Config.Issuer, Audience: b.vf.Config.Audience, RequiredScope: "api:chat", TenantClaim: "owner", PrincipalClaim: "sub",
		MaxLifetime: time.Hour,
	}, extjwt.StaticKeys{"signin": &b.key.PublicKey}, now)
	signIn := func(owner, sub string) string {
		token := jwt.NewWithClaims(jwt.SigningMethodRS256, jwt.MapClaims{
			"iss": b.vf.Config.Issuer, "aud": b.vf.Config.Audience, "owner": owner, "sub": sub, "scope": "api:chat", "iat": b.vf.Now - 5, "exp": b.vf.Now + 60,
		})
		token.Header["kid"] = "signin"
		raw, err := token.SignedString(b.key)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	status := func(owner, sub string) int { return b.check("POST", "/chat/stream/queued", signIn(owner, sub)).Code }

	if got := status("ecorp", "user-1"); got != 200 {
		t.Fatalf("a person's own token still works beside platforms: %d", got)
	}
	if got := status("acme~north", "user-1"); got != 401 {
		t.Errorf("a marked tenant from the sign-in server could be taken for a platform's: %d", got)
	}
	if got := status("ecorp", "acme~alice"); got != 401 {
		t.Errorf("a marked person likewise: %d", got)
	}
	b.srv.Platforms = nil
	if got := status("acme~north", "user-1"); got != 200 {
		t.Errorf("with no platform registered nothing changes: %d", got)
	}
}
