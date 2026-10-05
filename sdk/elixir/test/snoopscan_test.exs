defmodule SnoopScanTest do
  use ExUnit.Case, async: true

  import SnoopScan.TestHelpers

  alias SnoopScan.{Cost, CrawlJob, Document, Error}

  describe "scrape" do
    test "posts the url and options with the bearer header and parses a Document" do
      respond([
        ok(%{
          "markdown" => "# Example",
          "metadata" => %{
            "title" => "Example Domain",
            "url" => "https://example.com/",
            "pageType" => "article",
            "wordCount" => 42,
            "extractionConfidence" => 0.3
          },
          "cost" => %{"tier" => "http", "tiers_attempted" => ["http"], "proxy_bytes" => 12},
          "somethingNew" => %{"kept" => true}
        })
      ])

      {:ok, page} =
        SnoopScan.scrape(client(), "https://example.com/",
          formats: ["markdown"],
          onlyMainContent: true
        )

      assert [request] = requests()
      assert request.method == "POST"
      assert request.path == "/v1/scrape"
      assert request.headers["authorization"] == "Bearer sk_test"
      assert request.headers["user-agent"] == "snoopscan-elixir/0.1.0"
      assert request.headers["accept"] == "application/json"
      assert request.headers["content-type"] =~ "application/json"

      assert json_body(request) == %{
               "url" => "https://example.com/",
               "formats" => ["markdown"],
               "onlyMainContent" => true
             }

      assert %Document{markdown: "# Example"} = page
      assert Document.title(page) == "Example Domain"
      assert Document.url(page) == "https://example.com/"
      assert Document.page_type(page) == "article"
      assert Document.word_count(page) == 42
      assert Document.extraction_confidence(page) == 0.3
      assert Document.suspect?(page)
      assert %Cost{tier: "http", tiers_attempted: ["http"], proxy_bytes: 12} = page.cost
      assert page.cost.cached == false
      assert page.raw["somethingNew"] == %{"kept" => true}
    end

    test "takes options as a map and nested keyword lists become objects" do
      respond([ok(%{})])

      {:ok, page} =
        SnoopScan.scrape(client(), "https://example.com/", %{"maxTier" => "browser"})

      assert Document.page_type(page) == "unknown"
      assert Document.word_count(page) == 0
      assert Document.suspect?(page)
      assert page.links == [] and page.metadata == %{}

      assert json_body(hd(requests())) == %{
               "url" => "https://example.com/",
               "maxTier" => "browser"
             }

      respond([ok(%{"id" => "j1", "status" => "scraping"})])

      {:ok, _} =
        SnoopScan.crawl(client(), "https://example.com/", scrapeOptions: [formats: ["markdown"]])

      assert json_body(hd(requests()))["scrapeOptions"] == %{"formats" => ["markdown"]}
    end

    test "bang variant returns the document or raises the error" do
      respond([ok(%{"markdown" => "hi"})])
      assert %Document{markdown: "hi"} = SnoopScan.scrape!(client(), "https://example.com/")

      respond([fail(400, "INVALID_REQUEST", "bad url")])

      assert_raise Error, "INVALID_REQUEST: bad url", fn ->
        SnoopScan.scrape!(client(), "nope")
      end
    end
  end

  describe "errors" do
    test "an error envelope becomes an Error with code, message, detail and status" do
      respond([fail(502, "BLOCKED", "Target blocked us", %{"final_signal" => "challenge"})])

      assert {:error, %Error{} = error} = SnoopScan.scrape(client(), "https://example.com/")
      assert error.code == "BLOCKED"
      assert error.message == "Target blocked us"
      assert error.detail == %{"final_signal" => "challenge"}
      assert error.status == 502
      assert Exception.message(error) == "BLOCKED: Target blocked us"
      assert Error.blocked?(error)
      refute Error.target_error?(error)
      refute Error.rate_limited?(error)

      assert Error.target_error?(%Error{code: "TARGET_ERROR"})
      assert Error.rate_limited?(%Error{code: "RATE_LIMITED"})
    end

    test "detail is an empty map when the envelope has none" do
      respond([fail(404, "JOB_NOT_FOUND", "Unknown job")])
      assert {:error, %Error{detail: %{}, status: 404}} = SnoopScan.crawl_status(client(), "x")
    end

    test "a non-JSON 502 is INTERNAL with the status, and crawl does not retry it" do
      respond([{502, "<html>Bad Gateway</html>"}])

      assert {:error, error} = SnoopScan.crawl(client(), "https://example.com/")
      assert error.code == "INTERNAL"
      assert error.message == "Non-JSON response from the API (HTTP 502)"
      assert error.detail == %{"status_code" => 502}
      assert length(requests()) == 1
    end

    test "JSON without a success field is treated as non-JSON" do
      respond([{200, %{"hello" => "world"}}])
      assert {:error, %Error{code: "INTERNAL", status: 200}} = SnoopScan.monitors(client())
    end

    test "a client timeout is TIMEOUT and is not retried" do
      respond([{:transport, :timeout}])

      assert {:error, error} = SnoopScan.crawl_status(client(), "j1")
      assert error.code == "TIMEOUT"
      assert error.message == "Request to /v1/crawl/j1 timed out after 120s"
      assert error.status == nil
      assert length(requests()) == 1
    end

    test "a connection failure is NETWORK_ERROR and is not retried" do
      respond([{:transport, :econnrefused}])

      assert {:error, error} = SnoopScan.crawl_status(client(), "j1")
      assert error.code == "NETWORK_ERROR"
      assert error.message =~ "Could not reach http://snoop.test: "
      assert length(requests()) == 1
    end
  end

  describe "retries" do
    test "429 with Retry-After 0 then success succeeds after 2 requests" do
      respond([
        {429, [{"retry-after", "0"}], elem(fail(429, "RATE_LIMITED", "slow down"), 1)},
        ok(%{"id" => "j1", "status" => "scraping"})
      ])

      # crawl is a create, but a 429 means nothing ran, so it is still retried.
      assert {:ok, %CrawlJob{id: "j1"}} = SnoopScan.crawl(client(), "https://example.com/")
      assert length(requests()) == 2
    end

    test "a non-JSON 503 on a GET is retried" do
      respond([{503, "Service Unavailable"}, ok(%{"id" => "j1", "status" => "completed"})])

      assert {:ok, %CrawlJob{finished: true}} = SnoopScan.crawl_status(client(), "j1")
      assert length(requests()) == 2
    end

    test "an INTERNAL envelope on a read POST is retried" do
      respond([fail(500, "INTERNAL", "oops"), ok(%{"markdown" => "ok"})])

      assert {:ok, %Document{markdown: "ok"}} = SnoopScan.scrape(client(), "https://example.com/")
      assert length(requests()) == 2
    end

    test "a 502 BLOCKED on scrape is the engine's answer and is not retried" do
      respond([fail(502, "BLOCKED", "blocked"), ok(%{})])

      assert {:error, %Error{code: "BLOCKED"}} =
               SnoopScan.scrape(client(), "https://example.com/")

      assert length(requests()) == 1
    end

    test "a 503 on crawl is not retried, since it could start a second crawl" do
      respond([{503, "Service Unavailable"}, ok(%{"id" => "j1", "status" => "scraping"})])

      assert {:error, %Error{code: "INTERNAL", status: 503}} =
               SnoopScan.crawl(client(), "https://example.com/")

      assert length(requests()) == 1
    end

    test "creates and paid runs are not retried on a 5xx" do
      respond([fail(500, "INTERNAL", "oops")])

      assert {:error, _} = SnoopScan.batch_scrape(client(), ["https://a.test"])
      assert {:error, _} = SnoopScan.create_monitor(client(), "m", "https://a.test")
      assert {:error, _} = SnoopScan.run_monitor(client(), "m1")
      assert length(requests()) == 3
    end

    test "429 every time gives RATE_LIMITED after exactly 3 requests" do
      respond([{429, [{"retry-after", "0"}], elem(fail(429, "RATE_LIMITED", "slow down"), 1)}])

      assert {:error, error} = SnoopScan.scrape(client(max_retries: 2), "https://example.com/")
      assert error.code == "RATE_LIMITED"
      assert error.retry_after == 0
      assert Error.rate_limited?(error)
      assert length(requests()) == 3
    end

    test "max_retries 0 disables retries" do
      respond([{429, [{"retry-after", "0"}], elem(fail(429, "RATE_LIMITED", "slow down"), 1)}])

      assert {:error, %Error{code: "RATE_LIMITED"}} = SnoopScan.monitors(client(max_retries: 0))
      assert length(requests()) == 1
    end

    test "a 4xx other than 429 is not retried" do
      respond([fail(401, "UNAUTHORIZED", "bad key")])
      assert {:error, %Error{code: "UNAUTHORIZED"}} = SnoopScan.monitors(client())
      assert length(requests()) == 1
    end
  end

  describe "engine timeout" do
    alias SnoopScan.HTTP

    test "a larger engine timeout widens the HTTP deadline" do
      assert HTTP.http_timeout_for(%{"timeout" => 120_000}, 60_000) == 130_000
    end

    test "the client default is never narrowed" do
      assert HTTP.http_timeout_for(%{"timeout" => 5_000}, 120_000) == 120_000
    end

    test "no engine timeout falls back to the client default" do
      assert HTTP.http_timeout_for(%{}, 120_000) == 120_000
      assert HTTP.http_timeout_for(%{"query" => "widgets"}, 120_000) == 120_000
    end

    test "a non-numeric timeout is ignored" do
      assert HTTP.http_timeout_for(%{"timeout" => "soon"}, 120_000) == 120_000
    end

    test "the widened deadline is the one the request reports" do
      respond([{:transport, :timeout}])

      assert {:error, error} =
               SnoopScan.scrape(client(timeout: 1_000), "https://example.com/", timeout: 5_000)

      assert error.message == "Request to /v1/scrape timed out after 15s"
    end
  end

  describe "extract" do
    test "a template-only body has no schema" do
      respond([ok([%{"url" => "https://a.test", "data" => %{}}])])

      assert {:ok, [%{"url" => "https://a.test"}]} =
               SnoopScan.extract(client(), ["https://a.test"], template: "product")

      body = json_body(hd(requests()))
      assert body == %{"urls" => ["https://a.test"], "template" => "product"}
    end

    test "schema and prompt go in the body with other options" do
      respond([ok([])])
      schema = %{"type" => "object", "properties" => %{"price" => %{"type" => "number"}}}

      {:ok, []} =
        SnoopScan.extract(client(), ["https://a.test"],
          schema: schema,
          prompt: "the price",
          maxTier: "http"
        )

      assert json_body(hd(requests())) == %{
               "urls" => ["https://a.test"],
               "schema" => schema,
               "prompt" => "the price",
               "maxTier" => "http"
             }
    end

    test "both or neither of schema and template is refused before any request" do
      respond([ok([])])
      message = "give either schema or template, not both and not neither: a template IS a schema"

      assert {:error, %Error{code: "INVALID_REQUEST", message: ^message}} =
               SnoopScan.extract(client(), ["https://a.test"],
                 schema: %{"type" => "object"},
                 template: "product"
               )

      assert {:error, %Error{code: "INVALID_REQUEST"}} =
               SnoopScan.extract(client(), ["https://a.test"])

      assert_raise Error, fn -> SnoopScan.extract!(client(), ["https://a.test"]) end
      assert requests() == []
    end

    test "templates unwraps the list" do
      respond([ok(%{"templates" => [%{"name" => "product"}]})])
      assert {:ok, [%{"name" => "product"}]} = SnoopScan.templates(client())
      assert hd(requests()).path == "/v1/templates"
    end
  end

  describe "crawl" do
    test "crawl_and_wait polls until finished, then follows cursors through every page" do
      {:ok, polls} = Agent.start_link(fn -> 0 end)

      route(fn
        %{method: "POST", path: "/v1/crawl"} ->
          ok(%{"id" => "j1", "status" => "scraping"})

        %{method: "GET", path: "/v1/crawl/j1"} ->
          n = Agent.get_and_update(polls, &{&1, &1 + 1})
          status = if n == 0, do: "scraping", else: "completed"
          ok(%{"id" => "j1", "status" => status, "total" => 3, "completed" => 3})

        %{method: "GET", path: "/v1/crawl/j1/pages", query: query} ->
          if query["cursor"] == "c/2" do
            ok(%{"pages" => [%{"markdown" => "three"}]})
          else
            ok(%{
              "pages" => [%{"markdown" => "one"}, %{"markdown" => "two"}],
              "next" => "http://snoop.test/v1/crawl/j1/pages?cursor=c%2F2&limit=50"
            })
          end
      end)

      assert {:ok, docs} =
               SnoopScan.crawl_and_wait(client(), "https://example.com/",
                 limit: 3,
                 poll_interval: 1
               )

      assert Enum.map(docs, & &1.markdown) == ["one", "two", "three"]

      requests = requests()

      assert Enum.map(requests, &{&1.method, &1.path}) == [
               {"POST", "/v1/crawl"},
               {"GET", "/v1/crawl/j1"},
               {"GET", "/v1/crawl/j1"},
               {"GET", "/v1/crawl/j1/pages"},
               {"GET", "/v1/crawl/j1/pages"}
             ]

      assert json_body(hd(requests)) == %{"url" => "https://example.com/", "limit" => 3}
      assert List.last(requests).query == %{"cursor" => "c/2", "limit" => "50"}
    end

    test "crawl_and_wait gives TIMEOUT past max_wait" do
      route(fn
        %{method: "POST"} -> ok(%{"id" => "j1", "status" => "scraping"})
        %{method: "GET"} -> ok(%{"id" => "j1", "status" => "scraping"})
      end)

      assert {:error, error} =
               SnoopScan.crawl_and_wait(client(), "https://example.com/",
                 poll_interval: 5,
                 max_wait: 30
               )

      assert error.code == "TIMEOUT"
      assert error.message == "Crawl j1 did not finish within 0.03s"
    end

    test "crawl_pages parses next_cursor from next, and nil when absent" do
      respond([
        ok(%{
          "pages" => [%{"markdown" => "a"}],
          "next" => "http://snoop.test/v1/crawl/j1/pages?limit=10&cursor=abc%3D%3D"
        }),
        ok(%{"pages" => []})
      ])

      assert {:ok, {[%Document{markdown: "a"}], "abc=="}} =
               SnoopScan.crawl_pages(client(), "j1", limit: 10)

      assert {:ok, {[], nil}} = SnoopScan.crawl_pages(client(), "j1", cursor: "abc==")

      [first, second] = requests()
      assert first.query == %{"limit" => "10"}
      assert second.query == %{"limit" => "50", "cursor" => "abc=="}
    end

    test "status, errors and cancel hit the right paths, with the id escaped" do
      respond([
        ok(%{"id" => "a/b", "status" => "scraping", "total" => 5, "completed" => 2}),
        ok(%{"errors" => [%{"url" => "https://x.test", "error" => "BLOCKED"}]}),
        ok(%{"id" => "a/b", "status" => "cancelled"})
      ])

      assert {:ok, %CrawlJob{total: 5, completed: 2, failed: 0, finished: false}} =
               SnoopScan.crawl_status(client(), "a/b")

      assert {:ok, [%{"url" => "https://x.test"}]} = SnoopScan.crawl_errors(client(), "a/b")
      assert {:ok, %CrawlJob{finished: true}} = SnoopScan.cancel_crawl(client(), "a/b")

      assert Enum.map(requests(), &{&1.method, &1.path}) == [
               {"GET", "/v1/crawl/a%2Fb"},
               {"GET", "/v1/crawl/a%2Fb/errors"},
               {"DELETE", "/v1/crawl/a%2Fb"}
             ]
    end

    test "batch scrape, status and pages" do
      respond([
        ok(%{"id" => "b1", "status" => "scraping"}),
        ok(%{"id" => "b1", "status" => "completed"}),
        ok(%{"pages" => [%{"markdown" => "x"}]})
      ])

      assert {:ok, %CrawlJob{id: "b1"}} =
               SnoopScan.batch_scrape(client(), ["https://a.test", "https://b.test"],
                 formats: ["markdown"]
               )

      assert {:ok, %CrawlJob{finished: true}} = SnoopScan.batch_status(client(), "b1")
      assert {:ok, {[%Document{}], nil}} = SnoopScan.batch_pages(client(), "b1")

      [create, status, pages] = requests()
      assert create.path == "/v1/batch/scrape"

      assert json_body(create) == %{
               "urls" => ["https://a.test", "https://b.test"],
               "formats" => ["markdown"]
             }

      assert status.path == "/v1/batch/b1"
      assert pages.path == "/v1/batch/b1/pages"
    end
  end

  describe "map and search" do
    test "map returns the links" do
      respond([ok(%{"links" => [%{"url" => "https://a.test/x", "title" => "X"}]})])

      assert {:ok, [%{"url" => "https://a.test/x"}]} =
               SnoopScan.map(client(), "https://a.test", includeSubdomains: true)

      assert json_body(hd(requests())) == %{
               "url" => "https://a.test",
               "includeSubdomains" => true
             }
    end

    test "map gives [] when links is absent" do
      respond([ok(%{})])
      assert {:ok, []} = SnoopScan.map(client(), "https://a.test")
    end

    test "search posts the query" do
      respond([ok(%{"web" => []})])
      assert {:ok, %{"web" => []}} = SnoopScan.search(client(), "widgets", limit: 5)
      request = hd(requests())
      assert request.path == "/v1/search"
      assert json_body(request) == %{"query" => "widgets", "limit" => 5}
    end
  end

  describe "parse" do
    test "content is a multipart upload with a file part and the filename" do
      respond([ok(%{"markdown" => "hello", "kind" => "file"})])

      assert {:ok, %{"markdown" => "hello"}} =
               SnoopScan.parse(client(), content: "hello world", filename: "notes.md")

      request = hd(requests())
      assert request.method == "POST"
      assert request.path == "/v1/parse"
      assert request.headers["content-type"] =~ "multipart/form-data; boundary="
      assert request.body =~ ~s(name="file")
      assert request.body =~ ~s(filename="notes.md")
      assert request.body =~ "hello world"
    end

    test "content defaults to document.txt for text and document for bytes" do
      respond([ok(%{})])
      {:ok, _} = SnoopScan.parse(client(), content: "text")
      {:ok, _} = SnoopScan.parse(client(), content: <<0xFF, 0xFE, 0x00>>)
      [text, bytes] = requests()
      assert text.body =~ ~s(filename="document.txt")
      assert bytes.body =~ ~s(filename="document")
      refute bytes.body =~ ~s(filename="document.txt")
    end

    @tag :tmp_dir
    test "path uploads the file under its basename", %{tmp_dir: dir} do
      path = Path.join(dir, "report.pdf")
      File.write!(path, "%PDF-1.4 bytes")
      respond([ok(%{"markdown" => "report"})])

      assert {:ok, _} = SnoopScan.parse(client(), path: path)
      request = hd(requests())
      assert request.body =~ ~s(filename="report.pdf")
      assert request.body =~ "%PDF-1.4 bytes"
    end

    test "url posts to /v1/scrape with the pdf parser and reshapes the answer" do
      respond([
        ok(%{
          "markdown" => "# Paper",
          "metadata" => %{"sourceURL" => "https://a.test/paper.pdf", "pages" => 3},
          "cost" => %{"tier" => "http"}
        })
      ])

      assert {:ok, result} = SnoopScan.parse(client(), url: "https://a.test/paper.pdf")

      assert result == %{
               "markdown" => "# Paper",
               "url" => "https://a.test/paper.pdf",
               "kind" => "url",
               "metadata" => %{"sourceURL" => "https://a.test/paper.pdf", "pages" => 3},
               "cost" => %{"tier" => "http"}
             }

      request = hd(requests())
      assert request.path == "/v1/scrape"

      assert json_body(request) == %{
               "url" => "https://a.test/paper.pdf",
               "formats" => ["markdown"],
               "parsers" => ["pdf"]
             }
    end

    test "a .docx url is refused, and so are zero or two inputs, with no request" do
      respond([ok(%{})])

      assert {:error, %Error{code: "INVALID_REQUEST", message: message}} =
               SnoopScan.parse(client(), url: "https://a.test/Letter.DOCX?dl=1")

      assert message ==
               "A Word document is read from a file, not a URL: download it and pass a path."

      assert {:error, %Error{message: "parse takes exactly one of url, path or content"}} =
               SnoopScan.parse(client(), [])

      assert {:error, %Error{code: "INVALID_REQUEST"}} =
               SnoopScan.parse(client(), url: "https://a.test/x.pdf", content: "x")

      assert requests() == []
    end
  end

  describe "monitors" do
    test "create_monitor sends url for one string and urls for a list" do
      respond([ok(%{"id" => "m1"})])

      {:ok, %{"id" => "m1"}} =
        SnoopScan.create_monitor(client(), "Pricing", "https://a.test/pricing",
          intervalMinutes: 60
        )

      {:ok, _} = SnoopScan.create_monitor(client(), "Two", ["https://a.test", "https://b.test"])

      [one, two] = requests()
      assert one.path == "/v1/monitor"

      assert json_body(one) == %{
               "name" => "Pricing",
               "url" => "https://a.test/pricing",
               "intervalMinutes" => 60
             }

      assert json_body(two) == %{"name" => "Two", "urls" => ["https://a.test", "https://b.test"]}
    end

    test "monitors unwraps, monitor reads, delete sends DELETE, run and checks" do
      respond([
        ok(%{"monitors" => [%{"id" => "m1"}]}),
        ok(%{"id" => "m1"}),
        ok(%{"deleted" => true}),
        ok(%{"counts" => %{}}),
        ok(%{"checks" => [%{"id" => "c1"}]})
      ])

      assert {:ok, [%{"id" => "m1"}]} = SnoopScan.monitors(client())
      assert {:ok, %{"id" => "m1"}} = SnoopScan.monitor(client(), "m1")
      assert :ok = SnoopScan.delete_monitor(client(), "m1")
      assert {:ok, %{"counts" => %{}}} = SnoopScan.run_monitor(client(), "m1")
      assert {:ok, [%{"id" => "c1"}]} = SnoopScan.monitor_checks(client(), "m1")

      [list, read, delete, run, checks] = requests()
      assert {list.method, list.path} == {"GET", "/v1/monitor"}
      assert {read.method, read.path} == {"GET", "/v1/monitor/m1"}
      assert {delete.method, delete.path} == {"DELETE", "/v1/monitor/m1"}
      assert {run.method, run.path} == {"POST", "/v1/monitor/m1/run"}
      assert json_body(run) == %{}
      assert {checks.path, checks.query} == {"/v1/monitor/m1/checks", %{"limit" => "20"}}
    end

    test "delete_monitor! returns :ok" do
      respond([ok(nil)])
      assert :ok = SnoopScan.delete_monitor!(client(), "m1")
    end
  end

  describe "platforms, company and domain" do
    test "each posts to its path with its body key" do
      respond([ok(%{})])

      {:ok, _} = SnoopScan.products(client(), "https://store.test")
      {:ok, _} = SnoopScan.posts(client(), "https://blog.test")
      {:ok, _} = SnoopScan.company(client(), "acme.com", contacts: false)
      {:ok, _} = SnoopScan.domain(client(), "acme.com", dns: false)
      {:ok, _} = SnoopScan.domain_report(client(), "acme.com", depth: 2, verifyLinks: true)
      {:ok, _} = SnoopScan.domain_screen(client(), ["a.com", "b.com"], dns: true)
      {:ok, _} = SnoopScan.domain_snapshots(client(), "acme.com", years: 3)

      assert Enum.map(requests(), &{&1.path, json_body(&1)}) == [
               {"/v1/products", %{"url" => "https://store.test"}},
               {"/v1/posts", %{"url" => "https://blog.test"}},
               {"/v1/company", %{"url" => "acme.com", "contacts" => false}},
               {"/v1/domain", %{"domain" => "acme.com", "dns" => false}},
               {"/v1/domain/report",
                %{"domain" => "acme.com", "depth" => 2, "verifyLinks" => true}},
               {"/v1/domain/screen", %{"domains" => ["a.com", "b.com"], "dns" => true}},
               {"/v1/domain/history/snapshots", %{"domain" => "acme.com", "years" => 3}}
             ]
    end
  end
end
