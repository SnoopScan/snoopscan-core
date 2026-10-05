package snoopscan

import (
	"math/rand/v2"
	"net/http"
	"time"
)

const (
	maxBackoff       = 8 * time.Second
	maxRetryAfter    = 60 * time.Second
	backoffJitterMax = 0.25
)

// retryWait decides whether a failed attempt is retried, and how long to
// wait first.
//
//   - 429 is retried on every call: the rate limiter refused before anything
//     ran, so repeating is always safe. A numeric Retry-After is honored,
//     capped at 60 seconds.
//   - 500, 502, 503 and 504 are retried only on a call that is safe to
//     repeat, and only when the failure is not the engine's verdict: the
//     body was not the API envelope (a gateway answered), or its code is
//     INTERNAL. BLOCKED, TARGET_ERROR, TIMEOUT and the rest are answers;
//     retrying them repeats the same work for the same answer.
//
// Nothing else is retried: other 4xx, transport errors, client timeouts.
func (c *Client) retryWait(req *request, err *Error, attempt int) (time.Duration, bool) {
	switch err.Status {
	case http.StatusTooManyRequests:
		if err.retryAfterSet {
			return min(err.RetryAfter, maxRetryAfter), true
		}
		return c.backoff(attempt), true
	case http.StatusInternalServerError, http.StatusBadGateway,
		http.StatusServiceUnavailable, http.StatusGatewayTimeout:
		if !req.safe {
			return 0, false
		}
		if err.envelope && err.Code != CodeInternal {
			return 0, false
		}
		return c.backoff(attempt), true
	}
	return 0, false
}

// backoff is base * 2^attempt, capped at 8 seconds, plus up to 25% jitter.
func (c *Client) backoff(attempt int) time.Duration {
	wait := c.backoffBase
	for i := 0; i < attempt && wait < maxBackoff; i++ {
		wait *= 2
	}
	wait = min(wait, maxBackoff)
	return wait + time.Duration(rand.Float64()*backoffJitterMax*float64(wait))
}
