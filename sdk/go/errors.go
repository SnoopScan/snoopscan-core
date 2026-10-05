package snoopscan

import (
	"fmt"
	"time"
)

// Error codes the API returns, plus NETWORK_ERROR, which only this client
// produces. Compare them against [Error.Code].
const (
	CodeInvalidRequest       = "INVALID_REQUEST"       // 400: the request was wrong; fix it, do not retry
	CodeUnauthorized         = "UNAUTHORIZED"          // 401
	CodeInsufficientCredits  = "INSUFFICIENT_CREDITS"  // 402
	CodeRobotsDenied         = "ROBOTS_DENIED"         // 403
	CodeForbiddenScope       = "FORBIDDEN_SCOPE"       // 403
	CodeJobNotFound          = "JOB_NOT_FOUND"         // 404
	CodeRateLimited          = "RATE_LIMITED"          // 429
	CodeExtractionFailed     = "EXTRACTION_FAILED"     // 500
	CodeInternal             = "INTERNAL"              // 500
	CodeBlocked              = "BLOCKED"               // 502
	CodeFetchFailed          = "FETCH_FAILED"          // 502
	CodeTargetError          = "TARGET_ERROR"          // 502
	CodeEngineRefused        = "ENGINE_REFUSED"        // 503
	CodeProxyUnavailable     = "PROXY_UNAVAILABLE"     // 503
	CodeSearchUnavailable    = "SEARCH_UNAVAILABLE"    // 503
	CodePlatformsUnavailable = "PLATFORMS_UNAVAILABLE" // 503
	CodeCompanyUnavailable   = "COMPANY_UNAVAILABLE"   // 503
	CodeTimeout              = "TIMEOUT"               // 504, or this client's own deadline
	CodeNetworkError         = "NETWORK_ERROR"         // client-side: the API could not be reached
)

// Error is every failure this package returns, from the API or from the
// client itself. It carries the machine-readable code so callers can branch
// on it: BLOCKED and TARGET_ERROR mean different things and deserve
// different handling.
//
//	var apiErr *snoopscan.Error
//	if errors.As(err, &apiErr) { ... }
type Error struct {
	// Code is the API's machine code, such as "BLOCKED".
	Code string
	// Message is the human-readable explanation.
	Message string
	// Detail is the error's structured detail. Never nil.
	Detail map[string]any
	// Status is the HTTP status, or 0 when there was no response.
	Status int
	// RetryAfter is the response's Retry-After header, when it had one.
	RetryAfter time.Duration

	// envelope is true when the body was the API's own error envelope, as
	// opposed to a gateway or load balancer answering in front of it.
	envelope bool
	// retryAfterSet tells a Retry-After of 0 apart from no header.
	retryAfterSet bool
	cause         error
}

// Error returns "<CODE>: <message>".
func (e *Error) Error() string {
	return e.Code + ": " + e.Message
}

// Unwrap returns the underlying cause, such as the transport error behind a
// NETWORK_ERROR or the file error behind a failed Parse upload.
func (e *Error) Unwrap() error {
	return e.cause
}

// IsBlocked reports whether the target refused the request (BLOCKED).
func (e *Error) IsBlocked() bool {
	return e.Code == CodeBlocked
}

// IsTargetError reports whether the site responded, but not with the page:
// a genuine 404 or 5xx, not a block. Retrying will not help.
func (e *Error) IsTargetError() bool {
	return e.Code == CodeTargetError
}

// IsRateLimited reports whether the API refused the request for rate (RATE_LIMITED).
func (e *Error) IsRateLimited() bool {
	return e.Code == CodeRateLimited
}

func newError(code, message string, detail map[string]any) *Error {
	if detail == nil {
		detail = map[string]any{}
	}
	return &Error{Code: code, Message: message, Detail: detail}
}

func invalidRequest(format string, args ...any) *Error {
	return newError(CodeInvalidRequest, fmt.Sprintf(format, args...), nil)
}
