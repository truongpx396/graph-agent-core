// The platform registry: the systems an operator trusts to say who their own users are (specs/026). One JSON file, read at start.
//
// A registration is a grant of trust, so reading it is strict: a name this file does not know (a typo such as "aprove": false) stops the
// start rather than leaving the default in force, and so does anything else that is not exactly what it looks like.

package extjwt

import (
	"bytes"
	"crypto/rsa"
	"crypto/x509"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

// PlatformSeparator joins a platform's name to its tenant and user ids ("acme~north"). No name, tenant or user of a platform may contain
// it, and the server refuses a sign-in token whose tenant or person does, so a marked id can never equal anyone else's. It survives every
// place an id goes: a Redis key, an object key, a header, an unquoted word in a shell (it only expands at the start of one).
const PlatformSeparator = "~"

const (
	maxPlatformKeys   = 3 // the current key, the next one, and one to spare: what a rotation without a gap needs
	minPlatformKeyLen = 2048
	maxPerMinute      = 10000 // the largest bucket the limiter takes
)

var (
	platformName = regexp.MustCompile(`^[a-z][a-z0-9-]{0,31}$`)
	// A tenant also starts an object-storage key ("<tenant>/<file>") and sits between "|" separators in content hashes, so neither of
	// those is allowed in one.
	platformTenant = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)
	platformUser   = regexp.MustCompile(`^[A-Za-z0-9._@:|=+-]{1,128}$`)
	platformDomain = regexp.MustCompile(`^[a-z][a-z0-9_-]{0,31}$`)
)

// Platform is one registration.
type Platform struct {
	Name string
	// Approve is whether this platform may answer an approval for its user. It is on unless the registration switches it off.
	Approve bool
	// PerMinute bounds the platform as a whole, on top of the tenant's and the person's buckets.
	PerMinute int
	tenants   map[string]bool
	domains   map[string]bool
	keys      []*rsa.PublicKey
}

// HasTenant reports whether the registration lists the tenant, as the platform itself spells it (unmarked).
func (p *Platform) HasTenant(tenant string) bool { return p.tenants[tenant] }

// HasDomain reports whether the registration lists the domain.
func (p *Platform) HasDomain(domain string) bool { return p.domains[domain] }

// Tenants and Domains are the registration's lists, sorted, for the start-up log.
func (p *Platform) Tenants() []string { return sorted(p.tenants) }

// Domains is the registered domains, sorted.
func (p *Platform) Domains() []string { return sorted(p.domains) }

func sorted(set map[string]bool) []string {
	out := make([]string, 0, len(set))
	for k := range set {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// Registry is the registrations by name. A nil or empty one means no platform is trusted.
type Registry map[string]*Platform

type registryFile struct {
	Platforms []struct {
		Name          string   `json:"name"`
		PublicKeyFile string   `json:"public_key_file"`
		Tenants       []string `json:"tenants"`
		Domains       []string `json:"domains"`
		Approve       *bool    `json:"approve"`
		PerMinute     int      `json:"per_minute"`
	} `json:"platforms"`
}

// LoadRegistry reads the registrations. A key file's path is relative to the registry file's directory.
func LoadRegistry(path string) (Registry, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("platforms: %w", err)
	}
	var f registryFile
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&f); err != nil {
		return nil, fmt.Errorf("platforms: %w", err)
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("platforms: the file holds more than one JSON document")
	}
	out := Registry{}
	for i, r := range f.Platforms {
		if !platformName.MatchString(r.Name) {
			return nil, fmt.Errorf("platforms: entry %d: a name is a lower-case letter then up to 31 of a-z, 0-9 and -", i)
		}
		fail := func(problem string) (Registry, error) { return nil, fmt.Errorf("platforms: %s: %s", r.Name, problem) }
		if _, dup := out[r.Name]; dup {
			return fail("registered twice")
		}
		p := &Platform{Name: r.Name, Approve: r.Approve == nil || *r.Approve, PerMinute: r.PerMinute, tenants: map[string]bool{}, domains: map[string]bool{}}
		if p.PerMinute < 1 || p.PerMinute > maxPerMinute {
			return fail(fmt.Sprintf("per_minute must be between 1 and %d", maxPerMinute))
		}
		for _, t := range r.Tenants {
			if !platformTenant.MatchString(t) {
				return fail("a tenant is a letter or digit then up to 63 of letters, digits, . _ - (no wildcard)")
			}
			p.tenants[t] = true
		}
		for _, d := range r.Domains {
			if !platformDomain.MatchString(d) {
				return fail("a domain is a lower-case letter then up to 31 of a-z, 0-9, _ and -")
			}
			p.domains[d] = true
		}
		if len(p.tenants) == 0 || len(p.domains) == 0 {
			return fail("needs at least one tenant and one domain")
		}
		if r.PublicKeyFile == "" {
			return fail("public_key_file is required")
		}
		keyPath := r.PublicKeyFile
		if !filepath.IsAbs(keyPath) {
			keyPath = filepath.Join(filepath.Dir(path), keyPath)
		}
		keys, err := loadPublicKeys(keyPath)
		if err != nil {
			return fail(err.Error())
		}
		p.keys = keys
		out[p.Name] = p
	}
	return out, nil
}

// loadPublicKeys reads one or more PEM public keys. More than one is how a platform replaces its key with no gap: add the new one,
// restart, let the platform switch, remove the old one.
func loadPublicKeys(path string) ([]*rsa.PublicKey, error) {
	rest, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var keys []*rsa.PublicKey
	for len(bytes.TrimSpace(rest)) > 0 {
		var block *pem.Block
		block, rest = pem.Decode(rest)
		if block == nil {
			return nil, errors.New("the key file holds something that is not a PEM block")
		}
		if strings.Contains(block.Type, "PRIVATE") {
			return nil, errors.New("the key file holds a PRIVATE key: the platform keeps that, and sends only the public one")
		}
		var parsed any
		switch block.Type {
		case "PUBLIC KEY":
			parsed, err = x509.ParsePKIXPublicKey(block.Bytes)
		case "RSA PUBLIC KEY":
			parsed, err = x509.ParsePKCS1PublicKey(block.Bytes)
		default:
			return nil, errors.New("a key file holds PEM \"PUBLIC KEY\" blocks only")
		}
		if err != nil {
			return nil, errors.New("the key file holds a key that cannot be read")
		}
		key, ok := parsed.(*rsa.PublicKey)
		if !ok || key.N.BitLen() < minPlatformKeyLen {
			return nil, fmt.Errorf("a key must be RSA of at least %d bits", minPlatformKeyLen)
		}
		keys = append(keys, key)
	}
	if len(keys) == 0 || len(keys) > maxPlatformKeys {
		return nil, fmt.Errorf("a key file holds 1 to %d public keys", maxPlatformKeys)
	}
	return keys, nil
}
