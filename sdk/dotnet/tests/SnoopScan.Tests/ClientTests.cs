using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace SnoopScan.Tests;

public class ScrapeTests
{
    [Fact]
    public async Task Scrape_posts_the_url_and_options_with_auth_and_parses_a_document()
    {
        var http = new MockHttp().Ok(new JsonObject
        {
            ["markdown"] = "# Hello",
            ["links"] = new JsonArray("https://example.com/a"),
            ["metadata"] = new JsonObject
            {
                ["title"] = "Example",
                ["url"] = "https://example.com/",
                ["pageType"] = "article",
                ["wordCount"] = 42,
                ["extractionConfidence"] = 0.3,
            },
            ["cost"] = new JsonObject
            {
                ["tier"] = "http",
                ["tiers_attempted"] = new JsonArray("http"),
                ["proxy_used"] = false,
                ["proxy_bytes"] = 0,
                ["browser_ms"] = 0,
                ["cached"] = true,
            },
            ["somethingNew"] = "kept",
        });
        using var snoop = TestClient.Create(http);

        var page = await snoop.ScrapeAsync("https://example.com/", new Dictionary<string, object?>
        {
            ["formats"] = new[] { "markdown", "links" },
            ["onlyMainContent"] = true,
            ["scrapeOptions"] = new Dictionary<string, object?> { ["waitFor"] = 500 },
            ["location"] = JsonNode.Parse("{\"country\":\"US\"}"),
        });

        var request = Assert.Single(http.Requests);
        Assert.Equal(HttpMethod.Post, request.Method);
        Assert.Equal("http://api.test/v1/scrape", request.Uri.ToString());
        Assert.Equal("Bearer sk_test", request.Header("Authorization"));
        Assert.Equal("snoopscan-dotnet/0.1.0", request.Header("User-Agent"));
        Assert.Equal("application/json", request.Header("Accept"));
        Assert.Equal("application/json", request.ContentType);
        var body = request.Json;
        Assert.Equal(new[] { "url", "formats", "onlyMainContent", "scrapeOptions", "location" }, TestClient.Keys(body));
        Assert.Equal("https://example.com/", (string?)body["url"]);
        Assert.Equal("[\"markdown\",\"links\"]", body["formats"]!.ToJsonString());
        Assert.True((bool)body["onlyMainContent"]!);
        Assert.Equal(500, (int)body["scrapeOptions"]!["waitFor"]!);
        Assert.Equal("US", (string?)body["location"]!["country"]);

        Assert.Equal("# Hello", page.Markdown);
        Assert.Equal("Example", page.Title);
        Assert.Equal("https://example.com/", page.Url);
        Assert.Equal("article", page.PageType);
        Assert.Equal(42, page.WordCount);
        Assert.Equal(0.3, page.ExtractionConfidence);
        Assert.True(page.IsSuspect);
        Assert.Equal(new[] { "https://example.com/a" }, page.Links);
        Assert.Equal("http", page.Cost.Tier);
        Assert.Equal(new[] { "http" }, page.Cost.TiersAttempted);
        Assert.True(page.Cost.Cached);
        Assert.Equal("kept", (string?)page.Raw["somethingNew"]);
    }

    [Fact]
    public async Task A_document_with_no_metadata_takes_the_defaults()
    {
        var http = new MockHttp().Ok(new JsonObject { ["markdown"] = "x" });
        using var snoop = TestClient.Create(http);

        var page = await snoop.ScrapeAsync("https://example.com/");

        Assert.Null(page.Title);
        Assert.Equal("unknown", page.PageType);
        Assert.Equal(0, page.WordCount);
        Assert.Equal(0.0, page.ExtractionConfidence);
        Assert.True(page.IsSuspect);
        Assert.Empty(page.Links);
        Assert.Null(page.Json);
        Assert.Null(page.Cost.Tier);
        Assert.Empty(page.Cost.TiersAttempted);
        Assert.False(page.Cost.ProxyUsed);
    }
}

public class ErrorTests
{
    [Fact]
    public async Task An_error_envelope_becomes_a_SnoopScanException_with_its_fields()
    {
        var http = new MockHttp().Error(502, "BLOCKED", "The site refused us", new JsonObject { ["tier"] = "browser" });
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));

        Assert.Equal("BLOCKED", error.Code);
        Assert.Equal("The site refused us", error.ApiMessage);
        Assert.Equal("BLOCKED: The site refused us", error.Message);
        Assert.Equal("browser", (string?)error.Detail["tier"]);
        Assert.Equal(502, error.Status);
        Assert.True(error.IsBlocked);
        Assert.False(error.IsTargetError);
        Assert.False(error.IsRateLimited);
    }

    [Fact]
    public async Task The_predicates_follow_the_code_and_detail_defaults_to_empty()
    {
        var http = new MockHttp()
            .Error(502, "TARGET_ERROR", "404 at the target")
            .Error(400, "INVALID_REQUEST", "bad");
        using var snoop = TestClient.Create(http);

        var target = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));
        Assert.True(target.IsTargetError);
        Assert.False(target.IsBlocked);
        Assert.Empty(target.Detail);

        var invalid = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));
        Assert.Equal("INVALID_REQUEST", invalid.Code);
        Assert.Equal(400, invalid.Status);
        Assert.Equal(2, http.Requests.Count);
    }

    [Fact]
    public async Task A_non_json_502_is_INTERNAL_with_the_status_and_crawl_is_not_retried()
    {
        var http = new MockHttp().Respond(502, "<html>Bad Gateway</html>");
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.CrawlAsync("https://example.com/"));

        Assert.Equal("INTERNAL", error.Code);
        Assert.Equal("Non-JSON response from the API (HTTP 502)", error.ApiMessage);
        Assert.Equal(502, (int)error.Detail["status_code"]!);
        Assert.Equal(502, error.Status);
        Assert.Single(http.Requests);
    }

    [Fact]
    public async Task Json_without_a_success_field_is_INTERNAL_too()
    {
        var http = new MockHttp().Respond(200, "{\"hello\":\"world\"}");
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.CrawlStatusAsync("c1"));
        Assert.Equal("INTERNAL", error.Code);
        Assert.Equal(200, (int)error.Detail["status_code"]!);
    }

    [Fact]
    public async Task A_connection_failure_is_NETWORK_ERROR_and_not_retried()
    {
        var http = new MockHttp().Answer((_, _) => throw new HttpRequestException("connection refused"));
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.MapAsync("https://example.com/"));

        Assert.Equal("NETWORK_ERROR", error.Code);
        Assert.Equal("Could not reach http://api.test: connection refused", error.ApiMessage);
        Assert.Null(error.Status);
        Assert.Single(http.Requests);
    }

    [Fact]
    public async Task The_clients_own_deadline_is_TIMEOUT()
    {
        var http = new MockHttp().Answer(async (_, token) =>
        {
            await Task.Delay(TimeSpan.FromSeconds(30), token);
            return MockHttp.Make(200, "{}");
        });
        using var snoop = TestClient.Create(http, timeout: TimeSpan.FromMilliseconds(100));

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));

        Assert.Equal("TIMEOUT", error.Code);
        Assert.Equal("Request to /v1/scrape timed out after 0.1s", error.ApiMessage);
        Assert.Single(http.Requests);
    }

    [Fact]
    public async Task A_callers_cancellation_is_OperationCanceledException_not_TIMEOUT()
    {
        var http = new MockHttp().Answer(async (_, token) =>
        {
            await Task.Delay(TimeSpan.FromSeconds(30), token);
            return MockHttp.Make(200, "{}");
        });
        using var snoop = TestClient.Create(http);
        using var cancel = new CancellationTokenSource(TimeSpan.FromMilliseconds(100));

        var error = await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => snoop.ScrapeAsync("https://example.com/", cancellationToken: cancel.Token));

        Assert.Equal(cancel.Token, error.CancellationToken);
    }
}

public class RetryTests
{
    [Fact]
    public async Task A_429_with_Retry_After_0_is_retried_then_succeeds()
    {
        var http = new MockHttp()
            .Error(429, "RATE_LIMITED", "slow down", null, ("Retry-After", "0"))
            .Ok(new JsonObject { ["markdown"] = "ok" });
        using var snoop = TestClient.Create(http);
        snoop.Delay = Task.Delay; // the real wait: Retry-After 0 is no wait at all

        var page = await snoop.ScrapeAsync("https://example.com/");

        Assert.Equal("ok", page.Markdown);
        Assert.Equal(2, http.Requests.Count);
    }

    [Fact]
    public async Task A_429_is_retried_even_on_a_create()
    {
        var http = new MockHttp()
            .Error(429, "RATE_LIMITED", "slow down", null, ("Retry-After", "0"))
            .Ok(new JsonObject { ["id"] = "c1", ["status"] = "running" });
        using var snoop = TestClient.Create(http);

        var job = await snoop.CrawlAsync("https://example.com/");

        Assert.Equal("c1", job.Id);
        Assert.Equal(2, http.Requests.Count);
    }

    [Fact]
    public async Task A_non_json_503_on_a_GET_is_retried_then_succeeds()
    {
        var http = new MockHttp()
            .Respond(503, "Service Unavailable")
            .Ok(new JsonObject { ["id"] = "c1", ["status"] = "completed", ["total"] = 3, ["completed"] = 3 });
        using var snoop = TestClient.Create(http);

        var job = await snoop.CrawlStatusAsync("c1");

        Assert.True(job.IsFinished);
        Assert.Equal(3, job.Completed);
        Assert.Equal(2, http.Requests.Count);
    }

    [Fact]
    public async Task An_INTERNAL_envelope_500_on_a_read_is_retried()
    {
        var http = new MockHttp()
            .Error(500, "INTERNAL", "oops")
            .Ok(new JsonObject { ["links"] = new JsonArray() });
        using var snoop = TestClient.Create(http);

        var links = await snoop.MapAsync("https://example.com/");

        Assert.Empty(links);
        Assert.Equal(2, http.Requests.Count);
    }

    [Fact]
    public async Task A_502_BLOCKED_on_scrape_is_the_engines_answer_and_is_not_retried()
    {
        var http = new MockHttp().Error(502, "BLOCKED", "refused");
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));

        Assert.True(error.IsBlocked);
        Assert.Single(http.Requests);
    }

    [Fact]
    public async Task A_503_on_crawl_is_not_retried_because_crawl_creates_a_job()
    {
        var http = new MockHttp().Respond(503, "Service Unavailable");
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.CrawlAsync("https://example.com/"));

        Assert.Equal("INTERNAL", error.Code);
        Assert.Single(http.Requests);
    }

    [Fact]
    public async Task The_other_creates_are_not_retried_on_a_5xx_either()
    {
        var http = new MockHttp()
            .Respond(503, "x")
            .Respond(503, "x")
            .Respond(503, "x");
        using var snoop = TestClient.Create(http);

        await Assert.ThrowsAsync<SnoopScanException>(() => snoop.BatchScrapeAsync(new[] { "https://a.example/" }));
        await Assert.ThrowsAsync<SnoopScanException>(() => snoop.CreateMonitorAsync("m", "https://a.example/"));
        await Assert.ThrowsAsync<SnoopScanException>(() => snoop.RunMonitorAsync("m1"));

        Assert.Equal(3, http.Requests.Count);
    }

    [Fact]
    public async Task A_429_every_time_gives_RATE_LIMITED_after_exactly_three_requests()
    {
        var http = new MockHttp
        {
            Fallback = (_, _) => Task.FromResult(MockHttp.Make(
                429,
                "{\"success\":false,\"error\":{\"code\":\"RATE_LIMITED\",\"message\":\"slow down\"}}",
                ("Retry-After", "0"))),
        };
        using var snoop = TestClient.Create(http, maxRetries: 2);
        snoop.Delay = Task.Delay;

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));

        Assert.True(error.IsRateLimited);
        Assert.Equal(TimeSpan.Zero, error.RetryAfter);
        Assert.Equal(3, http.Requests.Count);
    }

    [Fact]
    public async Task MaxRetries_0_disables_retries()
    {
        var http = new MockHttp().Error(429, "RATE_LIMITED", "slow down", null, ("Retry-After", "0"));
        using var snoop = TestClient.Create(http, maxRetries: 0);

        await Assert.ThrowsAsync<SnoopScanException>(() => snoop.ScrapeAsync("https://example.com/"));
        Assert.Single(http.Requests);
    }

    [Fact]
    public void Retry_After_is_honored_and_capped_and_backoff_doubles_with_jitter()
    {
        var limited = new SnoopScanException("RATE_LIMITED", "x", status: 429, retryAfter: TimeSpan.FromSeconds(5));
        Assert.Equal(TimeSpan.FromSeconds(5), SnoopScanClient.RetryDelay(limited, 0));

        var tooLong = new SnoopScanException("RATE_LIMITED", "x", status: 429, retryAfter: TimeSpan.FromSeconds(600));
        Assert.Equal(TimeSpan.FromSeconds(60), SnoopScanClient.RetryDelay(tooLong, 0));

        var gateway = new SnoopScanException("INTERNAL", "x", status: 503);
        foreach (var (index, seconds) in new[] { (0, 0.5), (1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0), (9, 8.0) })
        {
            var delay = SnoopScanClient.RetryDelay(gateway, index).TotalSeconds;
            Assert.InRange(delay, seconds, seconds * 1.25 + 1e-9);
        }
    }
}

public class ConfigurationTests
{
    private static Func<string, string?> Env(params (string Name, string Value)[] vars) =>
        name => vars.FirstOrDefault(v => v.Name == name).Value;

    [Fact]
    public void The_api_key_comes_from_SNOOPSCAN_API_KEY_when_none_is_passed()
    {
        using var snoop = new SnoopScanClient(null, null, Env(("SNOOPSCAN_API_KEY", "sk_env")));
        Assert.Equal(SnoopScanClient.DefaultBaseUrl, snoop.BaseUrl);
        Assert.Equal(TimeSpan.FromSeconds(120), snoop.Timeout);
        Assert.Equal(2, snoop.MaxRetries);
    }

    [Fact]
    public async Task The_env_key_is_the_one_sent_and_an_explicit_key_wins()
    {
        var http = new MockHttp().Ok(new JsonObject()).Ok(new JsonObject());
        using var fromEnv = new SnoopScanClient(
            new SnoopScanOptions { BaseUrl = "http://api.test" },
            new HttpClient(http),
            Env(("SNOOPSCAN_API_KEY", "sk_env")));
        using var explicitKey = new SnoopScanClient(
            new SnoopScanOptions { ApiKey = "sk_mine", BaseUrl = "http://api.test" },
            new HttpClient(http),
            Env(("SNOOPSCAN_API_KEY", "sk_env")));

        await fromEnv.MonitorAsync("m1");
        await explicitKey.MonitorAsync("m1");

        Assert.Equal("Bearer sk_env", http.Requests[0].Header("Authorization"));
        Assert.Equal("Bearer sk_mine", http.Requests[1].Header("Authorization"));
    }

    [Fact]
    public void A_missing_key_fails_at_construction_with_a_clear_message()
    {
        var error = Assert.Throws<ArgumentException>(() => new SnoopScanClient(null, null, Env()));
        Assert.Equal(
            "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys",
            error.Message);
    }

    [Fact]
    public void The_base_url_comes_from_SNOOPSCAN_BASE_URL_with_trailing_slashes_stripped()
    {
        using var fromEnv = new SnoopScanClient(
            new SnoopScanOptions { ApiKey = "k" },
            null,
            Env(("SNOOPSCAN_BASE_URL", "http://localhost:8099//")));
        Assert.Equal("http://localhost:8099", fromEnv.BaseUrl);

        using var explicitUrl = new SnoopScanClient(
            new SnoopScanOptions { ApiKey = "k", BaseUrl = "https://api.example.com/" },
            null,
            Env(("SNOOPSCAN_BASE_URL", "http://localhost:8099")));
        Assert.Equal("https://api.example.com", explicitUrl.BaseUrl);
    }

    [Fact]
    public void Invalid_settings_are_refused()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SnoopScanClient(new SnoopScanOptions { ApiKey = "k", MaxRetries = -1 }, null, Env()));
        Assert.Throws<ArgumentOutOfRangeException>(() =>
            new SnoopScanClient(new SnoopScanOptions { ApiKey = "k", Timeout = TimeSpan.Zero }, null, Env()));
    }

    [Fact]
    public void Dispose_leaves_an_injected_HttpClient_usable()
    {
        using var http = new HttpClient();
        var snoop = new SnoopScanClient(new SnoopScanOptions { ApiKey = "k" }, http, Env());
        snoop.Dispose();
        snoop.Dispose();
        http.CancelPendingRequests(); // throws ObjectDisposedException if it had been disposed
    }

    [Fact]
    public void The_version_is_0_1_0()
    {
        Assert.Equal("0.1.0", SnoopScanClient.Version);
    }

    [Fact]
    public void A_larger_engine_timeout_widens_the_http_deadline()
    {
        var body = new JsonObject { ["timeout"] = 120_000 };
        Assert.Equal(TimeSpan.FromSeconds(130), SnoopScanClient.HttpTimeoutFor(body, TimeSpan.FromSeconds(60)));
    }

    [Fact]
    public void The_client_default_is_never_narrowed()
    {
        var body = new JsonObject { ["timeout"] = 5_000 };
        Assert.Equal(TimeSpan.FromSeconds(120), SnoopScanClient.HttpTimeoutFor(body, TimeSpan.FromSeconds(120)));
    }

    [Fact]
    public void No_engine_timeout_falls_back_to_the_client_default()
    {
        Assert.Equal(TimeSpan.FromSeconds(120), SnoopScanClient.HttpTimeoutFor(new JsonObject(), TimeSpan.FromSeconds(120)));
        Assert.Equal(TimeSpan.FromSeconds(120), SnoopScanClient.HttpTimeoutFor(new JsonObject { ["query"] = "widgets" }, TimeSpan.FromSeconds(120)));
        Assert.Equal(TimeSpan.FromSeconds(120), SnoopScanClient.HttpTimeoutFor(null, TimeSpan.FromSeconds(120)));
    }

    [Fact]
    public void A_non_numeric_timeout_is_ignored_rather_than_raising()
    {
        var body = new JsonObject { ["timeout"] = "soon" };
        Assert.Equal(TimeSpan.FromSeconds(120), SnoopScanClient.HttpTimeoutFor(body, TimeSpan.FromSeconds(120)));
    }

    [Fact]
    public async Task An_engine_timeout_in_options_keeps_the_request_alive_past_the_client_default()
    {
        var http = new MockHttp().Answer(async (_, token) =>
        {
            await Task.Delay(TimeSpan.FromMilliseconds(300), token);
            return MockHttp.Make(200, "{\"success\":true,\"data\":{\"markdown\":\"late\"}}");
        });
        using var snoop = TestClient.Create(http, timeout: TimeSpan.FromMilliseconds(100));

        // 100 ms client deadline, but an engine timeout of 1 ms widens it to 10.001 s.
        var page = await snoop.ScrapeAsync("https://example.com/", new Dictionary<string, object?> { ["timeout"] = 1 });

        Assert.Equal("late", page.Markdown);
    }
}

public class ExtractTests
{
    [Fact]
    public async Task A_template_only_body_has_no_schema()
    {
        var http = new MockHttp().Ok(new JsonArray(new JsonObject { ["url"] = "https://shop.example/p", ["data"] = new JsonObject { ["name"] = "Widget" } }));
        using var snoop = TestClient.Create(http);

        var rows = await snoop.ExtractAsync(new[] { "https://shop.example/p" }, template: "product");

        var body = http.Requests.Single().Json;
        Assert.Equal("/v1/extract", http.Requests.Single().Path);
        Assert.Equal("product", (string?)body["template"]);
        Assert.False(body.ContainsKey("schema"));
        Assert.False(body.ContainsKey("prompt"));
        Assert.Equal("[\"https://shop.example/p\"]", body["urls"]!.ToJsonString());
        Assert.Equal("Widget", (string?)rows.Single()["data"]!["name"]);
    }

    [Fact]
    public async Task A_schema_and_prompt_body_carries_both_and_no_template()
    {
        var http = new MockHttp().Ok(new JsonArray());
        using var snoop = TestClient.Create(http);
        var schema = new JsonObject
        {
            ["type"] = "object",
            ["properties"] = new JsonObject { ["price"] = new JsonObject { ["type"] = "number" } },
        };

        await snoop.ExtractAsync(new[] { "https://a.example/" }, schema, "the sale price", options: new Dictionary<string, object?> { ["maxTier"] = "http" });

        var body = http.Requests.Single().Json;
        Assert.Equal(schema.ToJsonString(), body["schema"]!.ToJsonString());
        Assert.Equal("the sale price", (string?)body["prompt"]);
        Assert.Equal("http", (string?)body["maxTier"]);
        Assert.False(body.ContainsKey("template"));
        Assert.Equal("object", (string?)schema["type"]); // the caller's schema is untouched and reusable
    }

    [Fact]
    public async Task Both_or_neither_is_an_argument_error_with_zero_requests()
    {
        var http = new MockHttp();
        using var snoop = TestClient.Create(http);

        var both = await Assert.ThrowsAsync<ArgumentException>(() =>
            snoop.ExtractAsync(new[] { "https://a.example/" }, new JsonObject(), template: "product"));
        var neither = await Assert.ThrowsAsync<ArgumentException>(() =>
            snoop.ExtractAsync(new[] { "https://a.example/" }));

        Assert.Equal("give either schema or template, not both and not neither: a template IS a schema", both.Message);
        Assert.Equal(both.Message, neither.Message);
        Assert.Empty(http.Requests);
    }

    [Fact]
    public async Task Templates_unwraps_the_list()
    {
        var http = new MockHttp().Ok(new JsonObject
        {
            ["templates"] = new JsonArray(new JsonObject { ["name"] = "product" }, new JsonObject { ["name"] = "article" }),
        });
        using var snoop = TestClient.Create(http);

        var templates = await snoop.TemplatesAsync();

        Assert.Equal(new[] { "product", "article" }, templates.Select(t => (string?)t["name"]));
        Assert.Equal(HttpMethod.Get, http.Requests.Single().Method);
        Assert.Equal("/v1/templates", http.Requests.Single().Path);
    }
}

public class CrawlTests
{
    private static JsonObject Row(string url) => new()
    {
        ["markdown"] = "page " + url,
        ["metadata"] = new JsonObject { ["url"] = url },
    };

    [Fact]
    public async Task CrawlAndWait_polls_until_finished_then_follows_the_cursor()
    {
        var http = new MockHttp()
            .Ok(new JsonObject { ["id"] = "crawl_1", ["status"] = "running" })
            .Ok(new JsonObject { ["id"] = "crawl_1", ["status"] = "running", ["total"] = 3, ["completed"] = 1 })
            .Ok(new JsonObject { ["id"] = "crawl_1", ["status"] = "completed", ["total"] = 3, ["completed"] = 3 })
            .Ok(new JsonObject
            {
                ["pages"] = new JsonArray(Row("https://example.com/a"), Row("https://example.com/b")),
                ["next"] = "http://api.test/v1/crawl/crawl_1/pages?cursor=eyJv%3D%3D&limit=50",
            })
            .Ok(new JsonObject { ["pages"] = new JsonArray(Row("https://example.com/c")) });
        using var snoop = TestClient.Create(http);

        var docs = await snoop.CrawlAndWaitAsync(
            "https://example.com/",
            new Dictionary<string, object?> { ["limit"] = 3 },
            pollInterval: TimeSpan.FromMilliseconds(1));

        Assert.Equal(new[] { "https://example.com/a", "https://example.com/b", "https://example.com/c" }, docs.Select(d => d.Url));
        Assert.Equal(5, http.Requests.Count);
        Assert.Equal(HttpMethod.Post, http.Requests[0].Method);
        Assert.Equal("/v1/crawl", http.Requests[0].Path);
        Assert.Equal(3, (int)http.Requests[0].Json["limit"]!);
        Assert.Equal("/v1/crawl/crawl_1", http.Requests[1].Path);
        Assert.Equal("/v1/crawl/crawl_1", http.Requests[2].Path);
        Assert.Equal("/v1/crawl/crawl_1/pages", http.Requests[3].Path);
        Assert.Equal("?limit=50", http.Requests[3].Uri.Query);
        Assert.Contains("cursor=eyJv%3D%3D", http.Requests[4].Uri.Query);
    }

    [Fact]
    public async Task CrawlAndWait_gives_TIMEOUT_past_maxWait()
    {
        var http = new MockHttp
        {
            Fallback = (_, _) => Task.FromResult(MockHttp.Make(200, "{\"success\":true,\"data\":{\"id\":\"crawl_1\",\"status\":\"running\"}}")),
        };
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<SnoopScanException>(() => snoop.CrawlAndWaitAsync(
            "https://example.com/",
            pollInterval: TimeSpan.FromMilliseconds(5),
            maxWait: TimeSpan.FromMilliseconds(50)));

        Assert.Equal("TIMEOUT", error.Code);
        Assert.Equal("Crawl crawl_1 did not finish within 0s", error.ApiMessage);
    }

    [Fact]
    public async Task CrawlPages_parses_the_next_cursor_and_null_when_absent()
    {
        var http = new MockHttp()
            .Ok(new JsonObject
            {
                ["pages"] = new JsonArray(Row("https://example.com/a")),
                ["next"] = "https://api.snoopscan.com/v1/crawl/c%2F1/pages?limit=10&cursor=abc%2Bdef%3D",
            })
            .Ok(new JsonObject { ["pages"] = new JsonArray() });
        using var snoop = TestClient.Create(http);

        var first = await snoop.CrawlPagesAsync("c/1", limit: 10);
        var last = await snoop.CrawlPagesAsync("c/1", first.NextCursor);

        Assert.Equal("abc+def=", first.NextCursor);
        Assert.Single(first.Documents);
        Assert.Null(last.NextCursor);
        Assert.Empty(last.Documents);
        Assert.Equal("/v1/crawl/c%2F1/pages", http.Requests[0].Uri.AbsolutePath);
        Assert.Equal("?limit=10", http.Requests[0].Uri.Query);
        Assert.Equal("?limit=50&cursor=abc%2Bdef%3D", http.Requests[1].Uri.Query);
    }

    [Fact]
    public void CursorFrom_handles_the_edge_cases()
    {
        Assert.Null(SnoopScanClient.CursorFrom(null));
        Assert.Null(SnoopScanClient.CursorFrom(""));
        Assert.Null(SnoopScanClient.CursorFrom("https://api.test/v1/crawl/x/pages"));
        Assert.Null(SnoopScanClient.CursorFrom("https://api.test/v1/crawl/x/pages?limit=5"));
        Assert.Equal("a b", SnoopScanClient.CursorFrom("/v1/crawl/x/pages?cursor=a%20b"));
    }

    [Fact]
    public async Task Crawl_errors_cancel_and_batch_hit_the_right_endpoints()
    {
        var http = new MockHttp()
            .Ok(new JsonObject { ["errors"] = new JsonArray(new JsonObject { ["url"] = "https://x/", ["error"] = "404" }) })
            .Ok(new JsonObject())
            .Ok(new JsonObject { ["id"] = "c1", ["status"] = "cancelled" })
            .Ok(new JsonObject { ["id"] = "b1", ["status"] = "running" })
            .Ok(new JsonObject { ["id"] = "b1", ["status"] = "failed", ["failed"] = 2 })
            .Ok(new JsonObject { ["pages"] = new JsonArray(Row("https://x/")) });
        using var snoop = TestClient.Create(http);

        var errors = await snoop.CrawlErrorsAsync("c1");
        var none = await snoop.CrawlErrorsAsync("c1");
        var cancelled = await snoop.CancelCrawlAsync("c1");
        var batch = await snoop.BatchScrapeAsync(new[] { "https://x/", "https://y/" }, new Dictionary<string, object?> { ["formats"] = new[] { "markdown" } });
        var batchStatus = await snoop.BatchStatusAsync("b1");
        var batchPage = await snoop.BatchPagesAsync("b1");

        Assert.Equal("404", (string?)errors.Single()["error"]);
        Assert.Empty(none);
        Assert.True(cancelled.IsFinished);
        Assert.Equal("b1", batch.Id);
        Assert.False(batch.IsFinished);
        Assert.True(batchStatus.IsFinished);
        Assert.Equal(2, batchStatus.Failed);
        Assert.Single(batchPage.Documents);

        Assert.Equal("GET /v1/crawl/c1/errors", $"{http.Requests[0].Method} {http.Requests[0].Path}");
        Assert.Equal("DELETE /v1/crawl/c1", $"{http.Requests[2].Method} {http.Requests[2].Path}");
        Assert.Equal("POST /v1/batch/scrape", $"{http.Requests[3].Method} {http.Requests[3].Path}");
        Assert.Equal("[\"https://x/\",\"https://y/\"]", http.Requests[3].Json["urls"]!.ToJsonString());
        Assert.Equal("GET /v1/batch/b1", $"{http.Requests[4].Method} {http.Requests[4].Path}");
        Assert.Equal("GET /v1/batch/b1/pages", $"{http.Requests[5].Method} {http.Requests[5].Path}");
    }
}

public class ParseTests
{
    [Fact]
    public async Task Content_is_uploaded_as_multipart_with_a_file_part_and_the_filename()
    {
        var http = new MockHttp().Ok(new JsonObject { ["markdown"] = "# Report", ["kind"] = "pdf" });
        using var snoop = TestClient.Create(http);
        var pdf = Encoding.ASCII.GetBytes("%PDF-1.4 fake");

        var result = await snoop.ParseContentAsync(pdf, "report.pdf");

        Assert.Equal("# Report", (string?)result["markdown"]);
        var request = http.Requests.Single();
        Assert.Equal("/v1/parse", request.Path);
        Assert.StartsWith("multipart/form-data", request.ContentType);
        Assert.Contains("boundary=", request.ContentType);
        Assert.Equal("Bearer sk_test", request.Header("Authorization"));
        var text = Encoding.ASCII.GetString(request.Body);
        Assert.Contains("name=\"file\"", text);
        Assert.Contains("filename=\"report.pdf\"", text);
        Assert.Contains("%PDF-1.4 fake", text);
    }

    [Fact]
    public async Task Default_filenames_are_document_txt_for_text_and_document_for_bytes()
    {
        var http = new MockHttp().Ok(new JsonObject()).Ok(new JsonObject());
        using var snoop = TestClient.Create(http);

        await snoop.ParseContentAsync("hello world");
        await snoop.ParseContentAsync(new byte[] { 1, 2, 3 });

        Assert.Contains("filename=\"document.txt\"", Encoding.UTF8.GetString(http.Requests[0].Body));
        Assert.Contains("hello world", Encoding.UTF8.GetString(http.Requests[0].Body));
        Assert.Contains("filename=\"document\"", Encoding.UTF8.GetString(http.Requests[1].Body));
    }

    [Fact]
    public async Task A_file_is_uploaded_under_its_own_name()
    {
        var dir = Path.Combine(Path.GetTempPath(), "snoopscan-dotnet-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, "notes.md");
        await File.WriteAllTextAsync(path, "# Notes");
        try
        {
            var http = new MockHttp().Ok(new JsonObject { ["markdown"] = "# Notes" });
            using var snoop = TestClient.Create(http);

            await snoop.ParseFileAsync(path);

            var text = Encoding.UTF8.GetString(http.Requests.Single().Body);
            Assert.Contains("filename=\"notes.md\"", text);
            Assert.Contains("# Notes", text);
        }
        finally
        {
            File.Delete(path);
            Directory.Delete(dir);
        }
    }

    [Fact]
    public async Task A_url_is_scraped_with_the_pdf_parser_and_reshaped()
    {
        var http = new MockHttp().Ok(new JsonObject
        {
            ["markdown"] = "# Paper",
            ["metadata"] = new JsonObject { ["sourceURL"] = "https://example.com/paper.pdf", ["title"] = "Paper" },
            ["cost"] = new JsonObject { ["tier"] = "http" },
        });
        using var snoop = TestClient.Create(http);

        var result = await snoop.ParseUrlAsync("https://example.com/paper.pdf?dl=1");

        var request = http.Requests.Single();
        Assert.Equal("/v1/scrape", request.Path);
        Assert.Equal(
            "{\"url\":\"https://example.com/paper.pdf?dl=1\",\"formats\":[\"markdown\"],\"parsers\":[\"pdf\"]}",
            request.BodyText);
        Assert.Equal("# Paper", (string?)result["markdown"]);
        Assert.Equal("https://example.com/paper.pdf", (string?)result["url"]);
        Assert.Equal("url", (string?)result["kind"]);
        Assert.Equal("Paper", (string?)result["metadata"]!["title"]);
        Assert.Equal("http", (string?)result["cost"]!["tier"]);
    }

    [Fact]
    public async Task A_url_with_no_markdown_or_metadata_falls_back()
    {
        var http = new MockHttp().Ok(new JsonObject());
        using var snoop = TestClient.Create(http);

        var result = await snoop.ParseUrlAsync("https://example.com/x.pdf");

        Assert.Equal("", (string?)result["markdown"]);
        Assert.Equal("https://example.com/x.pdf", (string?)result["url"]);
        Assert.Empty(result["metadata"]!.AsObject());
    }

    [Fact]
    public async Task A_docx_url_is_refused_before_any_request()
    {
        var http = new MockHttp();
        using var snoop = TestClient.Create(http);

        var error = await Assert.ThrowsAsync<ArgumentException>(() => snoop.ParseUrlAsync("https://example.com/Contract.DOCX?version=2"));

        Assert.StartsWith("A Word document is read from a file, not a URL: download it and pass a path.", error.Message);
        Assert.Empty(http.Requests);
    }

    [Fact]
    public async Task Empty_inputs_are_argument_errors()
    {
        var http = new MockHttp();
        using var snoop = TestClient.Create(http);

        await Assert.ThrowsAsync<ArgumentException>(() => snoop.ParseUrlAsync(""));
        await Assert.ThrowsAsync<ArgumentException>(() => snoop.ParseFileAsync(""));
        await Assert.ThrowsAsync<ArgumentException>(() => snoop.ParseContentAsync(""));
        await Assert.ThrowsAsync<ArgumentException>(() => snoop.ParseContentAsync((byte[])null!));
        Assert.Empty(http.Requests);
    }
}

public class MonitorTests
{
    [Fact]
    public async Task CreateMonitor_sends_url_for_one_string_and_urls_for_a_list()
    {
        var http = new MockHttp().Ok(new JsonObject { ["id"] = "m1" }).Ok(new JsonObject { ["id"] = "m2" });
        using var snoop = TestClient.Create(http);

        var one = await snoop.CreateMonitorAsync("Pricing", "https://example.com/pricing",
            new Dictionary<string, object?> { ["intervalMinutes"] = 60 });
        await snoop.CreateMonitorAsync("Docs", new List<string> { "https://example.com/a", "https://example.com/b" },
            new Dictionary<string, object?> { ["webhook"] = "https://hooks.example.com/x" });

        Assert.Equal("m1", (string?)one["id"]);
        var single = http.Requests[0].Json;
        Assert.Equal("/v1/monitor", http.Requests[0].Path);
        Assert.Equal("Pricing", (string?)single["name"]);
        Assert.Equal("https://example.com/pricing", (string?)single["url"]);
        Assert.Equal(60, (int)single["intervalMinutes"]!);
        Assert.False(single.ContainsKey("urls"));

        var list = http.Requests[1].Json;
        Assert.Equal("[\"https://example.com/a\",\"https://example.com/b\"]", list["urls"]!.ToJsonString());
        Assert.Equal("https://hooks.example.com/x", (string?)list["webhook"]);
        Assert.False(list.ContainsKey("url"));
    }

    [Fact]
    public async Task Monitors_unwraps_and_the_rest_hit_the_right_endpoints()
    {
        var http = new MockHttp()
            .Ok(new JsonObject { ["monitors"] = new JsonArray(new JsonObject { ["id"] = "m1" }) })
            .Ok(new JsonObject { ["id"] = "m1", ["name"] = "Pricing" })
            .Ok(new JsonObject { ["counts"] = new JsonObject { ["changed"] = 1 } })
            .Ok(new JsonObject { ["checks"] = new JsonArray(new JsonObject { ["id"] = "k1" }) })
            .Ok(null);
        using var snoop = TestClient.Create(http);

        var monitors = await snoop.MonitorsAsync();
        var monitor = await snoop.MonitorAsync("m1");
        var check = await snoop.RunMonitorAsync("m1");
        var checks = await snoop.MonitorChecksAsync("m1", 5);
        await snoop.DeleteMonitorAsync("m1");

        Assert.Equal("m1", (string?)monitors.Single()["id"]);
        Assert.Equal("Pricing", (string?)monitor["name"]);
        Assert.Equal(1, (int)check["counts"]!["changed"]!);
        Assert.Equal("k1", (string?)checks.Single()["id"]);

        Assert.Equal("GET /v1/monitor", $"{http.Requests[0].Method} {http.Requests[0].Path}");
        Assert.Equal("GET /v1/monitor/m1", $"{http.Requests[1].Method} {http.Requests[1].Path}");
        Assert.Equal("POST /v1/monitor/m1/run", $"{http.Requests[2].Method} {http.Requests[2].Path}");
        Assert.Equal("{}", http.Requests[2].BodyText);
        Assert.Equal("GET /v1/monitor/m1/checks", $"{http.Requests[3].Method} {http.Requests[3].Path}");
        Assert.Equal("?limit=5", http.Requests[3].Uri.Query);
        Assert.Equal("DELETE /v1/monitor/m1", $"{http.Requests[4].Method} {http.Requests[4].Path}");
        Assert.Empty(http.Requests[4].Body);
    }
}

public class LookupTests
{
    [Fact]
    public async Task Domain_report_screen_and_snapshots_hit_the_right_paths_with_the_right_keys()
    {
        var http = new MockHttp()
            .Ok(new JsonObject { ["domain"] = "example.com" })
            .Ok(new JsonObject { ["results"] = new JsonArray() })
            .Ok(new JsonObject { ["snapshots"] = new JsonArray() });
        using var snoop = TestClient.Create(http);

        await snoop.DomainReportAsync("example.com", new Dictionary<string, object?> { ["depth"] = "buyer", ["snapshots"] = 6, ["verifyLinks"] = 20 });
        await snoop.DomainScreenAsync(new[] { "a.com", "b.net" }, new Dictionary<string, object?> { ["dns"] = false });
        await snoop.DomainSnapshotsAsync("example.com", new Dictionary<string, object?> { ["years"] = new[] { 2014, 2019 }, ["snapshots"] = 6 });

        Assert.Equal("/v1/domain/report", http.Requests[0].Path);
        Assert.Equal("{\"domain\":\"example.com\",\"depth\":\"buyer\",\"snapshots\":6,\"verifyLinks\":20}", http.Requests[0].BodyText);
        Assert.Equal("/v1/domain/screen", http.Requests[1].Path);
        Assert.Equal("{\"domains\":[\"a.com\",\"b.net\"],\"dns\":false}", http.Requests[1].BodyText);
        Assert.Equal("/v1/domain/history/snapshots", http.Requests[2].Path);
        Assert.Equal("{\"domain\":\"example.com\",\"years\":[2014,2019],\"snapshots\":6}", http.Requests[2].BodyText);
        Assert.All(http.Requests, r => Assert.Equal(HttpMethod.Post, r.Method));
    }

    [Fact]
    public async Task The_read_posts_send_their_leading_key_and_return_data()
    {
        var http = new MockHttp()
            .Ok(new JsonObject { ["platform"] = "shopify" })
            .Ok(new JsonObject { ["source"] = "feed" })
            .Ok(new JsonObject { ["domain"] = "acme.com" })
            .Ok(new JsonObject { ["dns"] = new JsonObject() })
            .Ok(new JsonObject { ["results"] = new JsonArray() })
            .Ok(new JsonObject
            {
                ["links"] = new JsonArray(
                    new JsonObject { ["url"] = "https://example.com/a", ["title"] = "A", ["source"] = "sitemap" },
                    "https://example.com/b"),
            });
        using var snoop = TestClient.Create(http);

        var products = await snoop.ProductsAsync("https://store.example.com");
        var posts = await snoop.PostsAsync("https://blog.example.com");
        var company = await snoop.CompanyAsync("acme.com", new Dictionary<string, object?> { ["contacts"] = false });
        await snoop.DomainAsync("acme.com", new Dictionary<string, object?> { ["backlinks"] = false });
        await snoop.SearchAsync("web scraping", new Dictionary<string, object?> { ["limit"] = 5 });
        var links = await snoop.MapAsync("https://example.com/", new Dictionary<string, object?> { ["limit"] = 100 });

        Assert.Equal("shopify", (string?)products["platform"]);
        Assert.Equal("feed", (string?)posts["source"]);
        Assert.Equal("acme.com", (string?)company["domain"]);
        Assert.Equal("{\"url\":\"https://store.example.com\"}", http.Requests[0].BodyText);
        Assert.Equal("/v1/posts", http.Requests[1].Path);
        Assert.Equal("{\"url\":\"acme.com\",\"contacts\":false}", http.Requests[2].BodyText);
        Assert.Equal("/v1/company", http.Requests[2].Path);
        Assert.Equal("{\"domain\":\"acme.com\",\"backlinks\":false}", http.Requests[3].BodyText);
        Assert.Equal("/v1/domain", http.Requests[3].Path);
        Assert.Equal("{\"query\":\"web scraping\",\"limit\":5}", http.Requests[4].BodyText);
        Assert.Equal("/v1/search", http.Requests[4].Path);
        Assert.Equal("/v1/map", http.Requests[5].Path);
        Assert.Equal(2, links.Count);
        Assert.Equal("https://example.com/a", links[0].Url);
        Assert.Equal("A", links[0].Title);
        Assert.Equal("sitemap", links[0].Source);
        Assert.Equal("https://example.com/b", links[1].Url);
        Assert.Null(links[1].Title);
    }
}
