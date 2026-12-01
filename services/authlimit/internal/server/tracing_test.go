package server

import (
	"fmt"
	"net/http"
	"strings"
	"testing"

	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"

	"authlimit/internal/telemetry"
)

const (
	doorTrace = "0af7651916cd43dd8448eb211c80319c"
	doorSpan  = "b7ad6b7169203331"
)

// traceBed is the bed with the service's own sampler exporting to memory.
func traceBed(t *testing.T) (*bed, *tracetest.InMemoryExporter) {
	t.Helper()
	b := newBed(t)
	memory := tracetest.NewInMemoryExporter()
	provider := sdktrace.NewTracerProvider(sdktrace.WithSyncer(memory), sdktrace.WithSampler(telemetry.Sampler()))
	b.srv.Tracer = provider.Tracer(telemetry.TracerName)
	b.h = b.srv.Handler()
	return b, memory
}

func fromTheDoor(flags string) func(*http.Request) {
	return func(r *http.Request) { r.Header.Set("traceparent", "00-"+doorTrace+"-"+doorSpan+"-"+flags) }
}

func TestADecisionIsASpanOfTheFrontDoorsTraceAndNamesNobody(t *testing.T) {
	b, memory := traceBed(t)
	token := b.vf.token(t, "valid_chat")
	if rec := b.check("POST", "/chat/stream/queued?q=private-words", token, fromTheDoor("01")); rec.Code != 200 {
		t.Fatalf("status %d", rec.Code)
	}

	got := memory.GetSpans()
	if len(got) != 1 {
		t.Fatalf("%d spans", len(got))
	}
	span := got[0]
	if span.Name != "authlimit /v1/check" || span.SpanContext.TraceID().String() != doorTrace || span.Parent.SpanID().String() != doorSpan {
		t.Errorf("name %q trace %s parent %s", span.Name, span.SpanContext.TraceID(), span.Parent.SpanID())
	}
	attrs := map[string]string{}
	for _, a := range span.Attributes {
		attrs[string(a.Key)] = a.Value.String()
	}
	want := map[string]string{"route_class": "turn", "outcome": "allowed", "reason": "", "http.response.status_code": "200"}
	if fmt.Sprint(attrs) != fmt.Sprint(want) {
		t.Errorf("attributes %v, want %v", attrs, want)
	}
	recorded := fmt.Sprintf("%v %v %v", span.Attributes, span.Events, span.Status)
	for _, secret := range []string{token, "private-words", "stream"} {
		if strings.Contains(recorded, secret) {
			t.Errorf("the span holds %q", secret)
		}
	}
}

func TestARefusalSaysWhyOnItsSpan(t *testing.T) {
	b, memory := traceBed(t)
	b.check("POST", "/chat/stream/queued", "", fromTheDoor("01"))

	got := memory.GetSpans()
	if len(got) != 1 || !strings.Contains(fmt.Sprint(got[0].Attributes), "missing_token") {
		t.Fatalf("spans %v", got)
	}
}

func TestARequestOutsideASampledTraceMakesNoSpan(t *testing.T) {
	b, memory := traceBed(t)
	token := b.vf.token(t, "valid_chat")
	b.check("POST", "/chat/stream/queued", token)                    // a probe, a sign-in: no context at all
	b.check("POST", "/chat/stream/queued", token, fromTheDoor("00")) // the door's trace, not sampled
	if got := memory.GetSpans(); len(got) != 0 {
		t.Fatalf("%d spans", len(got))
	}
}
