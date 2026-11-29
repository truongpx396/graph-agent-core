package extjwt

import (
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"authlimit/internal/reason"
)

func b64url(s string) string { return base64.RawURLEncoding.EncodeToString([]byte(s)) }

func rsaKey(t *testing.T, bits int) *rsa.PrivateKey {
	t.Helper()
	k, err := rsa.GenerateKey(rand.Reader, bits)
	if err != nil {
		t.Fatal(err)
	}
	return k
}

func publicPEM(t *testing.T, k *rsa.PrivateKey) string {
	t.Helper()
	der, err := x509.MarshalPKIXPublicKey(&k.PublicKey)
	if err != nil {
		t.Fatal(err)
	}
	return string(pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: der}))
}

func load(t *testing.T, registry, keyFile string) (Registry, error) {
	t.Helper()
	dir := t.TempDir()
	for name, data := range map[string]string{"platforms.json": registry, "k.pem": keyFile} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(data), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return LoadRegistry(filepath.Join(dir, "platforms.json"))
}

const entry = `{"name":"acme","public_key_file":"k.pem","tenants":["north"],"domains":["support"],"per_minute":60}`

func TestApprovalIsOnUnlessTheRegistrationSwitchesItOff(t *testing.T) {
	key := publicPEM(t, rsaKey(t, 2048))
	for registration, want := range map[string]bool{
		entry: true,
		strings.Replace(entry, `"per_minute"`, `"approve":true,"per_minute"`, 1):  true,
		strings.Replace(entry, `"per_minute"`, `"approve":false,"per_minute"`, 1): false,
	} {
		r, err := load(t, `{"platforms":[`+registration+`]}`, key)
		if err != nil {
			t.Fatal(err)
		}
		if r["acme"].Approve != want {
			t.Errorf("%s: approve %v", registration, r["acme"].Approve)
		}
	}
}

func TestARegistrationThatIsNotExactlyWhatItLooksLikeStopsTheStart(t *testing.T) {
	small := rsaKey(t, 1024)
	key := rsaKey(t, 2048)
	good := publicPEM(t, key)
	private := string(pem.EncodeToMemory(&pem.Block{Type: "RSA PRIVATE KEY", Bytes: x509.MarshalPKCS1PrivateKey(key)}))
	with := func(old, new string) string { return `{"platforms":[` + strings.Replace(entry, old, new, 1) + `]}` }
	one := `{"platforms":[` + entry + `]}`
	cases := map[string]struct{ registry, key string }{
		"a misspelled switch":          {with(`"per_minute"`, `"aprove":false,"per_minute"`), good},
		"a wildcard tenant":            {with(`["north"]`, `["*"]`), good},
		"a tenant with the separator":  {with(`["north"]`, `["other~north"]`), good},
		"a tenant with a path":         {with(`["north"]`, `["a/b"]`), good},
		"no tenant":                    {with(`["north"]`, `[]`), good},
		"no domain":                    {with(`["support"]`, `[]`), good},
		"no limit":                     {with(`,"per_minute":60`, ``), good},
		"a name with the separator":    {with(`"acme"`, `"ac~me"`), good},
		"a name that could be a URL":   {with(`"acme"`, `"https://auth.example"`), good},
		"the same name twice":          {`{"platforms":[` + entry + `,` + entry + `]}`, good},
		"a second document":            {one + one, good},
		"no key file":                  {with(`"public_key_file":"k.pem",`, ``), good},
		"a key file that is not there": {with(`k.pem`, `missing.pem`), good},
		"a private key":                {one, private},
		"a short key":                  {one, publicPEM(t, small)},
		"not PEM":                      {one, "ssh-rsa AAAA"},
		"text after the key":           {one, good + "and more"},
		"an empty key file":            {one, ""},
		"too many keys":                {one, strings.Repeat(good, maxPlatformKeys+1)},
	}
	for name, c := range cases {
		if r, err := load(t, c.registry, c.key); err == nil {
			t.Errorf("%s was accepted: %+v", name, r)
		}
	}
}

func TestAKeyIsReplacedWithNoGapByListingBothForAWhile(t *testing.T) {
	old, next, other := rsaKey(t, 2048), rsaKey(t, 2048), rsaKey(t, 2048)
	r, err := load(t, `{"platforms":[`+entry+`]}`, publicPEM(t, old)+publicPEM(t, next))
	if err != nil {
		t.Fatal(err)
	}
	now := time.Unix(1_790_000_000, 0)
	v := NewVerifier(Settings{Audience: "https://api.example", RequiredScope: "api:chat"}, nil, func() time.Time { return now })
	for name, c := range map[string]struct {
		key  *rsa.PrivateKey
		want reason.Reason
	}{"the old key": {old, reason.None}, "the new key": {next, reason.None}, "any other key": {other, reason.BadSignature}} {
		raw, err := jwt.NewWithClaims(jwt.SigningMethodRS256, jwt.MapClaims{
			"iss": "acme", "aud": "https://api.example", "tenant": "north", "sub": "alice", "iat": now.Unix(), "exp": now.Unix() + 60,
		}).SignedString(c.key)
		if err != nil {
			t.Fatal(err)
		}
		p := r.Claimed(raw)
		if p == nil {
			t.Fatal("the token names a registration")
		}
		claims, why := v.VerifyPlatform(raw, p)
		if why != c.want {
			t.Errorf("%s: %q, want %q", name, why, c.want)
		}
		if why == reason.None && (claims.Tenant != "acme~north" || claims.Principal != "acme~alice" || len(claims.Scopes) != 1) {
			t.Errorf("%s: %+v", name, claims)
		}
	}
}

func TestOnlyTheExactIssuerClaimPicksARegistration(t *testing.T) {
	r, err := load(t, `{"platforms":[`+entry+`]}`, publicPEM(t, rsaKey(t, 2048)))
	if err != nil {
		t.Fatal(err)
	}
	token := func(payload string) string { return "e30." + b64url(payload) + ".sig" }
	if r.Claimed(token(`{"iss":"acme"}`)) == nil {
		t.Error("the registered name")
	}
	for _, payload := range []string{`{"ISS":"acme"}`, `{"iss":"Acme"}`, `{"iss":["acme"]}`, `{}`, `not json`} {
		if r.Claimed(token(payload)) != nil {
			t.Errorf("%s chose a registration", payload)
		}
	}
	if Registry(nil).Claimed(token(`{"iss":"acme"}`)) != nil {
		t.Error("with nothing registered, nothing is claimed")
	}
}

// The shared vectors (testdata/auth-vectors/platform.json): the Python side runs the same tokens and must refuse every one of them.
func TestEveryPlatformVector(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "..", "testdata", "auth-vectors", "platform.json"))
	if err != nil {
		t.Fatal(err)
	}
	var f struct {
		Now          int64           `json:"now"`
		Audience     string          `json:"audience"`
		Leeway       int             `json:"leeway_seconds"`
		Registration json.RawMessage `json:"registration"`
		PublicKey    string          `json:"public_key"`
		Vectors      []struct {
			Name, Token string
			Expect      struct{ Result, Reason, Tenant, Principal string }
		} `json:"vectors"`
	}
	if err := json.Unmarshal(raw, &f); err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	for name, data := range map[string]string{"platform.pem": f.PublicKey, "platforms.json": `{"platforms":[` + string(f.Registration) + `]}`} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(data), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	registry, err := LoadRegistry(filepath.Join(dir, "platforms.json"))
	if err != nil {
		t.Fatal(err)
	}
	v := NewVerifier(Settings{Audience: f.Audience, RequiredScope: "api:chat", Leeway: time.Duration(f.Leeway) * time.Second},
		nil, func() time.Time { return time.Unix(f.Now, 0) })
	if len(f.Vectors) < 10 {
		t.Fatalf("only %d vectors", len(f.Vectors))
	}
	for _, x := range f.Vectors {
		p := registry.Claimed(x.Token)
		if p == nil {
			t.Errorf("%s: the token names the registration", x.Name)
			continue
		}
		claims, why := v.VerifyPlatform(x.Token, p)
		switch {
		case x.Expect.Result == "valid" && (why != reason.None || claims.Tenant != x.Expect.Tenant || claims.Principal != x.Expect.Principal):
			t.Errorf("%s: %q %+v", x.Name, why, claims)
		case x.Expect.Result == "refused" && why != reason.Reason(x.Expect.Reason):
			t.Errorf("%s: %q, want %q", x.Name, why, x.Expect.Reason)
		}
	}
}
