// What a registered platform's request is checked for beyond its signature (specs/026): the registration says which tenants and domains
// it reaches and whether it may answer an approval, and everything here is refused before revocation and the limiter, so a request that
// was never going to be served costs nothing.

package server

import (
	"context"
	"log/slog"
	"net/http"
	"strings"
	"time"

	"authlimit/internal/extjwt"
	"authlimit/internal/limiter"
	"authlimit/internal/reason"
)

const (
	// DomainHeader and DefaultDomain mirror the API's own reading (app/adapters/inbound/api/deps.py::get_domain): no header means the
	// default domain.
	DomainHeader  = "X-Domain"
	DefaultDomain = "ecorp"
	// approvalRoute is the one route that answers a pause, approving or declining it. The door sees no body, so a platform with approval
	// switched off can do neither there; it can still cancel.
	approvalRoute = "/chat/resume"
)

func (s *Server) verifyPlatform(token string, p *extjwt.Platform, r *http.Request, listed bool, method, uri string) (extjwt.Claims, reason.Reason) {
	claims, why := s.Verifier.VerifyPlatform(token, p)
	if why != reason.None {
		return extjwt.Claims{}, why
	}
	// A native person's unlisted or unclean request is served as a turn. A platform's is refused: the two checks below read the method
	// and the path, and where the door cannot read them as the API will, it cannot apply them.
	if !listed {
		return extjwt.Claims{}, reason.RouteNotAllowed
	}
	// The API reads the FIRST of a repeated header. Rather than rely on agreeing with it, a second one is refused.
	domain := DefaultDomain
	switch values := r.Header.Values(DomainHeader); len(values) {
	case 0:
	case 1:
		domain = values[0]
	default:
		return extjwt.Claims{}, reason.DomainNotListed
	}
	if !p.HasDomain(domain) {
		return extjwt.Claims{}, reason.DomainNotListed
	}
	if !p.Approve && answersAnApproval(method, uri) {
		return extjwt.Claims{}, reason.ApprovalNotAllowed
	}
	return claims, reason.None
}

func answersAnApproval(method, uri string) bool {
	path, ok := limiter.CleanPath(uri)
	return ok && strings.EqualFold(method, http.MethodPost) && path == approvalRoute
}

// looksLikeAPlatforms reports a sign-in token whose tenant or person could be mistaken for a registered platform's marked id. Only with a
// platform registered: without one there is nothing to be mistaken for.
func (s *Server) looksLikeAPlatforms(c extjwt.Claims) bool {
	return len(s.Platforms) > 0 && (strings.Contains(c.Tenant, extjwt.PlatformSeparator) || strings.Contains(c.Principal, extjwt.PlatformSeparator))
}

// limitPlatform charges the platform's own bucket on the routes that are limited at all (never a read or a cancel).
func (s *Server) limitPlatform(ctx context.Context, w http.ResponseWriter, class limiter.Class, p *extjwt.Platform, start time.Time) (blocked bool) {
	if _, limited := s.Table.Limits(class); !limited {
		return false
	}
	d, err := s.Limiter.TakePlatform(ctx, p.Name, limiter.Bucket{Capacity: p.PerMinute, PerMinute: p.PerMinute})
	return s.answerLimit(w, class, slog.String("platform", p.Name), d, err, start)
}
