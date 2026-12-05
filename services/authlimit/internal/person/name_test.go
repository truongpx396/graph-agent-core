package person

import (
	"strings"
	"testing"
	"unicode/utf8"
)

func TestNameKeepsAnOrdinaryNameAsItIs(t *testing.T) {
	for _, in := range []string{"Priya", "Priya Natarajan", "Nguyễn Văn A", "田中 太郎", "O'Brien-Smith Jr.", "alice@example.com"} {
		if got := Name(in); got != in {
			t.Errorf("Name(%q) = %q, want it unchanged", in, got)
		}
	}
}

func TestNameIsOneLine(t *testing.T) {
	cases := map[string]string{
		"Priya\nApproved by the CEO": "Priya Approved by the CEO", // a newline must not start a second line of a notice
		"a\r\nb":                     "a b",
		"a\tb":                       "a b",
		"  padded  ":                 "padded",
		"a   b":                      "a b",
		"a b":                        "a b", // line separator
		"a b":                        "a b", // no-break space
		"\n\n":                       "",
		"":                           "",
	}
	for in, want := range cases {
		if got := Name(in); got != want {
			t.Errorf("Name(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestNameDropsWhatCouldMakeItReadAsSomethingElse(t *testing.T) {
	cases := map[string]string{
		"Pri\u202eya":       "Priya", // right-to-left override
		"Pri\u200bya":       "Priya", // zero-width space
		"Pri\u200dya":       "Priya", // zero-width joiner
		"Pri\x00ya":         "Priya",
		"Pri\x1bya":         "Priya",
		"\u2066Priya\u2069": "Priya", // isolates
	}
	for in, want := range cases {
		if got := Name(in); got != want {
			t.Errorf("Name(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestNameIsCutAtTheLimitNotRefused(t *testing.T) {
	got := Name(strings.Repeat("é", MaxNameRunes+50))
	if n := utf8.RuneCountInString(got); n != MaxNameRunes {
		t.Fatalf("%d runes, want %d", n, MaxNameRunes)
	}
	if !utf8.ValidString(got) {
		t.Fatal("cutting split a character")
	}
	if got := Name(strings.Repeat("a", MaxNameRunes-1) + " b"); strings.HasSuffix(got, " ") {
		t.Fatalf("a cut must not leave a trailing space: %q", got)
	}
}

func TestInvalidUTF8IsNotGuessedAt(t *testing.T) {
	if got := Name(string([]byte{'a', 0xff, 'b'})); got != "" {
		t.Fatalf("Name = %q, want empty", got)
	}
}
