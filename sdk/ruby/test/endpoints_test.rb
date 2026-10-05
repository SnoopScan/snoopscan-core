# frozen_string_literal: true

require "tmpdir"
require_relative "test_helper"

class EndpointsTest < SnoopScanTest
  SCRAPE_PAYLOAD = {
    "markdown" => "# Example",
    "html" => "<h1>Example</h1>",
    "links" => ["https://example.com/a"],
    "metadata" => {
      "title" => "Example Domain", "url" => "https://example.com/", "pageType" => "article",
      "wordCount" => 120, "extractionConfidence" => 0.3
    },
    "cost" => { "tier" => "http", "tiers_attempted" => %w[cache http], "proxy_used" => false, "proxy_bytes" => 0,
                "browser_ms" => 0, "cached" => false },
    "somethingNew" => { "kept" => true }
  }.freeze

  def test_scrape_posts_the_url_and_options_and_parses_a_document
    @server.ok(SCRAPE_PAYLOAD)
    page = client.scrape("https://example.com", onlyMainContent: true, formats: %w[markdown html])
    request = requests.first

    assert_equal "POST", request.method
    assert_equal "/v1/scrape", request.path
    assert_equal "Bearer sk_test", request.header("Authorization")
    assert_equal({ "url" => "https://example.com", "onlyMainContent" => true, "formats" => %w[markdown html] },
                 request.json)

    assert_equal "# Example", page.markdown
    assert_equal "<h1>Example</h1>", page.html
    assert_nil page.raw_html
    assert_equal ["https://example.com/a"], page.links
    assert_equal "Example Domain", page.title
    assert_equal "https://example.com/", page.url
    assert_equal "article", page.page_type
    assert_equal 120, page.word_count
    assert_in_delta 0.3, page.extraction_confidence
    assert_predicate page, :suspect?
    assert_equal "http", page.cost.tier
    assert_equal %w[cache http], page.cost.tiers_attempted
    refute page.cost.proxy_used
    assert_nil page.cost.proxy_type
    assert_equal({ "kept" => true }, page.raw["somethingNew"])
  end

  def test_a_bare_document_has_safe_defaults
    page = SnoopScan::Document.from_payload({})

    assert_equal "unknown", page.page_type
    assert_equal 0, page.word_count
    assert_equal [], page.links
    assert_equal({}, page.metadata)
    assert_nil page.cost.tier
    assert_equal [], page.cost.tiers_attempted
    assert_predicate page, :suspect?
  end

  def test_crawl_pages_returns_the_next_cursor_parsed_from_next
    @server.ok({ "pages" => [SCRAPE_PAYLOAD], "next" => "https://api.snoopscan.com/v1/crawl/j1/pages?limit=50&cursor=abc%3D%3D" })
    @server.ok({ "pages" => [SCRAPE_PAYLOAD] })
    documents, cursor = client.crawl_pages("j1")
    last, none = client.crawl_pages("j1", cursor: cursor, limit: 10)

    assert_equal 1, documents.size
    assert_equal "abc==", cursor
    assert_equal 1, last.size
    assert_nil none
    assert_equal "limit=50", requests[0].query
    assert_equal "limit=10&cursor=abc%3D%3D", requests[1].query
  end

  def test_crawl_and_wait_polls_then_reads_every_page
    @server.ok({ "id" => "job_1", "status" => "scraping" })
    @server.ok({ "id" => "job_1", "status" => "scraping", "total" => 2, "completed" => 1 })
    @server.ok({ "id" => "job_1", "status" => "completed", "total" => 2, "completed" => 2 })
    @server.ok({ "pages" => [SCRAPE_PAYLOAD], "next" => "http://x/v1/crawl/job_1/pages?cursor=c2" })
    @server.ok({ "pages" => [SCRAPE_PAYLOAD.merge("markdown" => "second")] })

    documents = client.crawl_and_wait("https://example.com", poll_interval: 0.01, limit: 5)

    assert_equal ["# Example", "second"], documents.map(&:markdown)
    assert_equal({ "url" => "https://example.com", "limit" => 5 }, requests[0].json)
    assert_equal %w[/v1/crawl /v1/crawl/job_1 /v1/crawl/job_1 /v1/crawl/job_1/pages /v1/crawl/job_1/pages],
                 requests.map(&:path)
    refute_includes requests[3].query, "cursor="
    assert_includes requests[4].query, "cursor=c2"
  end

  def test_crawl_and_wait_times_out
    @server.ok({ "id" => "job_9", "status" => "scraping" })
    5.times { @server.ok({ "id" => "job_9", "status" => "scraping" }) }
    snoop = SnoopScan::Client.new(api_key: "k", base_url: @server.url)
    error = assert_raises(SnoopScan::Error) { snoop.crawl_and_wait("https://example.com", poll_interval: 0.05, max_wait: 0.1) }

    assert_equal "TIMEOUT", error.code
    assert_equal "Crawl job_9 did not finish within 0.1s", error.api_message
  end

  def test_crawl_errors_cancel_and_path_escaping
    @server.ok({ "errors" => [{ "url" => "https://example.com/x", "code" => "BLOCKED" }] })
    @server.ok({})
    @server.ok({ "id" => "a b/c", "status" => "cancelled" })

    assert_equal "BLOCKED", client.crawl_errors("a b/c").first["code"]
    assert_equal [], client.crawl_errors("j")
    job = client.cancel_crawl("a b/c")

    assert_predicate job, :finished?
    assert_equal "/v1/crawl/a%20b%2Fc/errors", requests[0].path
    assert_equal "DELETE", requests[2].method
    assert_equal "/v1/crawl/a%20b%2Fc", requests[2].path
  end

  def test_batch_scrape_status_and_pages
    @server.ok({ "id" => "b1", "status" => "scraping" })
    @server.ok({ "id" => "b1", "status" => "completed", "total" => 2, "completed" => 2 })
    @server.ok({ "pages" => [SCRAPE_PAYLOAD] })

    assert_equal "b1", client.batch_scrape(%w[https://a.example https://b.example], formats: ["markdown"]).id
    assert_predicate client.batch_status("b1"), :finished?
    documents, cursor = client.batch_pages("b1")

    assert_equal({ "urls" => %w[https://a.example https://b.example], "formats" => ["markdown"] }, requests[0].json)
    assert_equal %w[/v1/batch/scrape /v1/batch/b1 /v1/batch/b1/pages], requests.map(&:path)
    assert_equal 1, documents.size
    assert_nil cursor
  end

  def test_map_search_and_templates
    @server.ok({ "links" => [{ "url" => "https://example.com/a", "title" => "A", "source" => "sitemap" }] })
    @server.ok({ "results" => [] })
    @server.ok({ "templates" => [{ "name" => "product" }] })

    assert_equal "sitemap", client.map("https://example.com", limit: 100).first["source"]
    assert_equal({ "results" => [] }, client.search("widgets", limit: 3))
    assert_equal "product", client.templates.first["name"]
    assert_equal({ "url" => "https://example.com", "limit" => 100 }, requests[0].json)
    assert_equal({ "query" => "widgets", "limit" => 3 }, requests[1].json)
    assert_equal "GET", requests[2].method
  end

  def test_extract_with_a_template_sends_no_schema
    @server.ok([{ "url" => "https://shop.example/p", "data" => { "name" => "Mug" } }])
    rows = client.extract(["https://shop.example/p"], template: "product")

    assert_equal "Mug", rows.first["data"]["name"]
    assert_equal({ "urls" => ["https://shop.example/p"], "template" => "product" }, requests.first.json)
  end

  def test_extract_with_a_schema_and_prompt
    schema = { "type" => "object", "properties" => { "price" => { "type" => "number" } } }
    @server.ok([])
    client.extract(["https://shop.example/p"], schema, "the sale price", agent: false)

    assert_equal({ "urls" => ["https://shop.example/p"], "agent" => false, "schema" => schema, "prompt" => "the sale price" },
                 requests.first.json)
  end

  def test_extract_with_both_or_neither_raises_before_any_request
    both = assert_raises(ArgumentError) { client.extract(["https://a.example"], { "type" => "object" }, template: "product") }
    assert_raises(ArgumentError) { client.extract(["https://a.example"]) }

    assert_equal "give either schema or template, not both and not neither: a template IS a schema", both.message
    assert_empty requests
  end

  def test_parse_content_is_a_multipart_upload_with_a_file_part
    @server.ok({ "markdown" => "hello", "kind" => "txt" })
    result = client.parse(content: "hello world", filename: "notes.txt")
    request = requests.first

    assert_equal "hello", result["markdown"]
    assert_equal "/v1/parse", request.path
    assert_match %r{\Amultipart/form-data; boundary=\S+\z}, request.header("Content-Type")
    assert_includes request.body, 'Content-Disposition: form-data; name="file"; filename="notes.txt"'
    assert_includes request.body, "hello world"
  end

  def test_parse_default_filenames_and_path
    @server.ok({})
    @server.ok({})
    @server.ok({})
    client.parse(content: "text")
    client.parse(content: "%PDF-1.7\xFF".b)
    path = File.join(Dir.tmpdir, "snoopscan-parse-test.pdf")
    File.binwrite(path, "%PDF-1.4\x00\x01".b)
    begin
      client.parse(path: path)
    ensure
      File.delete(path)
    end

    assert_includes requests[0].body, 'filename="document.txt"'
    assert_includes requests[1].body, 'filename="document"'
    assert_includes requests[2].body, 'filename="snoopscan-parse-test.pdf"'
    assert_includes requests[2].body.b, "%PDF-1.4\x00\x01".b
  end

  def test_parse_url_scrapes_with_the_pdf_parser_and_reshapes
    @server.ok({ "markdown" => "# Report", "metadata" => { "sourceURL" => "https://example.com/r.pdf", "title" => "R" },
                 "cost" => { "tier" => "http" } })
    result = client.parse(url: "https://example.com/r.pdf")

    assert_equal "/v1/scrape", requests.first.path
    assert_equal({ "url" => "https://example.com/r.pdf", "formats" => ["markdown"], "parsers" => ["pdf"] }, requests.first.json)
    assert_equal({ "markdown" => "# Report", "url" => "https://example.com/r.pdf", "kind" => "url",
                   "metadata" => { "sourceURL" => "https://example.com/r.pdf", "title" => "R" },
                   "cost" => { "tier" => "http" } }, result)
  end

  def test_parse_refuses_a_docx_url_and_wrong_input_counts
    docx = assert_raises(ArgumentError) { client.parse(url: "https://example.com/Letter.DOCX?dl=1") }
    none = assert_raises(ArgumentError) { client.parse }
    assert_raises(ArgumentError) { client.parse(url: "https://example.com/a.pdf", content: "x") }

    assert_equal "A Word document is read from a file, not a URL: download it and pass a path.", docx.message
    assert_equal "parse takes exactly one of url, path or content", none.message
    assert_empty requests
  end

  def test_platforms_company_and_domain
    4.times { @server.ok({ "ok" => true }) }
    client.products("https://store.example", limit: 10)
    client.posts("https://blog.example")
    client.company("acme.com", contacts: false)
    client.domain("acme.com", backlinks: false)

    assert_equal %w[/v1/products /v1/posts /v1/company /v1/domain], requests.map(&:path)
    assert_equal({ "url" => "https://store.example", "limit" => 10 }, requests[0].json)
    assert_equal({ "url" => "acme.com", "contacts" => false }, requests[2].json)
    assert_equal({ "domain" => "acme.com", "backlinks" => false }, requests[3].json)
  end

  def test_domain_report_screen_and_snapshots
    3.times { @server.ok({ "ok" => true }) }
    client.domain_report("acme.com", depth: "buyer", verifyLinks: true)
    client.domain_screen(%w[acme.com acme.net], dns: true)
    client.domain_snapshots("acme.com", years: [2019, 2020])

    assert_equal %w[/v1/domain/report /v1/domain/screen /v1/domain/history/snapshots], requests.map(&:path)
    assert_equal({ "domain" => "acme.com", "depth" => "buyer", "verifyLinks" => true }, requests[0].json)
    assert_equal({ "domains" => %w[acme.com acme.net], "dns" => true }, requests[1].json)
    assert_equal({ "domain" => "acme.com", "years" => [2019, 2020] }, requests[2].json)
  end

  def test_monitors
    @server.ok({ "id" => "m1" })
    @server.ok({ "id" => "m2" })
    @server.ok({ "monitors" => [{ "id" => "m1" }] })
    @server.ok({ "id" => "m1" })
    @server.ok({ "counts" => {} })
    @server.ok({ "checks" => [{ "id" => "c1" }] })
    @server.ok({ "deleted" => true })

    client.create_monitor("Pricing", "https://example.com/pricing", intervalMinutes: 60)
    client.create_monitor("Docs", ["https://example.com/a", "https://example.com/b"])
    monitors = client.monitors
    client.monitor("m1")
    client.run_monitor("m1")
    checks = client.monitor_checks("m1", limit: 5)
    result = client.delete_monitor("m1")

    assert_equal({ "name" => "Pricing", "intervalMinutes" => 60, "url" => "https://example.com/pricing" }, requests[0].json)
    assert_equal({ "name" => "Docs", "urls" => ["https://example.com/a", "https://example.com/b"] }, requests[1].json)
    assert_equal [{ "id" => "m1" }], monitors
    assert_equal ["GET", "/v1/monitor/m1"], [requests[3].method, requests[3].path]
    assert_equal ["POST", "/v1/monitor/m1/run", {}], [requests[4].method, requests[4].path, requests[4].json]
    assert_equal [{ "id" => "c1" }], checks
    assert_equal "limit=5", requests[5].query
    assert_equal ["DELETE", "/v1/monitor/m1"], [requests[6].method, requests[6].path]
    assert_nil result
  end
end
