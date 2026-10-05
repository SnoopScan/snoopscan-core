using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;

namespace SnoopScan;

public sealed partial class SnoopScanClient
{
    // -- scrape ---------------------------------------------------------------

    /// <summary>Fetches and extracts one URL. <c>POST /v1/scrape</c>.</summary>
    /// <param name="url">The page to scrape.</param>
    /// <param name="options">API options by their camelCase names, e.g. <c>formats</c>, <c>onlyMainContent</c>, <c>timeout</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The page.</returns>
    public async Task<Document> ScrapeAsync(
        string url,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("url", Required(url, nameof(url))));
        var data = await SendAsync(HttpMethod.Post, "/v1/scrape", body, true, cancellationToken).ConfigureAwait(false);
        return new Document(AsObject(data));
    }

    // -- crawl ----------------------------------------------------------------

    /// <summary>Starts a crawl and returns at once with the job. <c>POST /v1/crawl</c>. Never retried on a 5xx, so a failure cannot start a second crawl.</summary>
    /// <param name="url">Where the crawl starts.</param>
    /// <param name="options">API options, e.g. <c>limit</c>, <c>includePaths</c>, <c>scrapeOptions</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The new job.</returns>
    public async Task<CrawlJob> CrawlAsync(
        string url,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("url", Required(url, nameof(url))));
        var data = await SendAsync(HttpMethod.Post, "/v1/crawl", body, false, cancellationToken).ConfigureAwait(false);
        return new CrawlJob(AsObject(data));
    }

    /// <summary>A crawl's status and progress. <c>GET /v1/crawl/{id}</c>.</summary>
    /// <param name="id">The job id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The job.</returns>
    public async Task<CrawlJob> CrawlStatusAsync(string id, CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Get, "/v1/crawl/" + Segment(id), null, true, cancellationToken).ConfigureAwait(false);
        return new CrawlJob(AsObject(data));
    }

    /// <summary>
    /// One page of a crawl's results, plus the cursor for the next. <c>GET /v1/crawl/{id}/pages</c>.
    /// Results are paginated because a 10,000-page crawl must not arrive as one JSON body.
    /// </summary>
    /// <param name="id">The job id.</param>
    /// <param name="cursor">The previous page's <see cref="CrawlPage.NextCursor"/>; null for the first page.</param>
    /// <param name="limit">Documents per page.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The documents and the next cursor.</returns>
    public Task<CrawlPage> CrawlPagesAsync(
        string id,
        string? cursor = null,
        int limit = 50,
        CancellationToken cancellationToken = default) =>
        PagesAsync("/v1/crawl/", id, cursor, limit, cancellationToken);

    /// <summary>The URLs a crawl could not fetch, and why. <c>GET /v1/crawl/{id}/errors</c>.</summary>
    /// <param name="id">The job id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The <c>errors</c> list; empty when there are none.</returns>
    public async Task<IReadOnlyList<JsonObject>> CrawlErrorsAsync(string id, CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Get, "/v1/crawl/" + Segment(id) + "/errors", null, true, cancellationToken).ConfigureAwait(false);
        return JsonRead.Objects(AsObject(data)["errors"]);
    }

    /// <summary>Stops a crawl. <c>DELETE /v1/crawl/{id}</c>.</summary>
    /// <param name="id">The job id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The job as it now stands.</returns>
    public async Task<CrawlJob> CancelCrawlAsync(string id, CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Delete, "/v1/crawl/" + Segment(id), null, true, cancellationToken).ConfigureAwait(false);
        return new CrawlJob(AsObject(data));
    }

    /// <summary>
    /// Starts a crawl, waits until it finishes, then reads every page of results. Convenience
    /// only: for anything large, start the crawl and read pages as they arrive rather than
    /// holding the whole result in memory.
    /// </summary>
    /// <param name="url">Where the crawl starts.</param>
    /// <param name="options">API options, as for <see cref="CrawlAsync"/>.</param>
    /// <param name="pollInterval">How often to check the status; 3 seconds by default.</param>
    /// <param name="maxWait">How long to wait for the crawl to finish; 900 seconds by default.</param>
    /// <param name="cancellationToken">Cancels the wait.</param>
    /// <returns>Every document the crawl produced.</returns>
    /// <exception cref="SnoopScanException">Code <c>TIMEOUT</c> when the crawl is still running after <paramref name="maxWait"/>.</exception>
    public async Task<IReadOnlyList<Document>> CrawlAndWaitAsync(
        string url,
        IDictionary<string, object?>? options = null,
        TimeSpan? pollInterval = null,
        TimeSpan? maxWait = null,
        CancellationToken cancellationToken = default)
    {
        var interval = pollInterval ?? TimeSpan.FromSeconds(3);
        var limit = maxWait ?? TimeSpan.FromSeconds(900);

        var job = await CrawlAsync(url, options, cancellationToken).ConfigureAwait(false);
        var clock = Stopwatch.StartNew();
        var finished = false;
        while (clock.Elapsed < limit)
        {
            var current = await CrawlStatusAsync(job.Id, cancellationToken).ConfigureAwait(false);
            if (current.IsFinished)
            {
                finished = true;
                break;
            }
            await Task.Delay(interval, cancellationToken).ConfigureAwait(false);
        }
        if (!finished)
        {
            throw new SnoopScanException(
                "TIMEOUT",
                $"Crawl {job.Id} did not finish within {limit.TotalSeconds.ToString("0", CultureInfo.InvariantCulture)}s");
        }

        var documents = new List<Document>();
        string? cursor = null;
        do
        {
            var page = await CrawlPagesAsync(job.Id, cursor, 50, cancellationToken).ConfigureAwait(false);
            documents.AddRange(page.Documents);
            cursor = page.NextCursor;
        }
        while (!string.IsNullOrEmpty(cursor));
        return documents;
    }

    // -- batch ----------------------------------------------------------------

    /// <summary>Starts scraping a list of URLs as one job. <c>POST /v1/batch/scrape</c>. Never retried on a 5xx.</summary>
    /// <param name="urls">The URLs, up to 10,000.</param>
    /// <param name="options">API options, e.g. <c>formats</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The new job.</returns>
    public async Task<CrawlJob> BatchScrapeAsync(
        IEnumerable<string> urls,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("urls", StringArray(urls, nameof(urls))));
        var data = await SendAsync(HttpMethod.Post, "/v1/batch/scrape", body, false, cancellationToken).ConfigureAwait(false);
        return new CrawlJob(AsObject(data));
    }

    /// <summary>A batch's status and progress. <c>GET /v1/batch/{id}</c>.</summary>
    /// <param name="id">The job id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The job.</returns>
    public async Task<CrawlJob> BatchStatusAsync(string id, CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Get, "/v1/batch/" + Segment(id), null, true, cancellationToken).ConfigureAwait(false);
        return new CrawlJob(AsObject(data));
    }

    /// <summary>One page of a batch's results, plus the cursor for the next. <c>GET /v1/batch/{id}/pages</c>.</summary>
    /// <param name="id">The job id.</param>
    /// <param name="cursor">The previous page's <see cref="CrawlPage.NextCursor"/>; null for the first page.</param>
    /// <param name="limit">Documents per page.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The documents and the next cursor.</returns>
    public Task<CrawlPage> BatchPagesAsync(
        string id,
        string? cursor = null,
        int limit = 50,
        CancellationToken cancellationToken = default) =>
        PagesAsync("/v1/batch/", id, cursor, limit, cancellationToken);

    private async Task<CrawlPage> PagesAsync(string prefix, string id, string? cursor, int limit, CancellationToken cancellationToken)
    {
        var query = "?limit=" + limit.ToString(CultureInfo.InvariantCulture);
        if (!string.IsNullOrEmpty(cursor))
        {
            query += "&cursor=" + Uri.EscapeDataString(cursor);
        }
        var data = AsObject(await SendAsync(HttpMethod.Get, prefix + Segment(id) + "/pages", null, true, cancellationToken, query).ConfigureAwait(false));
        var documents = new List<Document>();
        if (data["pages"] is JsonArray rows)
        {
            foreach (var row in rows)
            {
                if (row is JsonObject obj)
                {
                    documents.Add(new Document((JsonObject)obj.DeepClone()));
                }
            }
        }
        return new CrawlPage(documents, CursorFrom(JsonRead.String(data["next"])));
    }

    /// <summary>The <c>cursor</c> query parameter of a <c>next</c> URL, URL-decoded; null when absent.</summary>
    internal static string? CursorFrom(string? next)
    {
        if (string.IsNullOrEmpty(next))
        {
            return null;
        }
        var start = next.IndexOf('?');
        if (start < 0)
        {
            return null;
        }
        var query = next.Substring(start + 1);
        var hash = query.IndexOf('#');
        if (hash >= 0)
        {
            query = query.Substring(0, hash);
        }
        foreach (var part in query.Split('&'))
        {
            var eq = part.IndexOf('=');
            var name = eq < 0 ? part : part.Substring(0, eq);
            if (Uri.UnescapeDataString(name) == "cursor")
            {
                var value = eq < 0 ? "" : Uri.UnescapeDataString(part.Substring(eq + 1));
                return value.Length == 0 ? null : value;
            }
        }
        return null;
    }

    // -- map, search ----------------------------------------------------------

    /// <summary>Discovers a site's URLs without fetching page bodies. Fast and cheap. <c>POST /v1/map</c>.</summary>
    /// <param name="url">The site.</param>
    /// <param name="options">API options, e.g. <c>limit</c>, <c>search</c>, <c>includeSubdomains</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The links; empty when none were found.</returns>
    public async Task<IReadOnlyList<MapLink>> MapAsync(
        string url,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("url", Required(url, nameof(url))));
        var data = AsObject(await SendAsync(HttpMethod.Post, "/v1/map", body, true, cancellationToken).ConfigureAwait(false));
        var links = new List<MapLink>();
        if (data["links"] is JsonArray array)
        {
            foreach (var item in array)
            {
                if (item is not null)
                {
                    links.Add(new MapLink(item.DeepClone()));
                }
            }
        }
        return links;
    }

    /// <summary>Searches the web. <c>POST /v1/search</c>.</summary>
    /// <param name="query">What to search for.</param>
    /// <param name="options">API options, e.g. <c>limit</c>, <c>scrapeOptions</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The API's <c>data</c> object.</returns>
    public async Task<JsonObject> SearchAsync(
        string query,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("query", Required(query, nameof(query))));
        return AsObject(await SendAsync(HttpMethod.Post, "/v1/search", body, true, cancellationToken).ConfigureAwait(false));
    }

    // -- extract --------------------------------------------------------------

    internal const string SchemaOrTemplateMessage =
        "give either schema or template, not both and not neither: a template IS a schema";

    /// <summary>
    /// Pulls structured fields from pages. <c>POST /v1/extract</c>. Give your own
    /// <paramref name="schema"/> or a named <paramref name="template"/> (see
    /// <see cref="TemplatesAsync"/>), exactly one. Output is validated before it is returned, so
    /// a row with an <c>error</c> means the page lacked the fields, not that the call should be retried.
    /// </summary>
    /// <param name="urls">The pages.</param>
    /// <param name="schema">A JSON schema for the fields.</param>
    /// <param name="prompt">Guidance for the extraction.</param>
    /// <param name="template">A template name, for example <c>product</c> or <c>article</c>.</param>
    /// <param name="options">Other API options.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>One row per URL: <c>{url, data, confidence, error}</c>.</returns>
    /// <exception cref="ArgumentException">Both or neither of schema and template were given. No request is sent.</exception>
    public async Task<IReadOnlyList<JsonObject>> ExtractAsync(
        IEnumerable<string> urls,
        JsonObject? schema = null,
        string? prompt = null,
        string? template = null,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var hasTemplate = !string.IsNullOrEmpty(template);
        if ((schema is null) == !hasTemplate)
        {
            throw new ArgumentException(SchemaOrTemplateMessage);
        }
        var body = Body(options, ("urls", StringArray(urls, nameof(urls))));
        if (schema is not null)
        {
            body["schema"] = schema.DeepClone();
        }
        if (hasTemplate)
        {
            body["template"] = template;
        }
        if (!string.IsNullOrEmpty(prompt))
        {
            body["prompt"] = prompt;
        }
        var data = await SendAsync(HttpMethod.Post, "/v1/extract", body, true, cancellationToken).ConfigureAwait(false);
        return JsonRead.Objects(data);
    }

    /// <summary>The named extraction templates this deployment offers, with their fields. <c>GET /v1/templates</c>.</summary>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The <c>templates</c> list.</returns>
    public async Task<IReadOnlyList<JsonObject>> TemplatesAsync(CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Get, "/v1/templates", null, true, cancellationToken).ConfigureAwait(false);
        return JsonRead.Objects(AsObject(data)["templates"]);
    }

    // -- parse ----------------------------------------------------------------

    internal const string ParseOneInputMessage = "parse takes exactly one of url, path or content";

    internal const string DocxUrlMessage =
        "A Word document is read from a file, not a URL: download it and pass a path.";

    /// <summary>
    /// Reads a document on the web (PDF, HTML, text) as markdown. The engine fetches it with
    /// every tier it has; the answer has the same shape as an upload:
    /// <c>{markdown, url, kind, metadata, cost}</c>.
    /// </summary>
    /// <param name="url">The document's URL. A <c>.docx</c> URL is refused: download it and use <see cref="ParseFileAsync"/>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The parsed document.</returns>
    /// <exception cref="ArgumentException">The URL is empty or names a Word document.</exception>
    public async Task<JsonObject> ParseUrlAsync(string url, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrEmpty(url))
        {
            throw new ArgumentException(ParseOneInputMessage, nameof(url));
        }
        var pathPart = url.Split('?', '#')[0];
        if (pathPart.EndsWith(".docx", StringComparison.OrdinalIgnoreCase))
        {
            throw new ArgumentException(DocxUrlMessage, nameof(url));
        }
        var body = new JsonObject
        {
            ["url"] = url,
            ["formats"] = new JsonArray("markdown"),
            ["parsers"] = new JsonArray("pdf"),
        };
        var data = AsObject(await SendAsync(HttpMethod.Post, "/v1/scrape", body, true, cancellationToken).ConfigureAwait(false));
        var metadata = data["metadata"] as JsonObject ?? new JsonObject();
        var sourceUrl = NonEmpty(JsonRead.String(metadata["sourceURL"])) ?? NonEmpty(JsonRead.String(metadata["url"])) ?? url;
        return new JsonObject
        {
            ["markdown"] = JsonRead.String(data["markdown"]) ?? "",
            ["url"] = sourceUrl,
            ["kind"] = "url",
            ["metadata"] = metadata.DeepClone(),
            ["cost"] = data["cost"]?.DeepClone(),
        };
    }

    /// <summary>Uploads a file on disk (PDF, DOCX, XLSX, HTML, TXT, Markdown) and returns it as markdown. <c>POST /v1/parse</c>.</summary>
    /// <param name="path">The file.</param>
    /// <param name="filename">The name to send; the file's own name by default.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{markdown, kind, metadata, cost}</c>.</returns>
    /// <exception cref="ArgumentException">The path is empty.</exception>
    public async Task<JsonObject> ParseFileAsync(string path, string? filename = null, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrEmpty(path))
        {
            throw new ArgumentException(ParseOneInputMessage, nameof(path));
        }
#if NET5_0_OR_GREATER
        var bytes = await File.ReadAllBytesAsync(path, cancellationToken).ConfigureAwait(false);
#else
        var bytes = File.ReadAllBytes(path);
#endif
        return await UploadAsync(bytes, NonEmpty(filename) ?? Path.GetFileName(path), cancellationToken).ConfigureAwait(false);
    }

    /// <summary>Uploads a document already in memory and returns it as markdown. <c>POST /v1/parse</c>.</summary>
    /// <param name="content">The document's bytes.</param>
    /// <param name="filename">What kind it is, by name, e.g. <c>report.pdf</c>; <c>document</c> by default.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{markdown, kind, metadata, cost}</c>.</returns>
    /// <exception cref="ArgumentException">The content is null.</exception>
    public Task<JsonObject> ParseContentAsync(byte[] content, string? filename = null, CancellationToken cancellationToken = default)
    {
        if (content is null)
        {
            throw new ArgumentException(ParseOneInputMessage, nameof(content));
        }
        return UploadAsync(content, NonEmpty(filename) ?? "document", cancellationToken);
    }

    /// <summary>Uploads text (HTML, Markdown, plain text) and returns it as markdown. <c>POST /v1/parse</c>.</summary>
    /// <param name="content">The text, sent as UTF-8.</param>
    /// <param name="filename">What kind it is, by name, e.g. <c>page.html</c>; <c>document.txt</c> by default.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{markdown, kind, metadata, cost}</c>.</returns>
    /// <exception cref="ArgumentException">The content is null or empty.</exception>
    public Task<JsonObject> ParseContentAsync(string content, string? filename = null, CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrEmpty(content))
        {
            throw new ArgumentException(ParseOneInputMessage, nameof(content));
        }
        return UploadAsync(Encoding.UTF8.GetBytes(content), NonEmpty(filename) ?? "document.txt", cancellationToken);
    }

    private async Task<JsonObject> UploadAsync(byte[] bytes, string filename, CancellationToken cancellationToken)
    {
        HttpContent Build()
        {
            var file = new ByteArrayContent(bytes);
            file.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
            file.Headers.ContentDisposition = new ContentDispositionHeaderValue("form-data")
            {
                Name = "\"file\"",
                FileName = "\"" + filename.Replace("\"", "") + "\"",
            };
            var form = new MultipartFormDataContent();
            form.Add(file);
            return form;
        }

        var data = await SendAsync(HttpMethod.Post, "/v1/parse", null, true, cancellationToken, upload: Build).ConfigureAwait(false);
        return AsObject(data);
    }

    // -- platforms, company, domain --------------------------------------------

    /// <summary>
    /// A store's whole product catalog from its own platform endpoint (Shopify, WooCommerce,
    /// Squarespace, Magento). <c>POST /v1/products</c>.
    /// </summary>
    /// <param name="url">The store.</param>
    /// <param name="options">API options.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{platform, total, products, cost, ...}</c>.</returns>
    public Task<JsonObject> ProductsAsync(string url, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/products", "url", url, options, cancellationToken);

    /// <summary>
    /// A site's posts from its API (WordPress, Substack, Squarespace, Discourse) or its RSS/Atom
    /// feed. <c>POST /v1/posts</c>.
    /// </summary>
    /// <param name="url">The site.</param>
    /// <param name="options">API options.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{platform, source, posts, cost}</c>.</returns>
    public Task<JsonObject> PostsAsync(string url, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/posts", "url", url, options, cancellationToken);

    /// <summary>
    /// What a company's own site says about itself: firmographics plus, unless
    /// <c>contacts</c> is false, the emails, social links and contact form it publishes.
    /// <c>POST /v1/company</c>.
    /// </summary>
    /// <param name="url">The company's site or domain.</param>
    /// <param name="options">API options, e.g. <c>contacts</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{domain, company, people, contacts, pagesRead, cost}</c>.</returns>
    public Task<JsonObject> CompanyAsync(string url, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/company", "url", url, options, cancellationToken);

    /// <summary>
    /// What is known about a domain rather than a page: registration, DNS and backlinks. Each
    /// part is opt-out (<c>registration</c>, <c>dns</c>, <c>backlinks</c> set to false).
    /// <c>POST /v1/domain</c>.
    /// </summary>
    /// <param name="domain">The domain.</param>
    /// <param name="options">API options.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns><c>{domain, registration, dns, backlinks, cost}</c>.</returns>
    public Task<JsonObject> DomainAsync(string domain, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/domain", "domain", domain, options, cancellationToken);

    /// <summary>
    /// A buyer's report on a domain. <c>POST /v1/domain/report</c>. Hosted API only: a
    /// self-hosted engine has <c>/v1/domain</c> but not this.
    /// </summary>
    /// <param name="domain">The domain.</param>
    /// <param name="options">API options, e.g. <c>depth</c>, <c>snapshots</c>, <c>verifyLinks</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The report.</returns>
    public Task<JsonObject> DomainReportAsync(string domain, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/domain/report", "domain", domain, options, cancellationToken);

    /// <summary>
    /// Availability for a list of domain names, from each registry. <c>POST /v1/domain/screen</c>.
    /// Hosted API only.
    /// </summary>
    /// <param name="domains">The names, up to 500.</param>
    /// <param name="options">API options, e.g. <c>dns</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The screen results.</returns>
    public async Task<JsonObject> DomainScreenAsync(
        IEnumerable<string> domains,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default)
    {
        var body = Body(options, ("domains", StringArray(domains, nameof(domains))));
        return AsObject(await SendAsync(HttpMethod.Post, "/v1/domain/screen", body, true, cancellationToken).ConfigureAwait(false));
    }

    /// <summary>
    /// Reads the archived homepage snapshots a report left pending.
    /// <c>POST /v1/domain/history/snapshots</c>. Hosted API only.
    /// </summary>
    /// <param name="domain">The domain.</param>
    /// <param name="options">API options, e.g. <c>years</c>, <c>snapshots</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The snapshots.</returns>
    public Task<JsonObject> DomainSnapshotsAsync(string domain, IDictionary<string, object?>? options = null, CancellationToken cancellationToken = default) =>
        PostReadAsync("/v1/domain/history/snapshots", "domain", domain, options, cancellationToken);

    private async Task<JsonObject> PostReadAsync(
        string path,
        string key,
        string value,
        IDictionary<string, object?>? options,
        CancellationToken cancellationToken)
    {
        var body = Body(options, (key, Required(value, key)));
        return AsObject(await SendAsync(HttpMethod.Post, path, body, true, cancellationToken).ConfigureAwait(false));
    }

    // -- monitors -------------------------------------------------------------

    /// <summary>
    /// Watches pages for changes on a schedule. <c>POST /v1/monitor</c> with <c>urls</c>.
    /// Never retried on a 5xx, so a failure cannot create a duplicate monitor.
    /// </summary>
    /// <param name="name">A name for the monitor.</param>
    /// <param name="urls">The pages to watch.</param>
    /// <param name="options">API options, e.g. <c>intervalMinutes</c> (5 or more, default 60), <c>goal</c>, <c>webhook</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The monitor.</returns>
    public Task<JsonObject> CreateMonitorAsync(
        string name,
        IEnumerable<string> urls,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default) =>
        CreateMonitorAsync(name, "urls", StringArray(urls, nameof(urls)), options, cancellationToken);

    /// <summary>Watches one page for changes on a schedule. <c>POST /v1/monitor</c> with <c>url</c>.</summary>
    /// <param name="name">A name for the monitor.</param>
    /// <param name="url">The page to watch.</param>
    /// <param name="options">API options, e.g. <c>intervalMinutes</c>, <c>goal</c>, <c>webhook</c>.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The monitor.</returns>
    public Task<JsonObject> CreateMonitorAsync(
        string name,
        string url,
        IDictionary<string, object?>? options = null,
        CancellationToken cancellationToken = default) =>
        CreateMonitorAsync(name, "url", JsonValue.Create(Required(url, nameof(url))), options, cancellationToken);

    private async Task<JsonObject> CreateMonitorAsync(
        string name,
        string key,
        JsonNode target,
        IDictionary<string, object?>? options,
        CancellationToken cancellationToken)
    {
        var body = Body(options, ("name", Required(name, nameof(name))));
        body[key] = target;
        return AsObject(await SendAsync(HttpMethod.Post, "/v1/monitor", body, false, cancellationToken).ConfigureAwait(false));
    }

    /// <summary>Your monitors. <c>GET /v1/monitor</c>.</summary>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The <c>monitors</c> list.</returns>
    public async Task<IReadOnlyList<JsonObject>> MonitorsAsync(CancellationToken cancellationToken = default)
    {
        var data = await SendAsync(HttpMethod.Get, "/v1/monitor", null, true, cancellationToken).ConfigureAwait(false);
        return JsonRead.Objects(AsObject(data)["monitors"]);
    }

    /// <summary>One monitor. <c>GET /v1/monitor/{id}</c>.</summary>
    /// <param name="id">The monitor id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The monitor.</returns>
    public async Task<JsonObject> MonitorAsync(string id, CancellationToken cancellationToken = default) =>
        AsObject(await SendAsync(HttpMethod.Get, "/v1/monitor/" + Segment(id), null, true, cancellationToken).ConfigureAwait(false));

    /// <summary>Deletes a monitor. <c>DELETE /v1/monitor/{id}</c>.</summary>
    /// <param name="id">The monitor id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>A task that completes when the monitor is gone.</returns>
    public async Task DeleteMonitorAsync(string id, CancellationToken cancellationToken = default) =>
        await SendAsync(HttpMethod.Delete, "/v1/monitor/" + Segment(id), null, true, cancellationToken).ConfigureAwait(false);

    /// <summary>Runs a check right now and returns it. <c>POST /v1/monitor/{id}/run</c>. Never retried on a 5xx.</summary>
    /// <param name="id">The monitor id.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The check: <c>{counts, pages}</c>.</returns>
    public async Task<JsonObject> RunMonitorAsync(string id, CancellationToken cancellationToken = default) =>
        AsObject(await SendAsync(HttpMethod.Post, "/v1/monitor/" + Segment(id) + "/run", new JsonObject(), false, cancellationToken).ConfigureAwait(false));

    /// <summary>A monitor's recent checks. <c>GET /v1/monitor/{id}/checks</c>.</summary>
    /// <param name="id">The monitor id.</param>
    /// <param name="limit">How many checks.</param>
    /// <param name="cancellationToken">Cancels the call.</param>
    /// <returns>The <c>checks</c> list.</returns>
    public async Task<IReadOnlyList<JsonObject>> MonitorChecksAsync(string id, int limit = 20, CancellationToken cancellationToken = default)
    {
        var query = "?limit=" + limit.ToString(CultureInfo.InvariantCulture);
        var data = await SendAsync(HttpMethod.Get, "/v1/monitor/" + Segment(id) + "/checks", null, true, cancellationToken, query).ConfigureAwait(false);
        return JsonRead.Objects(AsObject(data)["checks"]);
    }
}
