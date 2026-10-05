package snoopscan

import "context"

// Products returns every product a store publishes, from its own platform
// endpoint (Shopify, WooCommerce, Squarespace, Magento): POST /v1/products.
// The result is {platform, total, products, pages_fetched, cost}.
func (c *Client) Products(ctx context.Context, storeURL string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/products", merge(map[string]any{"url": storeURL}, opts))
}

// Posts returns a site's posts from its API (WordPress, Substack,
// Squarespace, Discourse) or its RSS/Atom feed: POST /v1/posts. The result
// is {platform, source, posts, cost}.
func (c *Client) Posts(ctx context.Context, siteURL string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/posts", merge(map[string]any{"url": siteURL}, opts))
}

// Company returns what a company's own site says about itself: firmographics
// plus, unless "contacts" is false, the emails, social links and contact
// form it publishes. POST /v1/company.
func (c *Client) Company(ctx context.Context, siteURL string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/company", merge(map[string]any{"url": siteURL}, opts))
}

// Domain returns what is known about a domain rather than a page:
// registration, DNS and backlinks, each opt-out ("registration", "dns",
// "backlinks" set to false). POST /v1/domain.
func (c *Client) Domain(ctx context.Context, domain string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/domain", merge(map[string]any{"domain": domain}, opts))
}

// DomainReport returns a buyer's report on a domain: POST /v1/domain/report.
// Options: "depth" (quick, buyer, deep), "snapshots", "verifyLinks".
// Hosted API only: a self-hosted engine does not have this endpoint.
func (c *Client) DomainReport(ctx context.Context, domain string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/domain/report", merge(map[string]any{"domain": domain}, opts))
}

// DomainScreen checks availability for up to 500 names in one call:
// POST /v1/domain/screen. Option: "dns".
// Hosted API only: a self-hosted engine does not have this endpoint.
func (c *Client) DomainScreen(ctx context.Context, domains []string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/domain/screen", merge(map[string]any{"domains": nonNil(domains)}, opts))
}

// DomainSnapshots reads the archived snapshots a report marked pending:
// POST /v1/domain/history/snapshots. Options: "years", "snapshots".
// Hosted API only: a self-hosted engine does not have this endpoint.
func (c *Client) DomainSnapshots(ctx context.Context, domain string, opts Options) (map[string]any, error) {
	return c.read(ctx, "/v1/domain/history/snapshots", merge(map[string]any{"domain": domain}, opts))
}

// read posts a request that only reads, so it is safe to retry.
func (c *Client) read(ctx context.Context, path string, body map[string]any) (map[string]any, error) {
	data, err := c.postJSON(ctx, path, body, true)
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}
