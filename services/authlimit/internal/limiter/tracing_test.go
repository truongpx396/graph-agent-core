package limiter

import (
	"context"
	"fmt"
	"strings"
	"testing"

	"go.opentelemetry.io/otel/codes"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
)

func TestTheStoreCallIsASpanThatNamesNeitherTheTenantNorThePerson(t *testing.T) {
	tb := newTestbed(t)
	memory := tracetest.NewInMemoryExporter()
	provider := sdktrace.NewTracerProvider(sdktrace.WithSyncer(memory))
	ctx, request := provider.Tracer("test").Start(context.Background(), "request")
	limits := limits(5, 60, 5, 60)

	if _, err := tb.lim.Take(ctx, "acme-tenant", "ada@example.com", Turn, limits); err != nil {
		t.Fatal(err)
	}
	tb.mr.SetError("LOADING secret-detail")
	if _, err := tb.lim.Take(ctx, "acme-tenant", "ada@example.com", Turn, limits); err == nil {
		t.Fatal("the store was told to fail")
	}
	request.End()

	var calls []tracetest.SpanStub
	for _, s := range memory.GetSpans() {
		if s.Name == "redis ratelimit" {
			calls = append(calls, s)
		}
	}
	if len(calls) != 2 || calls[0].Parent.SpanID() != request.SpanContext().SpanID() {
		t.Fatalf("spans %v", memory.GetSpans())
	}
	if calls[0].Status.Code == codes.Error || calls[1].Status.Code != codes.Error || calls[1].Status.Description != "" {
		t.Errorf("statuses %v %v", calls[0].Status, calls[1].Status)
	}
	recorded := fmt.Sprintf("%v %v %v %v", calls[0].Attributes, calls[1].Attributes, calls[1].Events, calls[1].Status)
	for _, secret := range []string{"acme-tenant", "ada@example.com", "secret-detail"} {
		if strings.Contains(recorded, secret) {
			t.Errorf("a span holds %q", secret)
		}
	}
}

func TestWithNoRequestSpanTheStoreIsCalledAsBefore(t *testing.T) {
	tb := newTestbed(t)
	if d := tb.take(t, "acme", "ada", limits(5, 60, 5, 60)); !d.Allowed {
		t.Fatal("refused")
	}
}
