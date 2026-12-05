// Package person holds the one thing the service says about a caller besides who they are: a display name, so the text a person reads
// ("escalated by Priya") does not have to show a user id.
//
// The name is free text somebody typed into their profile, and it ends up in a Slack channel. It is never a credential and never the
// key to anything (the tenant and `sub` are), so a name that is missing, empty or unusable is not a reason to refuse a request: it is
// left out and the API falls back to the id.
package person

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// MaxNameRunes is Casdoor's own limit for a display name (varchar(100)); a longer one is cut, not refused.
const MaxNameRunes = 100

// Name returns `s` as one line of plain text, or "" when nothing usable is left. Every kind of whitespace (a newline would let a name
// start a second line in a message) becomes one space, and control and invisible format characters (a right-to-left override, a
// zero-width joiner) are dropped, so a name cannot be made to read as something else than what it is. Invalid UTF-8 is "" rather than guessed at.
func Name(s string) string {
	if !utf8.ValidString(s) {
		return ""
	}
	out := make([]rune, 0, min(len(s), MaxNameRunes*2))
	pendingSpace := false
	for _, r := range s {
		switch {
		case unicode.IsSpace(r):
			pendingSpace = len(out) > 0
		case unicode.IsControl(r), unicode.Is(unicode.Cf, r):
			// dropped
		default:
			if pendingSpace {
				out = append(out, ' ')
				pendingSpace = false
			}
			out = append(out, r)
		}
	}
	if len(out) > MaxNameRunes {
		out = out[:MaxNameRunes]
	}
	return strings.TrimSpace(string(out))
}
