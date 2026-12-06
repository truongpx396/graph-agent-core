package extjwt

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"authlimit/internal/reason"
)

// vectorsDir is the shared vectors directory at the repository root (this package is services/authlimit/internal/extjwt).
var vectorsDir = filepath.Join("..", "..", "..", "..", "testdata", "auth-vectors")

type expectation struct {
	Result    string `json:"result"`
	Reason    string `json:"reason"`
	Tenant    string `json:"tenant"`
	Principal string `json:"principal"`
}

type vectorFile struct {
	Now    int64 `json:"now"`
	Config struct {
		Issuer         string `json:"issuer"`
		Audience       string `json:"audience"`
		RequiredScope  string `json:"required_scope"`
		TenantClaim    string `json:"tenant_claim"`
		PrincipalClaim string `json:"principal_claim"`
		LeewaySeconds  int    `json:"leeway_seconds"`
		MaxLifetime    int    `json:"max_token_lifetime_seconds"`
	} `json:"config"`
	Vectors []struct {
		Name   string `json:"name"`
		Token  string `json:"token"`
		Expect struct {
			Chat     expectation `json:"chat"`
			Identify expectation `json:"identify"`
			MCP      expectation `json:"mcp"`
		} `json:"expect"`
	} `json:"vectors"`
}

func loadVectors(t testing.TB) (vectorFile, StaticKeys) {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(vectorsDir, "vectors.json"))
	if err != nil {
		t.Fatalf("the shared vectors are missing (scripts/tools/gen_auth_vectors.py): %v", err)
	}
	var f vectorFile
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	jwks, err := os.ReadFile(filepath.Join(vectorsDir, "jwks.json"))
	if err != nil {
		t.Fatal(err)
	}
	keys, err := ParseJWKS(jwks)
	if err != nil {
		t.Fatal(err)
	}
	return f, StaticKeys(keys)
}

func settingsFor(f vectorFile) Settings {
	return Settings{
		Issuer: f.Config.Issuer, Audience: f.Config.Audience, RequiredScope: f.Config.RequiredScope,
		TenantClaim: f.Config.TenantClaim, PrincipalClaim: f.Config.PrincipalClaim,
		MaxLifetime: time.Duration(f.Config.MaxLifetime) * time.Second, Leeway: time.Duration(f.Config.LeewaySeconds) * time.Second,
	}
}

func verifierFor(f vectorFile, keys KeySource) *Verifier {
	return NewVerifier(settingsFor(f), keys, func() time.Time { return time.Unix(f.Now, 0) })
}

func check(t *testing.T, name, profile string, got Claims, why reason.Reason, want expectation) {
	t.Helper()
	if want.Result == "valid" {
		if why != reason.None {
			t.Errorf("%s [%s]: refused (%s), the vector says valid", name, profile, why)
			return
		}
		if got.Tenant != want.Tenant || got.Principal != want.Principal {
			t.Errorf("%s [%s]: identity = %s/%s, want %s/%s", name, profile, got.Tenant, got.Principal, want.Tenant, want.Principal)
		}
		return
	}
	if string(why) != want.Reason {
		t.Errorf("%s [%s]: reason = %q, want %q", name, profile, why, want.Reason)
	}
	if got.Tenant != "" || got.Principal != "" || got.Scopes != nil {
		t.Errorf("%s [%s]: a refused token must yield no claims, got %+v", name, profile, got)
	}
}

func TestEverySharedVector(t *testing.T) {
	f, keys := loadVectors(t)
	if len(f.Vectors) < 25 {
		t.Fatalf("only %d vectors; the spec asks for at least 25 covering every refusal reason", len(f.Vectors))
	}
	v := verifierFor(f, keys)
	for _, vec := range f.Vectors {
		got, why := v.Verify(context.Background(), vec.Token, Chat)
		check(t, vec.Name, "chat", got, why, vec.Expect.Chat)
		got, why = v.Verify(context.Background(), vec.Token, Identify)
		check(t, vec.Name, "identify", got, why, vec.Expect.Identify)
	}
}

func TestLimitOnlyModeNeverRefusesWhatTheMCPGatewayAccepts(t *testing.T) {
	// The bypass rule (testdata/auth-vectors/README.md): a token the MCP gateway accepts that limit-only mode refuses would pass
	// through un-metered. The generator enforces it on write; this re-checks the verifier against the vectors it actually ships.
	f, keys := loadVectors(t)
	v := verifierFor(f, keys)
	checked := 0
	for _, vec := range f.Vectors {
		if vec.Expect.MCP.Result != "valid" {
			continue
		}
		checked++
		if _, why := v.Verify(context.Background(), vec.Token, Identify); why != reason.None {
			t.Errorf("%s: the MCP gateway accepts it but limit-only mode refuses it (%s)", vec.Name, why)
		}
	}
	if checked == 0 {
		t.Fatal("no vector exercises the rule")
	}
}

func TestEveryRefusalReasonIsCoveredByAVector(t *testing.T) {
	// The spec asks the vectors to cover every refusal reason of FR-002. The reasons that need no token to produce (missing, and the
	// availability ones) are not token vectors.
	f, _ := loadVectors(t)
	seen := map[string]bool{}
	for _, vec := range f.Vectors {
		seen[vec.Expect.Chat.Reason] = true
	}
	for _, r := range []reason.Reason{
		reason.Malformed, reason.BadAlgorithm, reason.BadSignature, reason.BadIssuer, reason.BadAudience, reason.Expired,
		reason.NotYetValid, reason.NoIssueTime, reason.LifetimeTooLong, reason.BadClaims, reason.BadScope,
	} {
		if !seen[string(r)] {
			t.Errorf("no vector produces the reason %q", r)
		}
	}
}

func TestEmptyAndOversizedInput(t *testing.T) {
	f, keys := loadVectors(t)
	v := verifierFor(f, keys)
	if _, why := v.Verify(context.Background(), "", Chat); why != reason.MissingToken {
		t.Errorf("empty = %s", why)
	}
	if _, why := v.Verify(context.Background(), strings.Repeat("a", maxTokenBytes+1), Chat); why != reason.Malformed {
		t.Errorf("oversized = %s", why)
	}
}

type keySourceFunc func(ctx context.Context, kid string) (*rsa.PublicKey, error)

func (f keySourceFunc) Key(ctx context.Context, kid string) (*rsa.PublicKey, error) {
	return f(ctx, kid)
}

func TestKeySourceFailuresAreAvailabilityNotAnAnswerAboutTheToken(t *testing.T) {
	f, _ := loadVectors(t)
	var token string
	for _, vec := range f.Vectors {
		if vec.Name == "valid_chat" {
			token = vec.Token
		}
	}
	if token == "" {
		t.Fatal("no valid_chat vector")
	}
	for _, err := range []error{ErrKeysUnavailable, errors.New("connection refused")} {
		src := keySourceFunc(func(context.Context, string) (*rsa.PublicKey, error) { return nil, err })
		if _, why := verifierFor(f, src).Verify(context.Background(), token, Chat); why != reason.KeysUnavailable {
			t.Errorf("key source error %q gave %s, want keys_unavailable (the token must not be blamed)", err, why)
		}
	}
}

func TestAnEmptyKidNeverReachesTheKeySource(t *testing.T) {
	// Asking the cache for an empty id would cost a (rate-limited) forced refresh per such token.
	f, _ := loadVectors(t)
	var token string
	for _, vec := range f.Vectors {
		if vec.Name == "no_kid" {
			token = vec.Token
		}
	}
	called := false
	src := keySourceFunc(func(context.Context, string) (*rsa.PublicKey, error) { called = true; return nil, ErrUnknownKey })
	if _, why := verifierFor(f, src).Verify(context.Background(), token, Chat); why != reason.BadSignature || called {
		t.Fatalf("reason %s, key source called %v", why, called)
	}
}

// Fuzzing: the verifier must never panic, and a valid result must always carry a tenant and a person. Run longer with
// `go test -fuzz=FuzzVerify ./internal/extjwt`; a plain `go test` runs the seeds.
func FuzzVerify(f *testing.F) {
	vf, keys := loadVectors(f)
	v := verifierFor(vf, keys)
	for _, vec := range vf.Vectors {
		f.Add(vec.Token)
	}
	for _, s := range []string{"", ".", "..", "a.b.c", "e30.e30.e30", "eyJhbGciOiJSUzI1NiIsImtpZCI6ImsxIn0.e30.AA", "\x00\x00\x00"} {
		f.Add(s)
	}
	f.Fuzz(func(t *testing.T, token string) {
		for _, p := range []Profile{Chat, Identify} {
			claims, why := v.Verify(context.Background(), token, p)
			if why == reason.None && (claims.Tenant == "" || claims.Principal == "") {
				t.Fatalf("a valid result with an empty identity: %+v", claims)
			}
			if why != reason.None && (claims.Tenant != "" || claims.Principal != "") {
				t.Fatalf("a refusal that leaked claims: %+v", claims)
			}
		}
	})
}

// signedWith builds a validly signed token with arbitrary claims, so claim handling (not just the signature check) is exercised.
func signedWith(t *testing.T, key *rsa.PrivateKey, claims map[string]any) string {
	t.Helper()
	tok := jwt.NewWithClaims(jwt.SigningMethodRS256, jwt.MapClaims(claims))
	tok.Header["kid"] = "k1"
	s, err := tok.SignedString(key)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// A claim of every JSON type in every claim position must be a refusal or a correct acceptance, never a panic (the scope-parser failure in
// spec 017 was exactly this: a number where text was expected).
func TestEveryClaimOfEveryTypeIsHandled(t *testing.T) {
	f, _ := loadVectors(t)
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	v := verifierFor(f, StaticKeys{"k1": &key.PublicKey})
	base := func() map[string]any {
		return map[string]any{"iss": f.Config.Issuer, "aud": []any{f.Config.Audience}, "sub": "u", "owner": "t", "scope": f.Config.RequiredScope,
			"iat": f.Now - 60, "nbf": f.Now - 60, "exp": f.Now + 3000}
	}
	if _, why := v.Verify(context.Background(), signedWith(t, key, base()), Chat); why != reason.None {
		t.Fatalf("the control token must be valid, got %s", why)
	}
	values := []any{nil, true, 0, 1.5, -1, 1e300, "x", "", []any{}, []any{1, "a"}, map[string]any{"a": 1}}
	for _, name := range []string{"iss", "aud", "exp", "nbf", "iat", "sub", "owner", "scope"} {
		for _, val := range values {
			claims := base()
			claims[name] = val
			token := signedWith(t, key, claims)
			for _, p := range []Profile{Chat, Identify} {
				got, why := v.Verify(context.Background(), token, p) // the assertion is that this returns
				if why == reason.None && (got.Tenant == "" || got.Principal == "") {
					t.Errorf("claim %s=%v: valid with an empty identity", name, val)
				}
			}
		}
	}
	// The specific shapes that must be refused.
	for name, val := range map[string]any{"owner": float64(123), "sub": float64(123), "scope": float64(5), "exp": "tomorrow", "iat": "now", "aud": float64(1)} {
		claims := base()
		claims[name] = val
		if _, why := v.Verify(context.Background(), signedWith(t, key, claims), Chat); why == reason.None {
			t.Errorf("%s=%v must be refused", name, val)
		}
	}
}

// The person's display name rides on the token as a standard OIDC claim and is text for a human to read: it is cleaned, it falls back from
// `name` to `preferred_username`, and nothing about it can make a valid token invalid (or an invalid one valid).
func TestTheDisplayNameIsReadCleanedAndNeverDecidesValidity(t *testing.T) {
	f, _ := loadVectors(t)
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	v := verifierFor(f, StaticKeys{"k1": &key.PublicKey})
	with := func(extra map[string]any) Claims {
		t.Helper()
		claims := map[string]any{"iss": f.Config.Issuer, "aud": []any{f.Config.Audience}, "sub": "u-1", "owner": "t", "scope": f.Config.RequiredScope,
			"iat": f.Now - 60, "nbf": f.Now - 60, "exp": f.Now + 3000}
		for k, val := range extra {
			claims[k] = val
		}
		got, why := v.Verify(context.Background(), signedWith(t, key, claims), Chat)
		if why != reason.None {
			t.Fatalf("a token that differs only in its name claims must stay valid, got %s", why)
		}
		return got
	}
	cases := []struct {
		name  string
		extra map[string]any
		want  string
	}{
		{"no name claim at all", nil, ""},
		{"name", map[string]any{"name": "Priya Natarajan"}, "Priya Natarajan"},
		{"name wins over the user name", map[string]any{"name": "Priya N.", "preferred_username": "priya"}, "Priya N."},
		{"displayName (a JWT-Custom token) wins over the user name in `name`", map[string]any{"displayName": "Priya Natarajan", "name": "priya"}, "Priya Natarajan"},
		{"the user name when a JWT-Custom token has no display name", map[string]any{"displayName": "", "name": "priya"}, "priya"},
		{"the user name when the display name is empty", map[string]any{"name": "", "preferred_username": "priya"}, "priya"},
		{"the user name when the display name is only invisible characters", map[string]any{"name": "\u200b\u202e", "preferred_username": "priya"}, "priya"},
		{"a name that is not text is skipped", map[string]any{"name": 12345, "preferred_username": "priya"}, "priya"},
		{"a name that is a list is skipped", map[string]any{"name": []any{"a"}}, ""},
		{"a newline cannot start a second line", map[string]any{"name": "Priya\nApproved by the CEO"}, "Priya Approved by the CEO"},
		{"a bidi override is dropped", map[string]any{"name": "Pri\u202eya"}, "Priya"},
		{"a long name is cut", map[string]any{"name": strings.Repeat("a", 500)}, strings.Repeat("a", 100)},
	}
	for _, c := range cases {
		if got := with(c.extra); got.Name != c.want {
			t.Errorf("%s: Name = %q, want %q", c.name, got.Name, c.want)
		}
	}
	// It is read in the limit-only profile too (one parse, one rule), and it never turns into the person's identity.
	got := with(map[string]any{"name": "Priya"})
	if got.Principal != "u-1" || got.Tenant != "t" {
		t.Fatalf("the name must not touch who the caller is: %+v", got)
	}
}

// The roles ride on the token under the claim the operator named. Casdoor writes role objects, others write strings; either way only plain,
// enabled, this-tenant names survive, and no roles claim (or a shape this does not know) is a valid token with no roles, never a refusal.
func TestTheRolesOnATokenAreReadAndNeverDecideValidity(t *testing.T) {
	f, _ := loadVectors(t)
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	s := settingsFor(f)
	s.RolesClaim = "roles"
	v := NewVerifier(s, StaticKeys{"k1": &key.PublicKey}, func() time.Time { return time.Unix(f.Now, 0) })
	with := func(profile Profile, extra map[string]any) Claims {
		t.Helper()
		claims := map[string]any{"iss": f.Config.Issuer, "aud": []any{f.Config.Audience}, "sub": "u-1", "owner": "t", "scope": f.Config.RequiredScope,
			"iat": f.Now - 60, "nbf": f.Now - 60, "exp": f.Now + 3000}
		for k, val := range extra {
			claims[k] = val
		}
		got, why := v.Verify(context.Background(), signedWith(t, key, claims), profile)
		if why != reason.None {
			t.Fatalf("a token that differs only in its roles must stay valid, got %s", why)
		}
		return got
	}
	obj := func(owner, name string, enabled bool) map[string]any {
		return map[string]any{"owner": owner, "name": name, "isEnabled": enabled, "users": []any{"t/a", "t/b"}}
	}
	cases := []struct {
		name  string
		extra map[string]any
		want  []string
	}{
		{"no roles claim", nil, nil},
		{"casdoor's objects", map[string]any{"roles": []any{obj("t", "approver", true), obj("t", "reader", true)}}, []string{"approver", "reader"}},
		{"a list of strings", map[string]any{"roles": []any{"approver"}}, []string{"approver"}},
		{"another organization's role", map[string]any{"roles": []any{obj("other", "approver", true)}}, nil},
		{"a disabled role", map[string]any{"roles": []any{obj("t", "approver", false)}}, nil},
		{"a claim that is not a list", map[string]any{"roles": "approver"}, nil},
		{"a claim of another name is not the roles claim", map[string]any{"groups": []any{"approver"}}, nil},
		{"a name that is not a plain word", map[string]any{"roles": []any{"app rover", "a,b"}}, nil},
	}
	for _, c := range cases {
		for _, profile := range []Profile{Chat, Identify} { // read in the limit-only profile too: one parse, one rule
			if got := with(profile, c.extra); !reflect.DeepEqual(got.Roles, c.want) {
				t.Errorf("%s [%v]: Roles = %#v, want %#v", c.name, profile, got.Roles, c.want)
			}
		}
	}
	// With no claim named, nothing is read, whatever the token carries.
	off := NewVerifier(settingsFor(f), StaticKeys{"k1": &key.PublicKey}, func() time.Time { return time.Unix(f.Now, 0) })
	claims := map[string]any{"iss": f.Config.Issuer, "aud": []any{f.Config.Audience}, "sub": "u-1", "owner": "t", "scope": f.Config.RequiredScope,
		"iat": f.Now - 60, "nbf": f.Now - 60, "exp": f.Now + 3000, "roles": []any{"approver"}}
	if got, why := off.Verify(context.Background(), signedWith(t, key, claims), Chat); why != reason.None || got.Roles != nil {
		t.Fatalf("with no roles claim configured the roles must not be read: %+v (%s)", got, why)
	}
	// And they never touch who the caller is.
	if got := with(Chat, map[string]any{"roles": []any{"approver"}}); got.Principal != "u-1" || got.Tenant != "t" {
		t.Fatalf("a role must not touch who the caller is: %+v", got)
	}
}
