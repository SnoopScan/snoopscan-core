package snoopscan

import (
	"context"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// Scrape fetches and extracts one URL: POST /v1/scrape with {url, ...opts}.
func (c *Client) Scrape(ctx context.Context, pageURL string, opts Options) (*Document, error) {
	data, err := c.postJSON(ctx, "/v1/scrape", merge(map[string]any{"url": pageURL}, opts), true)
	if err != nil {
		return nil, err
	}
	return documentFromMap(asMap(data)), nil
}

// Crawl starts a crawl and returns at once with the job: POST /v1/crawl.
// It is never retried after a 5xx, since a repeat could start a second crawl.
func (c *Client) Crawl(ctx context.Context, startURL string, opts Options) (*CrawlJob, error) {
	data, err := c.postJSON(ctx, "/v1/crawl", merge(map[string]any{"url": startURL}, opts), false)
	if err != nil {
		return nil, err
	}
	return crawlJobFromMap(asMap(data)), nil
}

// CrawlStatus returns a crawl job's progress: GET /v1/crawl/{id}.
func (c *Client) CrawlStatus(ctx context.Context, id string) (*CrawlJob, error) {
	return c.jobStatus(ctx, "/v1/crawl/", "crawl", id)
}

// CrawlPages returns one page of a crawl's results and the cursor for the
// next page, "" when there is none. limit <= 0 means 50. Results are
// paginated rather than inlined because a 10,000-page crawl must not arrive
// as a single JSON body.
func (c *Client) CrawlPages(ctx context.Context, id, cursor string, limit int) ([]*Document, string, error) {
	return c.jobPages(ctx, "/v1/crawl/", "crawl", id, cursor, limit)
}

// CrawlErrors returns the URLs a crawl could not fetch, with why:
// GET /v1/crawl/{id}/errors.
func (c *Client) CrawlErrors(ctx context.Context, id string) ([]map[string]any, error) {
	seg, err := segment("crawl", id)
	if err != nil {
		return nil, err
	}
	data, err := c.get(ctx, "/v1/crawl/"+seg+"/errors", nil)
	if err != nil {
		return nil, err
	}
	return asMaps(asMap(data)["errors"]), nil
}

// CancelCrawl stops a crawl: DELETE /v1/crawl/{id}.
func (c *Client) CancelCrawl(ctx context.Context, id string) (*CrawlJob, error) {
	seg, err := segment("crawl", id)
	if err != nil {
		return nil, err
	}
	data, err := c.del(ctx, "/v1/crawl/"+seg)
	if err != nil {
		return nil, err
	}
	return crawlJobFromMap(asMap(data)), nil
}

// WaitOptions tunes [Client.CrawlAndWait]. Zero fields take the defaults.
type WaitOptions struct {
	// PollInterval is the wait between status checks (default 3s).
	PollInterval time.Duration
	// MaxWait is how long to wait for the crawl to finish (default 900s).
	MaxWait time.Duration
}

// CrawlAndWait starts a crawl, polls until it finishes, then reads every
// page, following cursors. wait may be nil for the defaults. Past MaxWait
// it returns a TIMEOUT *Error; the crawl itself keeps running.
//
// Convenience only. For anything large, start the crawl with [Client.Crawl]
// and read pages as they arrive rather than holding the whole result in
// memory.
func (c *Client) CrawlAndWait(ctx context.Context, startURL string, opts Options, wait *WaitOptions) ([]*Document, error) {
	poll, maxWait := 3*time.Second, 900*time.Second
	if wait != nil {
		if wait.PollInterval > 0 {
			poll = wait.PollInterval
		}
		if wait.MaxWait > 0 {
			maxWait = wait.MaxWait
		}
	}
	job, err := c.Crawl(ctx, startURL, opts)
	if err != nil {
		return nil, err
	}
	deadline := time.Now().Add(maxWait)
	finished := false
	for time.Now().Before(deadline) {
		current, err := c.CrawlStatus(ctx, job.ID)
		if err != nil {
			return nil, err
		}
		if current.Finished {
			finished = true
			break
		}
		if err := sleep(ctx, min(poll, time.Until(deadline))); err != nil {
			return nil, err
		}
	}
	if !finished {
		return nil, newError(CodeTimeout, "Crawl "+job.ID+" did not finish within "+seconds(maxWait)+"s", nil)
	}

	documents := []*Document{}
	cursor := ""
	for {
		page, next, err := c.CrawlPages(ctx, job.ID, cursor, 0)
		if err != nil {
			return nil, err
		}
		documents = append(documents, page...)
		if next == "" {
			return documents, nil
		}
		cursor = next
	}
}

// BatchScrape scrapes many URLs as one job: POST /v1/batch/scrape. Poll it
// with [Client.BatchStatus] and read it with [Client.BatchPages]. Never
// retried after a 5xx, since a repeat could start a second job.
func (c *Client) BatchScrape(ctx context.Context, urls []string, opts Options) (*CrawlJob, error) {
	data, err := c.postJSON(ctx, "/v1/batch/scrape", merge(map[string]any{"urls": nonNil(urls)}, opts), false)
	if err != nil {
		return nil, err
	}
	return crawlJobFromMap(asMap(data)), nil
}

// BatchStatus returns a batch job's progress: GET /v1/batch/{id}.
func (c *Client) BatchStatus(ctx context.Context, id string) (*CrawlJob, error) {
	return c.jobStatus(ctx, "/v1/batch/", "batch", id)
}

// BatchPages returns one page of a batch's results and the next cursor, ""
// when there is none. limit <= 0 means 50.
func (c *Client) BatchPages(ctx context.Context, id, cursor string, limit int) ([]*Document, string, error) {
	return c.jobPages(ctx, "/v1/batch/", "batch", id, cursor, limit)
}

// Map discovers a site's URLs without fetching page bodies. Fast and cheap.
// POST /v1/map with {url, ...opts}.
func (c *Client) Map(ctx context.Context, siteURL string, opts Options) ([]MapLink, error) {
	data, err := c.postJSON(ctx, "/v1/map", merge(map[string]any{"url": siteURL}, opts), true)
	if err != nil {
		return nil, err
	}
	list, _ := asMap(data)["links"].([]any)
	links := make([]MapLink, 0, len(list))
	for _, item := range list {
		switch v := item.(type) {
		case map[string]any:
			links = append(links, MapLink{URL: asString(v["url"]), Title: asString(v["title"]), Source: asString(v["source"])})
		case string:
			links = append(links, MapLink{URL: v})
		}
	}
	return links, nil
}

// Search searches the web: POST /v1/search with {query, ...opts}.
func (c *Client) Search(ctx context.Context, query string, opts Options) (map[string]any, error) {
	data, err := c.postJSON(ctx, "/v1/search", merge(map[string]any{"query": query}, opts), true)
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}

// ExtractParams is the input to [Client.Extract]. Give exactly one of
// Schema or Template: a template IS a schema, and silently picking one
// would return fields you did not ask for.
type ExtractParams struct {
	URLs []string
	// Schema is your own JSON schema for the fields.
	Schema map[string]any
	// Template is a named template such as "product" or "article";
	// [Client.Templates] lists them.
	Template string
	// Prompt optionally guides the extraction.
	Prompt string
	// Options holds any other request fields.
	Options Options
}

// Extract pulls structured fields from pages: POST /v1/extract. Each row is
// {url, data, confidence, error}. Output is validated before it is returned,
// so a row with an error means the page genuinely lacked the fields, not
// that the request should be retried.
func (c *Client) Extract(ctx context.Context, params ExtractParams) ([]map[string]any, error) {
	if (params.Schema == nil) == (params.Template == "") {
		return nil, newError(CodeInvalidRequest,
			"give either schema or template, not both and not neither: a template IS a schema", nil)
	}
	body := merge(map[string]any{"urls": nonNil(params.URLs)}, params.Options)
	if params.Schema != nil {
		body["schema"] = params.Schema
	}
	if params.Template != "" {
		body["template"] = params.Template
	}
	if params.Prompt != "" {
		body["prompt"] = params.Prompt
	}
	data, err := c.postJSON(ctx, "/v1/extract", body, true)
	if err != nil {
		return nil, err
	}
	return asMaps(data), nil
}

// Templates lists the named extraction templates this deployment offers,
// with their fields: GET /v1/templates.
func (c *Client) Templates(ctx context.Context) ([]map[string]any, error) {
	data, err := c.get(ctx, "/v1/templates", nil)
	if err != nil {
		return nil, err
	}
	return asMaps(asMap(data)["templates"]), nil
}

// -- shared by crawl and batch ---------------------------------------------

func (c *Client) jobStatus(ctx context.Context, prefix, what, id string) (*CrawlJob, error) {
	seg, err := segment(what, id)
	if err != nil {
		return nil, err
	}
	data, err := c.get(ctx, prefix+seg, nil)
	if err != nil {
		return nil, err
	}
	return crawlJobFromMap(asMap(data)), nil
}

func (c *Client) jobPages(ctx context.Context, prefix, what, id, cursor string, limit int) ([]*Document, string, error) {
	seg, err := segment(what, id)
	if err != nil {
		return nil, "", err
	}
	if limit <= 0 {
		limit = 50
	}
	query := url.Values{"limit": {strconv.Itoa(limit)}}
	if cursor != "" {
		query.Set("cursor", cursor)
	}
	data, err := c.get(ctx, prefix+seg+"/pages", query)
	if err != nil {
		return nil, "", err
	}
	payload := asMap(data)
	rows := asMaps(payload["pages"])
	documents := make([]*Document, 0, len(rows))
	for _, row := range rows {
		documents = append(documents, documentFromMap(row))
	}
	return documents, nextCursor(asString(payload["next"])), nil
}

// nextCursor takes the cursor query parameter from a "next" URL, decoded.
func nextCursor(next string) string {
	if next == "" {
		return ""
	}
	if u, err := url.Parse(next); err == nil {
		return u.Query().Get("cursor")
	}
	// An unparseable link: take what follows cursor= as best we can.
	_, after, found := strings.Cut(next, "cursor=")
	if !found {
		return ""
	}
	after, _, _ = strings.Cut(after, "&")
	if decoded, err := url.QueryUnescape(after); err == nil {
		return decoded
	}
	return after
}

// nonNil keeps a nil slice from encoding as JSON null.
func nonNil(list []string) []string {
	if list == nil {
		return []string{}
	}
	return list
}
