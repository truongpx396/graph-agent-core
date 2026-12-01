package telemetry

// Spans (specs/024): one for each request answered as part of a trace the front door started, and one inside it for the call to the shared
// store. They carry what the metrics carry (the route class, the outcome, a reason word) and the status. Never a header, a token, a claim,
// a bucket's key (it names the tenant and the person) or an error's text.

import (
	"context"

	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
	tracenoop "go.opentelemetry.io/otel/trace/noop"
)

// TracerName is the instrumentation scope of this service's spans.
const TracerName = "authlimit"

// Sampler follows the caller and never starts a trace of its own: only the front door's sampled requests make spans, so a health probe, a
// scrape and an address limit on a sign-in make none.
func Sampler() sdktrace.Sampler { return sdktrace.ParentBased(sdktrace.NeverSample()) }

// SetupTracing builds the process's tracer provider. With no endpoint it records nothing. The returned function flushes and stops the
// exporter, which reads OTEL_EXPORTER_OTLP_ENDPOINT itself, as the metrics exporter does.
func SetupTracing(ctx context.Context, endpoint, instance string) (trace.TracerProvider, func(context.Context) error, error) {
	if endpoint == "" {
		return tracenoop.NewTracerProvider(), func(context.Context) error { return nil }, nil
	}
	exp, err := otlptracehttp.New(ctx)
	if err != nil {
		return nil, nil, err
	}
	res, err := serviceResource(ctx, instance)
	if err != nil {
		return nil, nil, err
	}
	provider := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp), sdktrace.WithResource(res), sdktrace.WithSampler(Sampler()))
	return provider, provider.Shutdown, nil
}
