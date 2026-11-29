// A registered platform's token (specs/026): the platform signs it, with its own key, for one of its own users.
//
// It is a different thing from the authorization server's token and shares no key, issuer or claim rule with it. A token whose `iss`
// names a registration is verified against THAT registration's keys and nothing else, and any other token goes to Verifier. The claim
// names are fixed (`tenant`, `sub`): there is no setting to point them somewhere else.

package extjwt

import (
	"crypto/rsa"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"authlimit/internal/reason"
)

// PlatformMaxLifetime is the longest a platform's token may live. The platform signs one when it needs it, so there is no reason for a
// long one, and a copied token is good for no longer than this.
const PlatformMaxLifetime = 5 * time.Minute

// Claimed returns the registration whose name the token's `iss` claims, or nil. It verifies NOTHING: it only chooses whose keys the
// token must then verify against.
func (r Registry) Claimed(raw string) *Platform {
	if len(r) == 0 || len(raw) > maxTokenBytes {
		return nil
	}
	parts := strings.Split(raw, ".")
	if len(parts) != 3 {
		return nil
	}
	payload, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil {
		return nil
	}
	var claims map[string]any // a map, not a struct: encoding/json matches struct fields without regard to case
	if err := json.Unmarshal(payload, &claims); err != nil {
		return nil
	}
	iss, _ := claims["iss"].(string)
	return r[iss]
}

// VerifyPlatform checks a token against one registration. On success the tenant and person are marked with the platform's name.
func (v *Verifier) VerifyPlatform(raw string, p *Platform) (Claims, reason.Reason) {
	if _, why := v.header(raw); why != reason.None { // RS256 only, refused before any key is used (as for the other tokens)
		return Claims{}, why
	}
	mc, why := parseWithAny(raw, p.keys)
	if why != reason.None {
		return Claims{}, why
	}
	now := v.now()
	if iss, _ := mc["iss"].(string); iss != p.Name {
		return Claims{}, reason.BadIssuer
	}
	if !hasAudience(mc["aud"], v.s.Audience) {
		return Claims{}, reason.BadAudience
	}
	exp, ok := numericDate(mc["exp"])
	if !ok {
		return Claims{}, reason.BadClaims
	}
	if now.After(time.Unix(exp, 0).Add(v.s.Leeway)) {
		return Claims{}, reason.Expired
	}
	if raw, present := mc["nbf"]; present {
		nbf, ok := numericDate(raw)
		if !ok {
			return Claims{}, reason.BadClaims
		}
		if now.Add(v.s.Leeway).Before(time.Unix(nbf, 0)) {
			return Claims{}, reason.NotYetValid
		}
	}
	if _, present := mc["iat"]; !present {
		return Claims{}, reason.NoIssueTime
	}
	iat, ok := numericDate(mc["iat"])
	if !ok {
		return Claims{}, reason.BadClaims
	}
	if now.Add(v.s.Leeway).Before(time.Unix(iat, 0)) {
		return Claims{}, reason.NotYetValid
	}
	if time.Duration(exp-iat)*time.Second > PlatformMaxLifetime {
		return Claims{}, reason.LifetimeTooLong
	}
	tenant, _ := mc["tenant"].(string)
	user, _ := mc["sub"].(string)
	if tenant == "" || !platformUser.MatchString(user) {
		return Claims{}, reason.BadClaims
	}
	if !p.HasTenant(tenant) {
		return Claims{}, reason.TenantNotListed
	}
	return Claims{
		Tenant: p.Name + PlatformSeparator + tenant, Principal: p.Name + PlatformSeparator + user,
		Scopes: []string{v.s.RequiredScope}, IssuedAt: iat, ExpiresAt: exp,
	}, reason.None
}

// parseWithAny verifies the signature with whichever of the registration's keys signed it. Claim checks are the caller's.
func parseWithAny(raw string, keys []*rsa.PublicKey) (jwt.MapClaims, reason.Reason) {
	parser := jwt.NewParser(jwt.WithValidMethods([]string{allowedAlg}), jwt.WithoutClaimsValidation())
	for _, key := range keys {
		mc := jwt.MapClaims{}
		_, err := parser.ParseWithClaims(raw, mc, func(*jwt.Token) (any, error) { return key, nil })
		switch {
		case err == nil:
			return mc, reason.None
		case errors.Is(err, jwt.ErrTokenMalformed):
			return nil, reason.Malformed
		}
	}
	return nil, reason.BadSignature
}
