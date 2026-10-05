package snoopscan

import (
	"encoding/json"
	"strconv"
)

// Options holds a request's optional fields. Keys are the API's own names
// (camelCase: "formats", "onlyMainContent", "limit", "scrapeOptions",
// "intervalMinutes", "webhook" ...), merged into the JSON body as they are,
// so an existing request body works unchanged. nil is fine.
type Options map[string]any

// Cost is what a request actually cost to produce. Failed requests carry no
// cost. The JSON tags are the API's own snake_case keys.
type Cost struct {
	Tier           string   `json:"tier,omitempty"`
	TiersAttempted []string `json:"tiers_attempted"`
	ProxyUsed      bool     `json:"proxy_used"`
	ProxyType      string   `json:"proxy_type,omitempty"`
	ProxyBytes     int64    `json:"proxy_bytes"`
	BrowserMs      int64    `json:"browser_ms"`
	ExtractionPath string   `json:"extraction_path,omitempty"`
	Cached         bool     `json:"cached"`
}

func costFromMap(m map[string]any) Cost {
	return Cost{
		Tier:           asString(m["tier"]),
		TiersAttempted: asStrings(m["tiers_attempted"]),
		ProxyUsed:      asBool(m["proxy_used"]),
		ProxyType:      asString(m["proxy_type"]),
		ProxyBytes:     int64(asFloat(m["proxy_bytes"])),
		BrowserMs:      int64(asFloat(m["browser_ms"])),
		ExtractionPath: asString(m["extraction_path"]),
		Cached:         asBool(m["cached"]),
	}
}

// Document is a fetched, extracted page: a scrape result or one crawl or
// batch page. The typed fields are a curated view; Raw keeps the payload
// exactly as it arrived, so anything the API adds later is never lost.
type Document struct {
	Markdown string         `json:"markdown,omitempty"`
	HTML     string         `json:"html,omitempty"`
	RawHTML  string         `json:"rawHtml,omitempty"`
	Links    []string       `json:"links"`
	JSON     map[string]any `json:"json,omitempty"`
	Metadata map[string]any `json:"metadata"`
	Cost     Cost           `json:"cost"`
	Raw      map[string]any `json:"-"`
}

func documentFromMap(data map[string]any) *Document {
	if data == nil {
		data = map[string]any{}
	}
	doc := &Document{
		Markdown: asString(data["markdown"]),
		HTML:     asString(data["html"]),
		RawHTML:  asString(data["rawHtml"]),
		Links:    asStrings(data["links"]),
		Metadata: asMap(data["metadata"]),
		Cost:     costFromMap(asMap(data["cost"])),
		Raw:      data,
	}
	if j, ok := data["json"].(map[string]any); ok {
		doc.JSON = j
	}
	return doc
}

// Title is metadata.title, or "" when absent.
func (d *Document) Title() string { return asString(d.Metadata["title"]) }

// URL is metadata.url, or "" when absent.
func (d *Document) URL() string { return asString(d.Metadata["url"]) }

// PageType is metadata.pageType, or "unknown" when absent.
func (d *Document) PageType() string {
	if t := asString(d.Metadata["pageType"]); t != "" {
		return t
	}
	return "unknown"
}

// WordCount is metadata.wordCount, or 0 when absent.
func (d *Document) WordCount() int { return int(asFloat(d.Metadata["wordCount"])) }

// ExtractionConfidence is metadata.extractionConfidence, from 0 to 1 (0 when
// absent). Treat anything below 0.5 as suspect and cross-check it.
func (d *Document) ExtractionConfidence() float64 {
	return asFloat(d.Metadata["extractionConfidence"])
}

// IsSuspect reports whether ExtractionConfidence is below 0.5.
func (d *Document) IsSuspect() bool { return d.ExtractionConfidence() < 0.5 }

// CrawlJob is the state of a crawl or batch job.
type CrawlJob struct {
	ID        string
	Status    string
	Total     int
	Completed int
	Failed    int
	// Cost is the job's running cost. Never nil.
	Cost map[string]any
	// Finished is true once the job has stopped: completed, failed or cancelled.
	Finished bool
	// Raw is the payload as it arrived.
	Raw map[string]any
}

func crawlJobFromMap(data map[string]any) *CrawlJob {
	if data == nil {
		data = map[string]any{}
	}
	status := asString(data["status"])
	return &CrawlJob{
		ID:        asString(data["id"]),
		Status:    status,
		Total:     int(asFloat(data["total"])),
		Completed: int(asFloat(data["completed"])),
		Failed:    int(asFloat(data["failed"])),
		Cost:      asMap(data["cost"]),
		Finished:  isFinished(status),
		Raw:       data,
	}
}

func isFinished(status string) bool {
	return status == "completed" || status == "failed" || status == "cancelled"
}

// MapLink is one URL found by [Client.Map], with its title and where it was
// found (for example "sitemap").
type MapLink struct {
	URL    string `json:"url"`
	Title  string `json:"title,omitempty"`
	Source string `json:"source,omitempty"`
}

// -- loose conversions from decoded JSON ---------------------------------

func asString(v any) string {
	s, _ := v.(string)
	return s
}

func asBool(v any) bool {
	b, _ := v.(bool)
	return b
}

func asFloat(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case float32:
		return float64(n)
	case int:
		return float64(n)
	case int64:
		return float64(n)
	case json.Number:
		f, _ := n.Float64()
		return f
	case string:
		f, _ := strconv.ParseFloat(n, 64)
		return f
	}
	return 0
}

// asMap returns v as a map, or an empty (non-nil) map.
func asMap(v any) map[string]any {
	if m, ok := v.(map[string]any); ok && m != nil {
		return m
	}
	return map[string]any{}
}

// asMaps returns the objects in a JSON array, or an empty (non-nil) slice.
func asMaps(v any) []map[string]any {
	list, _ := v.([]any)
	out := make([]map[string]any, 0, len(list))
	for _, item := range list {
		if m, ok := item.(map[string]any); ok {
			out = append(out, m)
		}
	}
	return out
}

// asStrings returns the strings in a JSON array, or an empty (non-nil) slice.
func asStrings(v any) []string {
	list, _ := v.([]any)
	out := make([]string, 0, len(list))
	for _, item := range list {
		if s, ok := item.(string); ok {
			out = append(out, s)
		}
	}
	return out
}
