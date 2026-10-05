package snoopscan_test

import (
	"context"
	"errors"
	"fmt"
	"log"
	"time"

	snoopscan "github.com/SnoopScan/snoopscan-core/sdk/go"
)

func Example() {
	ctx := context.Background()
	client, err := snoopscan.NewClient() // reads SNOOPSCAN_API_KEY
	if err != nil {
		log.Fatal(err)
	}

	page, err := client.Scrape(ctx, "https://example.com/", nil)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println(page.Title(), page.Cost.Tier)
	fmt.Println(page.Markdown)

	links, err := client.Map(ctx, "https://example.com/", snoopscan.Options{"limit": 100})
	if err != nil {
		log.Fatal(err)
	}
	for _, link := range links {
		fmt.Println(link.URL)
	}

	pages, err := client.CrawlAndWait(ctx, "https://example.com/", snoopscan.Options{"limit": 50}, nil)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println(len(pages), "pages")
}

func ExampleClient_Scrape_errors() {
	ctx := context.Background()
	client, err := snoopscan.NewClient(snoopscan.WithTimeout(60 * time.Second))
	if err != nil {
		log.Fatal(err)
	}

	_, err = client.Scrape(ctx, "https://example.com/", snoopscan.Options{"formats": []string{"markdown"}})
	var apiErr *snoopscan.Error
	switch {
	case err == nil:
		fmt.Println("scraped")
	case errors.As(err, &apiErr) && apiErr.IsBlocked():
		fmt.Println("the target refused us; retrying as-is will not help")
	case errors.As(err, &apiErr) && apiErr.Code == snoopscan.CodeFetchFailed:
		fmt.Println("the target could not be reached; retrying may help")
	case errors.As(err, &apiErr) && apiErr.Code == snoopscan.CodeInvalidRequest:
		fmt.Println("the request was wrong; fix it, do not retry")
	default:
		log.Fatal(err)
	}
}

func ExampleClient_Extract() {
	ctx := context.Background()
	client, err := snoopscan.NewClient()
	if err != nil {
		log.Fatal(err)
	}

	rows, err := client.Extract(ctx, snoopscan.ExtractParams{
		URLs:     []string{"https://shop.example/product/123"},
		Template: "product",
	})
	if err != nil {
		log.Fatal(err)
	}
	fmt.Println(rows[0]["data"])
}
