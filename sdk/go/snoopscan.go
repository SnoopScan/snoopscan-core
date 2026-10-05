package snoopscan

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	// Version is this client's version, sent in the User-Agent header.
	Version = "0.1.0"
	// DefaultBaseURL is the hosted API. A self-hosted engine usually runs at
	// http://localhost:8099; set SNOOPSCAN_BASE_URL or use WithBaseURL.
	DefaultBaseURL = "https://api.snoopscan.com"
	// DefaultTimeout is the client's own HTTP deadline for one request.
	DefaultTimeout = 120 * time.Second
	// DefaultMaxRetries is how many times a failed request is retried after
	// the first attempt, when it is safe to (see the README's Retries).
	DefaultMaxRetries = 2
)

const (
	userAgent = "snoopscan-go/" + Version
	// timeoutMargin covers connection setup and response transfer that sit
	// outside the engine's own time budget.
	timeoutMargin = 10 * time.Second
	missingKeyMsg = "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys"
)

// Client talks to the SnoopScan API. It is safe for concurrent use.
type Client struct {
	apiKey     string
	baseURL    string
	timeout    time.Duration
	maxRetries int
	httpClient *http.Client

	// backoffBase is the first retry's wait before jitter. Tests shrink it.
	backoffBase time.Duration
}

// Option configures a [Client]. See [NewClient].
type Option func(*Client)

// WithAPIKey sets the API key. Without it, SNOOPSCAN_API_KEY is read.
func WithAPIKey(key string) Option {
	return func(c *Client) { c.apiKey = key }
}

// WithBaseURL sets the API's address. Without it, SNOOPSCAN_BASE_URL is
// read, else [DefaultBaseURL]. Trailing slashes are stripped.
func WithBaseURL(baseURL string) Option {
	return func(c *Client) { c.baseURL = baseURL }
}

// WithTimeout sets the client's own HTTP deadline per request (default
// [DefaultTimeout]). A request whose body carries a larger engine "timeout"
// gets a wider deadline; see the README.
func WithTimeout(d time.Duration) Option {
	return func(c *Client) { c.timeout = d }
}

// WithMaxRetries sets how many times a failed request is retried after the
// first attempt (default [DefaultMaxRetries]). 0 disables retries.
func WithMaxRetries(n int) Option {
	return func(c *Client) { c.maxRetries = n }
}

// WithHTTPClient sets the *http.Client used for every request: a custom
// transport, a proxy, a test double. The client's own deadline is applied
// through the request context, so the http.Client's Timeout can stay zero.
func WithHTTPClient(hc *http.Client) Option {
	return func(c *Client) { c.httpClient = hc }
}

// NewClient returns a configured client. With no API key given and
// SNOOPSCAN_API_KEY unset it returns an INVALID_REQUEST *Error.
func NewClient(opts ...Option) (*Client, error) {
	c := &Client{
		timeout:     DefaultTimeout,
		maxRetries:  DefaultMaxRetries,
		backoffBase: 500 * time.Millisecond,
	}
	for _, opt := range opts {
		if opt != nil {
			opt(c)
		}
	}
	if c.apiKey == "" {
		c.apiKey = os.Getenv("SNOOPSCAN_API_KEY")
	}
	if c.apiKey == "" {
		return nil, newError(CodeInvalidRequest, missingKeyMsg, nil)
	}
	if c.baseURL == "" {
		c.baseURL = os.Getenv("SNOOPSCAN_BASE_URL")
	}
	if c.baseURL == "" {
		c.baseURL = DefaultBaseURL
	}
	c.baseURL = strings.TrimRight(c.baseURL, "/")
	if c.timeout <= 0 {
		return nil, invalidRequest("timeout must be positive, got %s", c.timeout)
	}
	if c.maxRetries < 0 {
		return nil, invalidRequest("max retries must be 0 or more, got %d", c.maxRetries)
	}
	if c.httpClient == nil {
		c.httpClient = &http.Client{}
	}
	return c, nil
}

// BaseURL returns the API address this client sends to.
func (c *Client) BaseURL() string { return c.baseURL }

// -- plumbing -------------------------------------------------------------

type request struct {
	method      string
	path        string
	query       url.Values
	body        []byte
	contentType string
	timeout     time.Duration
	// safe marks a call that may be repeated after a 5xx: every GET and
	// DELETE, and the POSTs that only read. Never a POST that creates
	// something or runs a paid job.
	safe bool
}

// httpTimeoutFor is the HTTP deadline for a request body. A numeric
// "timeout" (milliseconds) in the body is the engine's own budget, a
// different clock from this client's deadline; the deadline is widened to
// cover it plus a margin, and never narrowed below the client's own.
func httpTimeoutFor(body map[string]any, clientDefault time.Duration) time.Duration {
	ms, ok := numeric(body["timeout"])
	if !ok {
		return clientDefault
	}
	return max(clientDefault, time.Duration(ms*float64(time.Millisecond))+timeoutMargin)
}

func numeric(v any) (float64, bool) {
	switch n := v.(type) {
	case int:
		return float64(n), true
	case int8:
		return float64(n), true
	case int16:
		return float64(n), true
	case int32:
		return float64(n), true
	case int64:
		return float64(n), true
	case uint:
		return float64(n), true
	case uint8:
		return float64(n), true
	case uint16:
		return float64(n), true
	case uint32:
		return float64(n), true
	case uint64:
		return float64(n), true
	case float32:
		return float64(n), true
	case float64:
		return n, true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	}
	return 0, false
}

func (c *Client) postJSON(ctx context.Context, path string, body map[string]any, safe bool) (any, error) {
	encoded, err := json.Marshal(body)
	if err != nil {
		e := invalidRequest("could not encode the request body: %v", err)
		e.cause = err
		return nil, e
	}
	return c.do(ctx, &request{
		method:      http.MethodPost,
		path:        path,
		body:        encoded,
		contentType: "application/json",
		timeout:     httpTimeoutFor(body, c.timeout),
		safe:        safe,
	})
}

func (c *Client) get(ctx context.Context, path string, query url.Values) (any, error) {
	return c.do(ctx, &request{method: http.MethodGet, path: path, query: query, timeout: c.timeout, safe: true})
}

func (c *Client) del(ctx context.Context, path string) (any, error) {
	return c.do(ctx, &request{method: http.MethodDelete, path: path, timeout: c.timeout, safe: true})
}

// do runs a request with the retry policy and returns the envelope's data.
func (c *Client) do(ctx context.Context, req *request) (any, error) {
	for attempt := 0; ; attempt++ {
		data, err := c.once(ctx, req)
		if err == nil {
			return data, nil
		}
		var apiErr *Error
		if !errors.As(err, &apiErr) || attempt >= c.maxRetries {
			return nil, err
		}
		wait, retry := c.retryWait(req, apiErr, attempt)
		if !retry {
			return nil, err
		}
		if err := sleep(ctx, wait); err != nil {
			return nil, err
		}
	}
}

// once sends one attempt and unwraps the envelope.
func (c *Client) once(ctx context.Context, req *request) (any, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	reqCtx, cancel := context.WithTimeout(ctx, req.timeout)
	defer cancel()

	target := c.baseURL + req.path
	if len(req.query) > 0 {
		target += "?" + req.query.Encode()
	}
	var body io.Reader
	if req.body != nil {
		body = bytes.NewReader(req.body)
	}
	httpReq, err := http.NewRequestWithContext(reqCtx, req.method, target, body)
	if err != nil {
		e := invalidRequest("could not build a request to %s: %v", target, err)
		e.cause = err
		return nil, e
	}
	httpReq.Header.Set("Authorization", "Bearer "+c.apiKey)
	httpReq.Header.Set("User-Agent", userAgent)
	httpReq.Header.Set("Accept", "application/json")
	if req.contentType != "" {
		httpReq.Header.Set("Content-Type", req.contentType)
	}

	resp, err := c.httpClient.Do(httpReq)
	if err != nil {
		return nil, c.transportError(ctx, reqCtx, req, err)
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, c.transportError(ctx, reqCtx, req, err)
	}
	return unwrap(resp, raw)
}

// transportError classifies a failure with no usable response: the
// caller's own context, this client's deadline, or a network failure.
func (c *Client) transportError(ctx, reqCtx context.Context, req *request, err error) error {
	if ctxErr := ctx.Err(); ctxErr != nil {
		return ctxErr
	}
	if errors.Is(reqCtx.Err(), context.DeadlineExceeded) {
		e := newError(CodeTimeout, "Request to "+req.path+" timed out after "+seconds(req.timeout)+"s", nil)
		e.cause = err
		return e
	}
	cause := err
	var urlErr *url.Error
	if errors.As(err, &urlErr) {
		cause = urlErr.Err
	}
	e := newError(CodeNetworkError, "Could not reach "+c.baseURL+": "+cause.Error(), nil)
	e.cause = err
	return e
}

// unwrap returns the envelope's data, or the *Error it describes. A body
// that is not the envelope means something in front of the API answered (a
// gateway, a load balancer, an error page), reported as INTERNAL.
func unwrap(resp *http.Response, raw []byte) (any, error) {
	var payload map[string]any
	hasSuccess := false
	if json.Unmarshal(raw, &payload) == nil && payload != nil {
		_, hasSuccess = payload["success"]
	}
	if !hasSuccess {
		e := newError(CodeInternal,
			"Non-JSON response from the API (HTTP "+strconv.Itoa(resp.StatusCode)+")",
			map[string]any{"status_code": resp.StatusCode})
		e.Status = resp.StatusCode
		e.RetryAfter, e.retryAfterSet = retryAfter(resp)
		return nil, e
	}
	if ok, _ := payload["success"].(bool); ok {
		return payload["data"], nil
	}
	envelope := asMap(payload["error"])
	code := asString(envelope["code"])
	if code == "" {
		code = CodeInternal
	}
	message := asString(envelope["message"])
	if message == "" {
		message = "Unknown error"
	}
	e := newError(code, message, asMap(envelope["detail"]))
	e.Status = resp.StatusCode
	e.RetryAfter, e.retryAfterSet = retryAfter(resp)
	e.envelope = true
	return nil, e
}

// retryAfter reads a numeric Retry-After header, in seconds.
func retryAfter(resp *http.Response) (time.Duration, bool) {
	value := strings.TrimSpace(resp.Header.Get("Retry-After"))
	if value == "" {
		return 0, false
	}
	secs, err := strconv.ParseFloat(value, 64)
	if err != nil || secs < 0 {
		return 0, false
	}
	return time.Duration(secs * float64(time.Second)), true
}

func seconds(d time.Duration) string {
	return strconv.FormatFloat(d.Seconds(), 'f', -1, 64)
}

func sleep(ctx context.Context, d time.Duration) error {
	if d <= 0 {
		return ctx.Err()
	}
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

// segment escapes an id as one path segment and refuses an empty one, which
// would otherwise address a different endpoint.
func segment(what, id string) (string, error) {
	if id == "" {
		return "", invalidRequest("%s id must not be empty", what)
	}
	return url.PathEscape(id), nil
}

// merge builds a request body: the fixed fields first, then the caller's
// options over them, as the Python and JS clients do.
func merge(fixed map[string]any, opts Options) map[string]any {
	body := make(map[string]any, len(fixed)+len(opts))
	for k, v := range fixed {
		body[k] = v
	}
	for k, v := range opts {
		body[k] = v
	}
	return body
}
