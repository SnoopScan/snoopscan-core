package snoopscan

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"
)

// -- a real HTTP server that answers from a script --------------------------

type recorded struct {
	Method   string
	Path     string // escaped, as sent
	RawQuery string
	Header   http.Header
	Body     []byte
}

type reply struct {
	status  int
	headers map[string]string
	body    string
}

func ok(data any) reply {
	b, _ := json.Marshal(map[string]any{"success": true, "data": data})
	return reply{status: 200, body: string(b)}
}

func fail(status int, code, message string, detail map[string]any) reply {
	errBody := map[string]any{"code": code, "message": message}
	if detail != nil {
		errBody["detail"] = detail
	}
	b, _ := json.Marshal(map[string]any{"success": false, "error": errBody})
	return reply{status: status, body: string(b)}
}

type fakeAPI struct {
	mu     sync.Mutex
	reqs   []recorded
	answer func(n int, r recorded) reply
}

func (f *fakeAPI) requests() []recorded {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]recorded(nil), f.reqs...)
}

func (f *fakeAPI) last(t *testing.T) recorded {
	t.Helper()
	reqs := f.requests()
	if len(reqs) == 0 {
		t.Fatal("no request was sent")
	}
	return reqs[len(reqs)-1]
}

// serve starts a server answering each request with answer(n, request),
// where n counts from 0, and a client pointed at it.
func serve(t *testing.T, answer func(n int, r recorded) reply, opts ...Option) (*Client, *fakeAPI) {
	t.Helper()
	f := &fakeAPI{answer: answer}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		rec := recorded{Method: r.Method, Path: r.URL.EscapedPath(), RawQuery: r.URL.RawQuery, Header: r.Header.Clone(), Body: body}
		f.mu.Lock()
		n := len(f.reqs)
		f.reqs = append(f.reqs, rec)
		rep := f.answer(n, rec) // under the lock, so answer may keep state
		f.mu.Unlock()
		for k, v := range rep.headers {
			w.Header().Set(k, v)
		}
		w.WriteHeader(rep.status)
		_, _ = io.WriteString(w, rep.body)
	}))
	t.Cleanup(srv.Close)
	all := append([]Option{WithAPIKey("sk_test"), WithBaseURL(srv.URL + "/")}, opts...)
	c, err := NewClient(all...)
	if err != nil {
		t.Fatal(err)
	}
	c.backoffBase = time.Millisecond
	return c, f
}

func always(r reply) func(int, recorded) reply {
	return func(int, recorded) reply { return r }
}

func jsonBody(t *testing.T, r recorded) map[string]any {
	t.Helper()
	var m map[string]any
	if err := json.Unmarshal(r.Body, &m); err != nil {
		t.Fatalf("body is not JSON: %v: %q", err, r.Body)
	}
	return m
}

func asAPIError(t *testing.T, err error) *Error {
	t.Helper()
	var apiErr *Error
	if !errors.As(err, &apiErr) {
		t.Fatalf("want *snoopscan.Error, got %T: %v", err, err)
	}
	return apiErr
}

var ctx = context.Background()

// -- 1. scrape --------------------------------------------------------------

func TestScrapeSendsBodyAndParsesDocument(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{
		"markdown": "# Hello",
		"links":    []any{"https://example.com/a"},
		"metadata": map[string]any{"title": "Hello", "url": "https://example.com/", "pageType": "article", "wordCount": 42, "extractionConfidence": 0.3},
		"cost":     map[string]any{"tier": "http", "tiers_attempted": []any{"http"}, "proxy_used": false, "browser_ms": 0},
		"future":   "kept",
	})))

	doc, err := c.Scrape(ctx, "https://example.com/", Options{"formats": []string{"markdown"}, "onlyMainContent": true})
	if err != nil {
		t.Fatal(err)
	}

	r := f.last(t)
	if r.Method != "POST" || r.Path != "/v1/scrape" {
		t.Fatalf("got %s %s", r.Method, r.Path)
	}
	if got := r.Header.Get("Authorization"); got != "Bearer sk_test" {
		t.Errorf("Authorization = %q", got)
	}
	if got := r.Header.Get("User-Agent"); got != "snoopscan-go/0.1.0" {
		t.Errorf("User-Agent = %q", got)
	}
	if got := r.Header.Get("Accept"); got != "application/json" {
		t.Errorf("Accept = %q", got)
	}
	if got := r.Header.Get("Content-Type"); got != "application/json" {
		t.Errorf("Content-Type = %q", got)
	}
	want := map[string]any{"url": "https://example.com/", "formats": []any{"markdown"}, "onlyMainContent": true}
	if got := jsonBody(t, r); !reflect.DeepEqual(got, want) {
		t.Errorf("body = %v, want %v", got, want)
	}

	if doc.Markdown != "# Hello" || doc.Title() != "Hello" || doc.URL() != "https://example.com/" {
		t.Errorf("document fields: %+v", doc)
	}
	if doc.PageType() != "article" || doc.WordCount() != 42 || !doc.IsSuspect() {
		t.Errorf("pageType %q, wordCount %d, suspect %v", doc.PageType(), doc.WordCount(), doc.IsSuspect())
	}
	if doc.Cost.Tier != "http" || !reflect.DeepEqual(doc.Cost.TiersAttempted, []string{"http"}) {
		t.Errorf("cost = %+v", doc.Cost)
	}
	if !reflect.DeepEqual(doc.Links, []string{"https://example.com/a"}) {
		t.Errorf("links = %v", doc.Links)
	}
	if doc.Raw["future"] != "kept" {
		t.Errorf("raw lost an unknown field: %v", doc.Raw)
	}
}

func TestDocumentDefaults(t *testing.T) {
	doc := documentFromMap(map[string]any{})
	if doc.PageType() != "unknown" || doc.WordCount() != 0 || doc.ExtractionConfidence() != 0 || !doc.IsSuspect() {
		t.Errorf("defaults wrong: %+v", doc)
	}
	if doc.Links == nil || doc.Metadata == nil || doc.JSON != nil || doc.Cost.Tier != "" {
		t.Errorf("defaults wrong: %+v", doc)
	}
}

func TestGetSendsNoContentType(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"id": "c1", "status": "completed"})))
	job, err := c.CrawlStatus(ctx, "c1")
	if err != nil {
		t.Fatal(err)
	}
	if !job.Finished {
		t.Error("completed job is not Finished")
	}
	if got := f.last(t).Header.Get("Content-Type"); got != "" {
		t.Errorf("GET sent Content-Type %q", got)
	}
}

func TestIDsAreEscapedAsOneSegment(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{})))
	if _, err := c.Monitor(ctx, "a/b c"); err != nil {
		t.Fatal(err)
	}
	if got := f.last(t).Path; got != "/v1/monitor/a%2Fb%20c" {
		t.Errorf("path = %q", got)
	}
	if _, err := c.Monitor(ctx, ""); asAPIError(t, err).Code != CodeInvalidRequest {
		t.Errorf("empty id: %v", err)
	}
	if len(f.requests()) != 1 {
		t.Errorf("empty id sent a request")
	}
}

// -- 2. error envelope --------------------------------------------------------

func TestErrorEnvelope(t *testing.T) {
	c, _ := serve(t, always(fail(502, "TARGET_ERROR", "The site answered 404", map[string]any{"status": 404.0})))
	_, err := c.Scrape(ctx, "https://example.com/missing", nil)
	e := asAPIError(t, err)
	if e.Code != "TARGET_ERROR" || e.Message != "The site answered 404" || e.Status != 502 {
		t.Errorf("error = %+v", e)
	}
	if !reflect.DeepEqual(e.Detail, map[string]any{"status": 404.0}) {
		t.Errorf("detail = %v", e.Detail)
	}
	if e.Error() != "TARGET_ERROR: The site answered 404" {
		t.Errorf("Error() = %q", e.Error())
	}
	if !e.IsTargetError() || e.IsBlocked() || e.IsRateLimited() {
		t.Error("predicates wrong for TARGET_ERROR")
	}
	if !(&Error{Code: "BLOCKED"}).IsBlocked() || !(&Error{Code: "RATE_LIMITED"}).IsRateLimited() {
		t.Error("predicates wrong for BLOCKED / RATE_LIMITED")
	}
}

func TestErrorEnvelopeWithoutDetailHasEmptyDetail(t *testing.T) {
	c, _ := serve(t, always(fail(400, "INVALID_REQUEST", "bad url", nil)))
	_, err := c.Scrape(ctx, "nope", nil)
	e := asAPIError(t, err)
	if e.Detail == nil || len(e.Detail) != 0 || e.Status != 400 {
		t.Errorf("error = %+v", e)
	}
}

// -- 3. non-JSON body ---------------------------------------------------------

func TestNonJSONBodyIsInternalAndCreateIsNotRetried(t *testing.T) {
	c, f := serve(t, always(reply{status: 502, body: "<html>Bad Gateway</html>"}))
	_, err := c.Crawl(ctx, "https://example.com/", nil)
	e := asAPIError(t, err)
	if e.Code != "INTERNAL" || e.Message != "Non-JSON response from the API (HTTP 502)" || e.Status != 502 {
		t.Errorf("error = %+v", e)
	}
	if !reflect.DeepEqual(e.Detail, map[string]any{"status_code": 502}) {
		t.Errorf("detail = %v", e.Detail)
	}
	if n := len(f.requests()); n != 1 {
		t.Errorf("requests = %d, want 1", n)
	}
}

func TestJSONWithoutSuccessIsInternal(t *testing.T) {
	c, _ := serve(t, always(reply{status: 200, body: `{"data": {}}`}))
	_, err := c.Search(ctx, "widgets", nil)
	if e := asAPIError(t, err); e.Code != "INTERNAL" || e.Detail["status_code"] != 200 {
		t.Errorf("error = %+v", e)
	}
}

// -- 4. 429 then success ------------------------------------------------------

func TestRateLimitedThenSuccessIsRetried(t *testing.T) {
	c, f := serve(t, func(n int, _ recorded) reply {
		if n == 0 {
			r := fail(429, "RATE_LIMITED", "slow down", nil)
			r.headers = map[string]string{"Retry-After": "0"}
			return r
		}
		return ok(map[string]any{"markdown": "fine"})
	})
	doc, err := c.Scrape(ctx, "https://example.com/", nil)
	if err != nil {
		t.Fatal(err)
	}
	if doc.Markdown != "fine" {
		t.Errorf("markdown = %q", doc.Markdown)
	}
	if n := len(f.requests()); n != 2 {
		t.Errorf("requests = %d, want 2", n)
	}
}

func TestRateLimitedIsRetriedEvenOnACreate(t *testing.T) {
	c, f := serve(t, func(n int, _ recorded) reply {
		if n == 0 {
			return fail(429, "RATE_LIMITED", "slow down", nil)
		}
		return ok(map[string]any{"id": "c1", "status": "queued"})
	})
	job, err := c.Crawl(ctx, "https://example.com/", nil)
	if err != nil {
		t.Fatal(err)
	}
	if job.ID != "c1" || len(f.requests()) != 2 {
		t.Errorf("job %+v after %d requests", job, len(f.requests()))
	}
}

// -- 5. 503 non-JSON then success on a GET ------------------------------------

func TestGatewayErrorOnGetIsRetried(t *testing.T) {
	c, f := serve(t, func(n int, _ recorded) reply {
		if n == 0 {
			return reply{status: 503, body: "Service Unavailable"}
		}
		return ok(map[string]any{"id": "c1", "status": "running", "total": 10, "completed": 4})
	})
	job, err := c.CrawlStatus(ctx, "c1")
	if err != nil {
		t.Fatal(err)
	}
	if job.Status != "running" || job.Total != 10 || job.Completed != 4 || job.Finished {
		t.Errorf("job = %+v", job)
	}
	if n := len(f.requests()); n != 2 {
		t.Errorf("requests = %d, want 2", n)
	}
}

func TestInternalEnvelopeOnAReadIsRetried(t *testing.T) {
	c, f := serve(t, func(n int, _ recorded) reply {
		if n == 0 {
			return fail(500, "INTERNAL", "oops", nil)
		}
		return ok(map[string]any{"links": []any{}})
	})
	if _, err := c.Map(ctx, "https://example.com/", nil); err != nil {
		t.Fatal(err)
	}
	if n := len(f.requests()); n != 2 {
		t.Errorf("requests = %d, want 2", n)
	}
}

// -- 6. engine verdicts are not retried ---------------------------------------

func TestBlockedIsNotRetried(t *testing.T) {
	c, f := serve(t, always(fail(502, "BLOCKED", "The target refused us", nil)))
	_, err := c.Scrape(ctx, "https://example.com/", nil)
	if e := asAPIError(t, err); !e.IsBlocked() {
		t.Errorf("error = %+v", e)
	}
	if n := len(f.requests()); n != 1 {
		t.Errorf("requests = %d, want 1", n)
	}
}

// -- 7. a create is not retried on 5xx ----------------------------------------

func TestServiceUnavailableOnCreateIsNotRetried(t *testing.T) {
	for _, rep := range []reply{
		{status: 503, body: "Service Unavailable"},
		fail(503, "INTERNAL", "oops", nil),
	} {
		c, f := serve(t, always(rep))
		if _, err := c.Crawl(ctx, "https://example.com/", nil); err == nil {
			t.Fatal("want an error")
		}
		if n := len(f.requests()); n != 1 {
			t.Errorf("crawl: requests = %d, want 1", n)
		}
		if _, err := c.CreateMonitor(ctx, "m", []string{"https://example.com/"}, nil); err == nil {
			t.Fatal("want an error")
		}
		if n := len(f.requests()); n != 2 {
			t.Errorf("createMonitor: requests = %d, want 2 in total", n)
		}
	}
}

// -- 8. retries run out -------------------------------------------------------

func TestRateLimitedEveryTimeGivesUpAfterThreeAttempts(t *testing.T) {
	r := fail(429, "RATE_LIMITED", "slow down", nil)
	r.headers = map[string]string{"Retry-After": "0"}
	c, f := serve(t, always(r), WithMaxRetries(2))
	_, err := c.Scrape(ctx, "https://example.com/", nil)
	e := asAPIError(t, err)
	if !e.IsRateLimited() || e.Status != 429 || e.RetryAfter != 0 {
		t.Errorf("error = %+v", e)
	}
	if n := len(f.requests()); n != 3 {
		t.Errorf("requests = %d, want 3", n)
	}
}

func TestZeroMaxRetriesDisablesRetries(t *testing.T) {
	c, f := serve(t, always(fail(429, "RATE_LIMITED", "slow down", nil)), WithMaxRetries(0))
	if _, err := c.Scrape(ctx, "https://example.com/", nil); err == nil {
		t.Fatal("want an error")
	}
	if n := len(f.requests()); n != 1 {
		t.Errorf("requests = %d, want 1", n)
	}
}

func TestRetryAfterIsReadAndCapped(t *testing.T) {
	c, _ := NewClient(WithAPIKey("k"))
	e := &Error{Code: CodeRateLimited, Status: 429, RetryAfter: 120 * time.Second, retryAfterSet: true}
	wait, retry := c.retryWait(&request{}, e, 0)
	if !retry || wait != 60*time.Second {
		t.Errorf("wait %s retry %v, want 60s true", wait, retry)
	}
	e = &Error{Code: CodeRateLimited, Status: 429}
	wait, _ = c.retryWait(&request{}, e, 0)
	if wait < 500*time.Millisecond || wait > 625*time.Millisecond {
		t.Errorf("backoff without Retry-After = %s", wait)
	}
}

func TestBackoffDoublesAndCaps(t *testing.T) {
	c, _ := NewClient(WithAPIKey("k"))
	for attempt, base := range []time.Duration{500 * time.Millisecond, time.Second, 2 * time.Second, 4 * time.Second, 8 * time.Second, 8 * time.Second} {
		got := c.backoff(attempt)
		if got < base || got > base+base/4 {
			t.Errorf("backoff(%d) = %s, want %s plus up to 25%%", attempt, got, base)
		}
	}
}

// -- transport failures -------------------------------------------------------

func TestClientDeadlineIsTimeoutAndNotRetried(t *testing.T) {
	var mu sync.Mutex
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		calls++
		mu.Unlock()
		select {
		case <-r.Context().Done():
		case <-time.After(2 * time.Second):
		}
	}))
	defer srv.Close()
	c, err := NewClient(WithAPIKey("k"), WithBaseURL(srv.URL), WithTimeout(50*time.Millisecond))
	if err != nil {
		t.Fatal(err)
	}
	_, err = c.CrawlStatus(ctx, "c1")
	e := asAPIError(t, err)
	if e.Code != CodeTimeout || e.Message != "Request to /v1/crawl/c1 timed out after 0.05s" || e.Status != 0 {
		t.Errorf("error = %+v", e)
	}
	mu.Lock()
	defer mu.Unlock()
	if calls != 1 {
		t.Errorf("calls = %d, want 1", calls)
	}
}

func TestUnreachableIsNetworkError(t *testing.T) {
	srv := httptest.NewServer(http.NotFoundHandler())
	base := srv.URL
	srv.Close()
	c, err := NewClient(WithAPIKey("k"), WithBaseURL(base))
	if err != nil {
		t.Fatal(err)
	}
	_, err = c.Monitors(ctx)
	e := asAPIError(t, err)
	if e.Code != CodeNetworkError || !strings.HasPrefix(e.Message, "Could not reach "+base+": ") || e.Unwrap() == nil {
		t.Errorf("error = %+v", e)
	}
}

func TestCancelledContextReturnsContextError(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{})))
	cancelled, cancel := context.WithCancel(ctx)
	cancel()
	_, err := c.Search(cancelled, "q", nil)
	if !errors.Is(err, context.Canceled) {
		t.Errorf("err = %v", err)
	}
	if len(f.requests()) != 0 {
		t.Error("a cancelled context still sent a request")
	}
}

// -- 9. configuration ---------------------------------------------------------

func TestConfigurationFromEnvironment(t *testing.T) {
	t.Setenv("SNOOPSCAN_API_KEY", "sk_env")
	t.Setenv("SNOOPSCAN_BASE_URL", "http://localhost:8099//")
	c, err := NewClient()
	if err != nil {
		t.Fatal(err)
	}
	if c.apiKey != "sk_env" || c.BaseURL() != "http://localhost:8099" {
		t.Errorf("key %q base %q", c.apiKey, c.BaseURL())
	}
	if c.timeout != DefaultTimeout || c.maxRetries != DefaultMaxRetries {
		t.Errorf("timeout %s retries %d", c.timeout, c.maxRetries)
	}

	c, err = NewClient(WithAPIKey("sk_explicit"), WithBaseURL("https://self.example/"))
	if err != nil {
		t.Fatal(err)
	}
	if c.apiKey != "sk_explicit" || c.BaseURL() != "https://self.example" {
		t.Errorf("explicit values lost: key %q base %q", c.apiKey, c.BaseURL())
	}
}

func TestDefaultBaseURL(t *testing.T) {
	t.Setenv("SNOOPSCAN_BASE_URL", "")
	c, err := NewClient(WithAPIKey("k"))
	if err != nil {
		t.Fatal(err)
	}
	if c.BaseURL() != "https://api.snoopscan.com" {
		t.Errorf("base = %q", c.BaseURL())
	}
}

func TestMissingKeyFailsAtConstruction(t *testing.T) {
	t.Setenv("SNOOPSCAN_API_KEY", "")
	c, err := NewClient()
	if c != nil {
		t.Error("got a client without a key")
	}
	e := asAPIError(t, err)
	want := "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys"
	if e.Message != want {
		t.Errorf("message = %q", e.Message)
	}
}

func TestInvalidConfigurationIsRefused(t *testing.T) {
	if _, err := NewClient(WithAPIKey("k"), WithMaxRetries(-1)); err == nil {
		t.Error("negative retries accepted")
	}
	if _, err := NewClient(WithAPIKey("k"), WithTimeout(0)); err == nil {
		t.Error("zero timeout accepted")
	}
}

func TestCustomHTTPClientIsUsed(t *testing.T) {
	used := false
	hc := &http.Client{Transport: roundTripFunc(func(r *http.Request) (*http.Response, error) {
		used = true
		return &http.Response{
			StatusCode: 200,
			Header:     http.Header{},
			Body:       io.NopCloser(strings.NewReader(`{"success": true, "data": {"monitors": [{"id": "m1"}]}}`)),
			Request:    r,
		}, nil
	})}
	c, err := NewClient(WithAPIKey("k"), WithHTTPClient(hc))
	if err != nil {
		t.Fatal(err)
	}
	list, err := c.Monitors(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if !used || len(list) != 1 || list[0]["id"] != "m1" {
		t.Errorf("used %v list %v", used, list)
	}
}

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

// -- 10. extract --------------------------------------------------------------

func TestExtractBodies(t *testing.T) {
	c, f := serve(t, always(ok([]any{map[string]any{"url": "https://shop.example/1", "data": map[string]any{"name": "Mug"}, "confidence": 0.9}})))

	rows, err := c.Extract(ctx, ExtractParams{URLs: []string{"https://shop.example/1"}, Template: "product"})
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 1 || rows[0]["url"] != "https://shop.example/1" {
		t.Errorf("rows = %v", rows)
	}
	r := f.last(t)
	if r.Path != "/v1/extract" {
		t.Errorf("path = %q", r.Path)
	}
	body := jsonBody(t, r)
	if _, has := body["schema"]; has || body["template"] != "product" {
		t.Errorf("template body = %v", body)
	}
	if _, has := body["prompt"]; has {
		t.Errorf("empty prompt was sent: %v", body)
	}

	schema := map[string]any{"type": "object", "properties": map[string]any{"price": map[string]any{"type": "number"}}}
	if _, err := c.Extract(ctx, ExtractParams{URLs: []string{"https://shop.example/1"}, Schema: schema, Prompt: "the sale price", Options: Options{"maxTier": "browser"}}); err != nil {
		t.Fatal(err)
	}
	body = jsonBody(t, f.last(t))
	want := map[string]any{
		"urls":    []any{"https://shop.example/1"},
		"schema":  map[string]any{"type": "object", "properties": map[string]any{"price": map[string]any{"type": "number"}}},
		"prompt":  "the sale price",
		"maxTier": "browser",
	}
	if !reflect.DeepEqual(body, want) {
		t.Errorf("schema body = %v", body)
	}

	sent := len(f.requests())
	for _, bad := range []ExtractParams{
		{URLs: []string{"u"}, Schema: schema, Template: "product"},
		{URLs: []string{"u"}},
	} {
		_, err := c.Extract(ctx, bad)
		e := asAPIError(t, err)
		if e.Code != CodeInvalidRequest || e.Message != "give either schema or template, not both and not neither: a template IS a schema" {
			t.Errorf("error = %+v", e)
		}
	}
	if len(f.requests()) != sent {
		t.Error("an invalid extract sent a request")
	}
}

func TestTemplatesUnwraps(t *testing.T) {
	c, _ := serve(t, always(ok(map[string]any{"templates": []any{map[string]any{"name": "product"}}})))
	list, err := c.Templates(ctx)
	if err != nil || len(list) != 1 || list[0]["name"] != "product" {
		t.Errorf("templates %v err %v", list, err)
	}
}

// -- 11. crawlAndWait ---------------------------------------------------------

func TestCrawlAndWaitPollsThenReadsEveryPage(t *testing.T) {
	statuses := 0
	c, f := serve(t, func(_ int, r recorded) reply {
		switch {
		case r.Method == "POST" && r.Path == "/v1/crawl":
			return ok(map[string]any{"id": "crawl_1", "status": "queued"})
		case r.Method == "GET" && r.Path == "/v1/crawl/crawl_1":
			statuses++
			if statuses == 1 {
				return ok(map[string]any{"id": "crawl_1", "status": "running"})
			}
			return ok(map[string]any{"id": "crawl_1", "status": "completed", "total": 3, "completed": 3})
		case r.Path == "/v1/crawl/crawl_1/pages" && !strings.Contains(r.RawQuery, "cursor="):
			return ok(map[string]any{
				"pages": []any{map[string]any{"markdown": "one"}, map[string]any{"markdown": "two"}},
				"next":  "https://api.example.com/v1/crawl/crawl_1/pages?cursor=abc%2B1&limit=50",
			})
		case r.Path == "/v1/crawl/crawl_1/pages":
			return ok(map[string]any{"pages": []any{map[string]any{"markdown": "three"}}})
		}
		return fail(404, "JOB_NOT_FOUND", "unexpected "+r.Method+" "+r.Path, nil)
	})

	docs, err := c.CrawlAndWait(ctx, "https://example.com/", Options{"limit": 3}, &WaitOptions{PollInterval: time.Millisecond, MaxWait: 5 * time.Second})
	if err != nil {
		t.Fatal(err)
	}
	var got []string
	for _, d := range docs {
		got = append(got, d.Markdown)
	}
	if !reflect.DeepEqual(got, []string{"one", "two", "three"}) {
		t.Errorf("documents = %v", got)
	}
	reqs := f.requests()
	if len(reqs) != 5 {
		t.Fatalf("requests = %d, want 5 (crawl, 2 status, 2 pages)", len(reqs))
	}
	if body := jsonBody(t, reqs[0]); body["limit"] != 3.0 || body["url"] != "https://example.com/" {
		t.Errorf("crawl body = %v", body)
	}
	if q := reqs[4].RawQuery; !strings.Contains(q, "cursor=abc%2B1") || !strings.Contains(q, "limit=50") {
		t.Errorf("second page query = %q", q)
	}
}

func TestCrawlAndWaitTimesOut(t *testing.T) {
	c, _ := serve(t, func(_ int, r recorded) reply {
		if r.Method == "POST" {
			return ok(map[string]any{"id": "crawl_2", "status": "queued"})
		}
		return ok(map[string]any{"id": "crawl_2", "status": "running"})
	})
	_, err := c.CrawlAndWait(ctx, "https://example.com/", nil, &WaitOptions{PollInterval: 5 * time.Millisecond, MaxWait: 30 * time.Millisecond})
	e := asAPIError(t, err)
	if e.Code != CodeTimeout || e.Message != "Crawl crawl_2 did not finish within 0.03s" {
		t.Errorf("error = %+v", e)
	}
}

// -- 12. engine timeout widens the HTTP deadline ------------------------------

func TestHTTPTimeoutFor(t *testing.T) {
	cases := []struct {
		name   string
		body   map[string]any
		client time.Duration
		want   time.Duration
	}{
		{"a larger engine timeout widens the deadline", map[string]any{"timeout": 120000}, 60 * time.Second, 130 * time.Second},
		{"a decoded float works too", map[string]any{"timeout": 120000.0}, 60 * time.Second, 130 * time.Second},
		{"the client default is never narrowed", map[string]any{"timeout": 5000}, 120 * time.Second, 120 * time.Second},
		{"no engine timeout", map[string]any{}, 120 * time.Second, 120 * time.Second},
		{"another field", map[string]any{"query": "widgets"}, 120 * time.Second, 120 * time.Second},
		{"a non-numeric timeout is ignored", map[string]any{"timeout": "soon"}, 120 * time.Second, 120 * time.Second},
	}
	for _, tc := range cases {
		if got := httpTimeoutFor(tc.body, tc.client); got != tc.want {
			t.Errorf("%s: got %s, want %s", tc.name, got, tc.want)
		}
	}
}

// -- 13. parse ----------------------------------------------------------------

func readUpload(t *testing.T, r recorded) (filename string, content string) {
	t.Helper()
	mediaType, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || mediaType != "multipart/form-data" {
		t.Fatalf("Content-Type = %q", r.Header.Get("Content-Type"))
	}
	reader := multipart.NewReader(strings.NewReader(string(r.Body)), params["boundary"])
	part, err := reader.NextPart()
	if err != nil {
		t.Fatal(err)
	}
	if part.FormName() != "file" {
		t.Errorf("part name = %q, want file", part.FormName())
	}
	data, _ := io.ReadAll(part)
	if _, err := reader.NextPart(); err != io.EOF {
		t.Errorf("more than one part")
	}
	return part.FileName(), string(data)
}

func TestParseContentUploadsMultipart(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"markdown": "# Notes", "kind": "txt"})))
	out, err := c.Parse(ctx, ParseInput{Content: []byte("hello\x00world"), Filename: "notes.txt"})
	if err != nil {
		t.Fatal(err)
	}
	if out["markdown"] != "# Notes" {
		t.Errorf("out = %v", out)
	}
	r := f.last(t)
	if r.Method != "POST" || r.Path != "/v1/parse" {
		t.Errorf("got %s %s", r.Method, r.Path)
	}
	name, content := readUpload(t, r)
	if name != "notes.txt" || content != "hello\x00world" {
		t.Errorf("upload %q %q", name, content)
	}

	if _, err := c.Parse(ctx, ParseInput{Content: []byte("%PDF")}); err != nil {
		t.Fatal(err)
	}
	if name, _ := readUpload(t, f.last(t)); name != "document" {
		t.Errorf("default filename = %q", name)
	}
}

func TestParsePathUploadsTheFile(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"markdown": "x"})))
	path := filepath.Join(t.TempDir(), "report.pdf")
	if err := os.WriteFile(path, []byte("%PDF-1.7 binary \xff"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Parse(ctx, ParseInput{Path: path}); err != nil {
		t.Fatal(err)
	}
	name, content := readUpload(t, f.last(t))
	if name != "report.pdf" || content != "%PDF-1.7 binary \xff" {
		t.Errorf("upload %q %q", name, content)
	}

	_, err := c.Parse(ctx, ParseInput{Path: filepath.Join(t.TempDir(), "missing.pdf")})
	if e := asAPIError(t, err); e.Code != CodeInvalidRequest || !errors.Is(err, os.ErrNotExist) {
		t.Errorf("missing file: %v", err)
	}
}

func TestParseURLReadsThroughScrape(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{
		"markdown": "# Paper",
		"metadata": map[string]any{"sourceURL": "https://example.com/final.pdf", "title": "Paper"},
		"cost":     map[string]any{"tier": "http"},
	})))
	out, err := c.Parse(ctx, ParseInput{URL: "https://example.com/paper.pdf"})
	if err != nil {
		t.Fatal(err)
	}
	r := f.last(t)
	if r.Path != "/v1/scrape" {
		t.Errorf("path = %q", r.Path)
	}
	want := map[string]any{"url": "https://example.com/paper.pdf", "formats": []any{"markdown"}, "parsers": []any{"pdf"}}
	if got := jsonBody(t, r); !reflect.DeepEqual(got, want) {
		t.Errorf("body = %v", got)
	}
	if out["markdown"] != "# Paper" || out["url"] != "https://example.com/final.pdf" || out["kind"] != "url" {
		t.Errorf("out = %v", out)
	}
	if meta, _ := out["metadata"].(map[string]any); meta["title"] != "Paper" {
		t.Errorf("metadata = %v", out["metadata"])
	}
	if cost, _ := out["cost"].(map[string]any); cost["tier"] != "http" {
		t.Errorf("cost = %v", out["cost"])
	}
}

func TestParseRefusesBadInput(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{})))
	_, err := c.Parse(ctx, ParseInput{URL: "https://example.com/Letter.DOCX?dl=1"})
	if e := asAPIError(t, err); e.Message != "A Word document is read from a file, not a URL: download it and pass a path." {
		t.Errorf("docx: %v", err)
	}
	for _, in := range []ParseInput{{}, {URL: "https://example.com/a.pdf", Content: []byte("x")}} {
		_, err := c.Parse(ctx, in)
		if e := asAPIError(t, err); e.Code != CodeInvalidRequest || e.Message != "parse takes exactly one of url, path or content" {
			t.Errorf("input %+v: %v", in, err)
		}
	}
	if len(f.requests()) != 0 {
		t.Error("a refused parse sent a request")
	}
}

// -- 14. monitors -------------------------------------------------------------

func TestMonitors(t *testing.T) {
	c, f := serve(t, func(_ int, r recorded) reply {
		switch {
		case r.Method == "GET" && r.Path == "/v1/monitor":
			return ok(map[string]any{"monitors": []any{map[string]any{"id": "m1"}, map[string]any{"id": "m2"}}})
		case r.Method == "GET" && strings.HasSuffix(r.Path, "/checks"):
			return ok(map[string]any{"checks": []any{map[string]any{"id": "k1"}}})
		case r.Method == "DELETE":
			return ok(nil)
		}
		return ok(map[string]any{"id": "m1"})
	})

	if _, err := c.CreateMonitor(ctx, "Pricing", []string{"https://example.com/pricing"}, Options{"intervalMinutes": 60}); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{"name": "Pricing", "urls": []any{"https://example.com/pricing"}, "intervalMinutes": 60.0}
	if got := jsonBody(t, f.last(t)); !reflect.DeepEqual(got, want) {
		t.Errorf("one url: body = %v", got)
	}

	if _, err := c.CreateMonitor(ctx, "Two", []string{"https://a.example/", "https://b.example/"}, nil); err != nil {
		t.Fatal(err)
	}
	body := jsonBody(t, f.last(t))
	if _, has := body["url"]; has || !reflect.DeepEqual(body["urls"], []any{"https://a.example/", "https://b.example/"}) {
		t.Errorf("list: body = %v", body)
	}

	list, err := c.Monitors(ctx)
	if err != nil || len(list) != 2 || list[1]["id"] != "m2" {
		t.Errorf("monitors %v err %v", list, err)
	}

	if err := c.DeleteMonitor(ctx, "m1"); err != nil {
		t.Fatal(err)
	}
	if r := f.last(t); r.Method != "DELETE" || r.Path != "/v1/monitor/m1" {
		t.Errorf("delete sent %s %s", r.Method, r.Path)
	}

	if _, err := c.RunMonitor(ctx, "m1"); err != nil {
		t.Fatal(err)
	}
	if r := f.last(t); r.Method != "POST" || r.Path != "/v1/monitor/m1/run" || string(r.Body) != "{}" {
		t.Errorf("run sent %s %s %s", r.Method, r.Path, r.Body)
	}

	checks, err := c.MonitorChecks(ctx, "m1", 0)
	if err != nil || len(checks) != 1 {
		t.Errorf("checks %v err %v", checks, err)
	}
	if q := f.last(t).RawQuery; q != "limit=20" {
		t.Errorf("checks query = %q", q)
	}
}

// -- 15. domain family --------------------------------------------------------

func TestDomainEndpoints(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"domain": "example.com"})))
	cases := []struct {
		call func() (map[string]any, error)
		path string
		body map[string]any
	}{
		{func() (map[string]any, error) { return c.Domain(ctx, "example.com", Options{"dns": false}) },
			"/v1/domain", map[string]any{"domain": "example.com", "dns": false}},
		{func() (map[string]any, error) {
			return c.DomainReport(ctx, "example.com", Options{"depth": "buyer", "snapshots": 6, "verifyLinks": 20})
		}, "/v1/domain/report", map[string]any{"domain": "example.com", "depth": "buyer", "snapshots": 6.0, "verifyLinks": 20.0}},
		{func() (map[string]any, error) {
			return c.DomainScreen(ctx, []string{"example.com", "example.io"}, Options{"dns": true})
		}, "/v1/domain/screen", map[string]any{"domains": []any{"example.com", "example.io"}, "dns": true}},
		{func() (map[string]any, error) {
			return c.DomainSnapshots(ctx, "example.com", Options{"years": []int{2014, 2019}, "snapshots": 6})
		}, "/v1/domain/history/snapshots", map[string]any{"domain": "example.com", "years": []any{2014.0, 2019.0}, "snapshots": 6.0}},
	}
	for _, tc := range cases {
		out, err := tc.call()
		if err != nil {
			t.Fatal(err)
		}
		if out["domain"] != "example.com" {
			t.Errorf("%s: out = %v", tc.path, out)
		}
		r := f.last(t)
		if r.Method != "POST" || r.Path != tc.path {
			t.Errorf("sent %s %s, want POST %s", r.Method, r.Path, tc.path)
		}
		if got := jsonBody(t, r); !reflect.DeepEqual(got, tc.body) {
			t.Errorf("%s: body = %v, want %v", tc.path, got, tc.body)
		}
	}
}

func TestPlatformEndpoints(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"platform": "shopify"})))
	calls := map[string]func() (map[string]any, error){
		"/v1/products": func() (map[string]any, error) { return c.Products(ctx, "https://store.example", nil) },
		"/v1/posts":    func() (map[string]any, error) { return c.Posts(ctx, "https://store.example", nil) },
		"/v1/company":  func() (map[string]any, error) { return c.Company(ctx, "https://store.example", nil) },
	}
	for path, call := range calls {
		if out, err := call(); err != nil || out["platform"] != "shopify" {
			t.Errorf("%s: out %v err %v", path, out, err)
		}
		r := f.last(t)
		if r.Path != path || jsonBody(t, r)["url"] != "https://store.example" {
			t.Errorf("sent %s %s", r.Path, r.Body)
		}
	}
}

// -- 16. crawlPages cursor ----------------------------------------------------

func TestCrawlPagesCursor(t *testing.T) {
	c, f := serve(t, func(n int, _ recorded) reply {
		if n == 0 {
			return ok(map[string]any{"pages": []any{map[string]any{"markdown": "a"}}, "next": "https://api.example.com/v1/crawl/c1/pages?cursor=eyJ%3D%3D"})
		}
		return ok(map[string]any{"pages": []any{}})
	})
	docs, next, err := c.CrawlPages(ctx, "c1", "", 10)
	if err != nil {
		t.Fatal(err)
	}
	if len(docs) != 1 || next != "eyJ==" {
		t.Errorf("docs %d next %q", len(docs), next)
	}
	if q := f.last(t).RawQuery; q != "limit=10" {
		t.Errorf("query = %q", q)
	}
	docs, next, err = c.CrawlPages(ctx, "c1", next, 0)
	if err != nil {
		t.Fatal(err)
	}
	if len(docs) != 0 || next != "" {
		t.Errorf("docs %d next %q", len(docs), next)
	}
	if q := f.last(t).RawQuery; q != "cursor=eyJ%3D%3D&limit=50" {
		t.Errorf("query = %q", q)
	}
}

// -- the rest of the surface --------------------------------------------------

func TestCrawlErrorsAndCancel(t *testing.T) {
	c, f := serve(t, func(_ int, r recorded) reply {
		if r.Method == "DELETE" {
			return ok(map[string]any{"id": "c1", "status": "cancelled"})
		}
		return ok(map[string]any{})
	})
	list, err := c.CrawlErrors(ctx, "c1")
	if err != nil || list == nil || len(list) != 0 {
		t.Errorf("errors %v err %v", list, err)
	}
	if p := f.last(t).Path; p != "/v1/crawl/c1/errors" {
		t.Errorf("path = %q", p)
	}
	job, err := c.CancelCrawl(ctx, "c1")
	if err != nil || !job.Finished || job.Status != "cancelled" || job.Cost == nil {
		t.Errorf("job %+v err %v", job, err)
	}
}

func TestBatch(t *testing.T) {
	c, f := serve(t, func(_ int, r recorded) reply {
		if strings.HasSuffix(r.Path, "/pages") {
			return ok(map[string]any{"pages": []any{map[string]any{"markdown": "p"}}})
		}
		return ok(map[string]any{"id": "b1", "status": "running", "total": 2})
	})
	job, err := c.BatchScrape(ctx, []string{"https://a.example/1", "https://b.example/2"}, Options{"maxConcurrency": 10})
	if err != nil || job.ID != "b1" || job.Total != 2 {
		t.Fatalf("job %+v err %v", job, err)
	}
	r := f.last(t)
	if r.Path != "/v1/batch/scrape" || !reflect.DeepEqual(jsonBody(t, r)["urls"], []any{"https://a.example/1", "https://b.example/2"}) {
		t.Errorf("sent %s %s", r.Path, r.Body)
	}
	if _, err := c.BatchStatus(ctx, "b1"); err != nil || f.last(t).Path != "/v1/batch/b1" {
		t.Errorf("status err %v path %s", err, f.last(t).Path)
	}
	docs, next, err := c.BatchPages(ctx, "b1", "", 0)
	if err != nil || len(docs) != 1 || next != "" || f.last(t).Path != "/v1/batch/b1/pages" {
		t.Errorf("pages %d next %q err %v", len(docs), next, err)
	}
}

func TestMapReturnsLinks(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"links": []any{
		map[string]any{"url": "https://example.com/pricing", "title": "Pricing", "source": "sitemap"},
		"https://example.com/bare",
	}})))
	links, err := c.Map(ctx, "https://example.com/", Options{"limit": 100})
	if err != nil {
		t.Fatal(err)
	}
	want := []MapLink{{URL: "https://example.com/pricing", Title: "Pricing", Source: "sitemap"}, {URL: "https://example.com/bare"}}
	if !reflect.DeepEqual(links, want) {
		t.Errorf("links = %+v", links)
	}
	if body := jsonBody(t, f.last(t)); body["limit"] != 100.0 {
		t.Errorf("body = %v", body)
	}
}

func TestSearch(t *testing.T) {
	c, f := serve(t, always(ok(map[string]any{"results": []any{}})))
	out, err := c.Search(ctx, "web scraping", Options{"limit": 5})
	if err != nil || out["results"] == nil {
		t.Fatalf("out %v err %v", out, err)
	}
	want := map[string]any{"query": "web scraping", "limit": 5.0}
	if got := jsonBody(t, f.last(t)); !reflect.DeepEqual(got, want) {
		t.Errorf("body = %v", got)
	}
}
