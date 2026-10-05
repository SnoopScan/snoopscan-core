// Package snoopscan is the Go client for SnoopScan, the web scraping API for
// AI agents.
//
// The method names follow the API's own verbs (Scrape, Crawl, Map, Extract,
// Search, plus a blocking CrawlAndWait), and option keys are the API's own
// camelCase names, passed through unchanged in an [Options] map. An existing
// request body therefore works as it is.
//
//	client, err := snoopscan.NewClient() // reads SNOOPSCAN_API_KEY
//	if err != nil {
//		log.Fatal(err)
//	}
//	page, err := client.Scrape(ctx, "https://example.com/", nil)
//	if err != nil {
//		log.Fatal(err)
//	}
//	fmt.Println(page.Markdown)
//
// Every failure the API reports, and every failure this client detects
// itself, is returned as a *[Error] carrying the API's machine-readable code.
// Use errors.As to reach it:
//
//	var apiErr *snoopscan.Error
//	if errors.As(err, &apiErr) && apiErr.IsBlocked() {
//		// the target refused the request; retrying as-is will not help
//	}
//
// Cancelling the context you pass in stops the call and returns the
// context's own error (context.Canceled or context.DeadlineExceeded).
package snoopscan
