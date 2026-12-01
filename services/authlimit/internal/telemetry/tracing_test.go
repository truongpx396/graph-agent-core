package telemetry

import (
	"context"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"go.opentelemetry.io/otel/trace"
)

func TestSpansOfASampledCallerReachTheCollector(t *testing.T) {
	var mu sync.Mutex
	var paths []string
	collector := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		paths = append(paths, r.URL.Path)
		w.WriteHeader(http.StatusOK)
	}))
	defer collector.Close()
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", collector.URL)

	provider, shutdown, err := SetupTracing(context.Background(), collector.URL, "replica-1")
	if err != nil {
		t.Fatal(err)
	}
	caller := trace.NewSpanContext(trace.SpanContextConfig{TraceID: trace.TraceID{1}, SpanID: trace.SpanID{1}, TraceFlags: trace.FlagsSampled, Remote: true})
	_, span := provider.Tracer(TracerName).Start(trace.ContextWithRemoteSpanContext(context.Background(), caller), "a decision")
	span.End()
	if err := shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if len(paths) != 1 || paths[0] != "/v1/traces" {
		t.Fatalf("collector got %v", paths)
	}
}

func TestWithNoEndpointNothingIsRecorded(t *testing.T) {
	provider, shutdown, err := SetupTracing(context.Background(), "", "replica-1")
	if err != nil {
		t.Fatal(err)
	}
	_, span := provider.Tracer(TracerName).Start(context.Background(), "a decision")
	if span.IsRecording() {
		t.Error("a span records with no collector configured")
	}
	if err := shutdown(context.Background()); err != nil {
		t.Fatal(err)
	}
}
