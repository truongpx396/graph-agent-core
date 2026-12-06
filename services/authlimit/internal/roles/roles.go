// Package roles holds the one thing the service says about what a caller may be allowed to do besides who they are: the names of the roles the
// authorization server gave them, so the API can decide a shared session without asking anyone.
//
// A role name is a label an operator typed into the authorization server, and it ends up in a signed identity the API reads a decision from. So
// it is kept only when it is a short plain word, a role of another organization is dropped, and a disabled one is dropped. Nothing here can make a
// valid token invalid: a token with no roles, or with roles in a shape this does not know, is a token with no roles, which the API reads as "may do
// nothing extra" (fail closed).
package roles

const (
	// MaxRoles bounds the list: the identity is copied into a request header on every request.
	MaxRoles = 32
	// MaxNameBytes bounds one name.
	MaxNameBytes = 64
)

// From reads the value of the roles claim. Casdoor writes a list of role objects (`{"owner": "ecorp", "name": "approver", "isEnabled": true, ...}`,
// read from its source at the tag this repo pins); other authorization servers write a list of strings, so both are understood. `tenant` is the
// token's own tenant: an object that names another owner is not this person's role here. The result is in the token's order, without repeats, and
// at most MaxRoles long.
func From(raw any, tenant string) []string {
	list, ok := raw.([]any)
	if !ok {
		return nil
	}
	var out []string
	seen := map[string]bool{}
	for _, item := range list {
		name := nameOf(item, tenant)
		if name == "" || seen[name] {
			continue
		}
		seen[name] = true
		out = append(out, name)
		if len(out) == MaxRoles {
			break
		}
	}
	return out
}

func nameOf(item any, tenant string) string {
	switch v := item.(type) {
	case string:
		if valid(v) {
			return v
		}
	case map[string]any:
		if owner, present := v["owner"]; present {
			if s, isText := owner.(string); !isText || s != tenant {
				return ""
			}
		}
		if enabled, present := v["isEnabled"]; present && enabled != true {
			return "" // anything but a real `true` is "not enabled": the safe direction
		}
		if name, isText := v["name"].(string); isText && valid(name) {
			return name
		}
	}
	return ""
}

// valid: a letter or digit, then letters, digits and `. _ : -`, at most MaxNameBytes. Plain ASCII on purpose: a name is compared byte for byte
// against the operator's list, and a look-alike letter must never match.
func valid(s string) bool {
	if s == "" || len(s) > MaxNameBytes {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9':
		case i > 0 && (c == '.' || c == '_' || c == ':' || c == '-'):
		default:
			return false
		}
	}
	return true
}
