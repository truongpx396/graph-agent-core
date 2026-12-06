package roles

import (
	"reflect"
	"strings"
	"testing"
)

func TestFromReadsBothShapesAServerWrites(t *testing.T) {
	cases := []struct {
		name string
		raw  any
		want []string
	}{
		{"no claim", nil, nil},
		{"not a list", "approver", nil},
		{"a map is not a list", map[string]any{"name": "approver"}, nil},
		{"a list of strings", []any{"approver", "reader"}, []string{"approver", "reader"}},
		{"casdoor's objects", []any{map[string]any{"owner": "ecorp", "name": "approver", "isEnabled": true, "users": []any{"ecorp/a", "ecorp/b"}}}, []string{"approver"}},
		{"an object without an owner or a flag is read by its name", []any{map[string]any{"name": "reader"}}, []string{"reader"}},
		{"a role of another organization is not this tenant's", []any{map[string]any{"owner": "other", "name": "approver"}}, nil},
		{"an owner that is not text is refused", []any{map[string]any{"owner": 7, "name": "approver"}}, nil},
		{"a disabled role is dropped", []any{map[string]any{"owner": "ecorp", "name": "approver", "isEnabled": false}}, nil},
		{"a flag that is not exactly true is dropped", []any{map[string]any{"name": "approver", "isEnabled": "true"}}, nil},
		{"a name that is not text is dropped", []any{map[string]any{"name": 12}, 12, nil, []any{"approver"}}, nil},
		{"repeats are kept once, in order", []any{"b", "a", "b", map[string]any{"name": "a"}}, []string{"b", "a"}},
	}
	for _, c := range cases {
		if got := From(c.raw, "ecorp"); !reflect.DeepEqual(got, c.want) {
			t.Errorf("%s: From = %#v, want %#v", c.name, got, c.want)
		}
	}
}

// A name is compared byte for byte with the operator's list, so anything that is not a plain word is dropped, never cleaned into one.
func TestOnlyAPlainWordIsAName(t *testing.T) {
	for _, bad := range []string{"", " approver", "approver ", "app rover", "-approver", ".approver", "approver\n", "approvér", "аpprover" /* Cyrillic а */, "a/b", "a,b", strings.Repeat("a", MaxNameBytes+1)} {
		if got := From([]any{bad}, "t"); got != nil {
			t.Errorf("%q must be dropped, got %v", bad, got)
		}
	}
	for _, good := range []string{"a", "mail-approver", "mail.approver", "team:mail_approver", "A1", strings.Repeat("a", MaxNameBytes)} {
		if got := From([]any{good}, "t"); len(got) != 1 || got[0] != good {
			t.Errorf("%q must be kept, got %v", good, got)
		}
	}
}

func TestTheListIsBounded(t *testing.T) {
	var raw []any
	for i := 0; i < MaxRoles+10; i++ {
		raw = append(raw, "r"+strings.Repeat("x", i))
	}
	if got := From(raw, "t"); len(got) != MaxRoles {
		t.Fatalf("a list is cut to %d names, got %d", MaxRoles, len(got))
	}
}
