package server

import (
	"net/http"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"

	"authlimit/internal/limiter"
	"authlimit/internal/reason"
	"authlimit/internal/telemetry"
)

// traced starts a span for a request that arrived inside a trace (the front door's), named by the endpoint asked and never by anything
// else the caller sent. A request with no sampled `traceparent` records nothing (telemetry.Sampler).
func (s *Server) traced(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ctx := propagation.TraceContext{}.Extract(r.Context(), propagation.HeaderCarrier(r.Header))
		ctx, span := s.Tracer.Start(ctx, "authlimit "+endpoint(r.URL.Path), trace.WithSpanKind(trace.SpanKindServer))
		defer span.End()
		rec := &spanWriter{ResponseWriter: w, span: span, status: http.StatusOK}
		next.ServeHTTP(rec, r.WithContext(ctx))
		span.SetAttributes(attribute.Int("http.response.status_code", rec.status))
		if rec.status >= http.StatusInternalServerError {
			span.SetStatus(codes.Error, "")
		}
	})
}

func endpoint(path string) string {
	switch path {
	case "/v1/check", "/v1/limit/signin", "/v1/limit/webhook":
		return path
	}
	return "other"
}

// spanWriter carries the request's span to where the decision is made, and notes the status sent.
type spanWriter struct {
	http.ResponseWriter
	span   trace.Span
	status int
}

func (w *spanWriter) WriteHeader(status int) {
	w.status = status
	w.ResponseWriter.WriteHeader(status)
}

// record counts one decision and writes the same three words on the request's span.
func (s *Server) record(w http.ResponseWriter, class limiter.Class, outcome reason.Outcome, why reason.Reason, start time.Time) {
	s.Metrics.Request(string(class), string(outcome), string(why), s.Now().Sub(start))
	if traced, ok := w.(*spanWriter); ok {
		traced.span.SetAttributes(
			attribute.String(telemetry.AttrRouteClass, string(class)),
			attribute.String(telemetry.AttrOutcome, string(outcome)),
			attribute.String(telemetry.AttrReason, string(why)),
		)
	}
}
