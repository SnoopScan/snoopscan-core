using System;
using System.Collections.Generic;
using System.Text.Json.Nodes;

namespace SnoopScan;

/// <summary>What a request actually cost. Failed requests carry no cost.</summary>
public sealed class Cost
{
    /// <summary>An empty cost: every field null, zero, false or empty.</summary>
    public Cost()
    {
    }

    /// <summary>Reads a cost from the API's snake_case <c>cost</c> object.</summary>
    /// <param name="payload">The <c>cost</c> object; null gives an empty cost.</param>
    public Cost(JsonObject? payload)
    {
        if (payload is null)
        {
            return;
        }
        Tier = JsonRead.String(payload["tier"]);
        TiersAttempted = JsonRead.Strings(payload["tiers_attempted"]);
        ProxyUsed = JsonRead.Bool(payload["proxy_used"]);
        ProxyType = JsonRead.String(payload["proxy_type"]);
        ProxyBytes = JsonRead.Long(payload["proxy_bytes"]);
        BrowserMs = JsonRead.Long(payload["browser_ms"]);
        ExtractionPath = JsonRead.String(payload["extraction_path"]);
        Cached = JsonRead.Bool(payload["cached"]);
    }

    /// <summary>The tier that answered (<c>tier</c>).</summary>
    public string? Tier { get; }

    /// <summary>Every tier tried, in order (<c>tiers_attempted</c>).</summary>
    public IReadOnlyList<string> TiersAttempted { get; } = Array.Empty<string>();

    /// <summary>Whether a proxy was used (<c>proxy_used</c>).</summary>
    public bool ProxyUsed { get; }

    /// <summary>The kind of proxy used, if any (<c>proxy_type</c>).</summary>
    public string? ProxyType { get; }

    /// <summary>Bytes sent through a proxy (<c>proxy_bytes</c>).</summary>
    public long ProxyBytes { get; }

    /// <summary>Browser time in milliseconds (<c>browser_ms</c>).</summary>
    public long BrowserMs { get; }

    /// <summary>How the content was extracted (<c>extraction_path</c>).</summary>
    public string? ExtractionPath { get; }

    /// <summary>Whether the answer came from cache (<c>cached</c>).</summary>
    public bool Cached { get; }
}

/// <summary>
/// A fetched, extracted page: a scrape answer or one row of crawl or batch results. The
/// typed properties are a curated view; <see cref="Raw"/> keeps the payload exactly as it
/// arrived, so anything the API adds later is never lost to parsing.
/// </summary>
public sealed class Document
{
    /// <summary>Reads a document from a scrape payload or a crawl page row.</summary>
    /// <param name="payload">The payload.</param>
    public Document(JsonObject payload)
    {
        Raw = payload ?? throw new ArgumentNullException(nameof(payload));
        Markdown = JsonRead.String(payload["markdown"]);
        Html = JsonRead.String(payload["html"]);
        RawHtml = JsonRead.String(payload["rawHtml"]);
        Links = JsonRead.Strings(payload["links"]);
        Json = payload["json"] as JsonObject;
        Metadata = payload["metadata"] as JsonObject ?? new JsonObject();
        Cost = new Cost(payload["cost"] as JsonObject);
    }

    /// <summary>The page as markdown, when requested (the default format).</summary>
    public string? Markdown { get; }

    /// <summary>Cleaned HTML, when requested.</summary>
    public string? Html { get; }

    /// <summary>The HTML as fetched, when requested (<c>rawHtml</c>).</summary>
    public string? RawHtml { get; }

    /// <summary>Links found on the page, when requested. Empty otherwise.</summary>
    public IReadOnlyList<string> Links { get; }

    /// <summary>Structured output, when a JSON format was requested.</summary>
    public JsonObject? Json { get; }

    /// <summary>Page metadata. Empty when absent.</summary>
    public JsonObject Metadata { get; }

    /// <summary>What producing this page cost.</summary>
    public Cost Cost { get; }

    /// <summary>The whole payload, untouched.</summary>
    public JsonObject Raw { get; }

    /// <summary><c>metadata.title</c>.</summary>
    public string? Title => JsonRead.String(Metadata["title"]);

    /// <summary><c>metadata.url</c>.</summary>
    public string? Url => JsonRead.String(Metadata["url"]);

    /// <summary><c>metadata.pageType</c>, or <c>"unknown"</c>.</summary>
    public string PageType => JsonRead.String(Metadata["pageType"]) ?? "unknown";

    /// <summary><c>metadata.wordCount</c>, or 0.</summary>
    public int WordCount => JsonRead.Int(Metadata["wordCount"]);

    /// <summary>
    /// <c>metadata.extractionConfidence</c>, 0 to 1 (0 when absent). Treat anything below
    /// 0.5 as suspect and cross-check it.
    /// </summary>
    public double ExtractionConfidence => JsonRead.Number(Metadata["extractionConfidence"]) ?? 0.0;

    /// <summary>True when <see cref="ExtractionConfidence"/> is below 0.5.</summary>
    public bool IsSuspect => ExtractionConfidence < 0.5;
}

/// <summary>A crawl or batch job: its id, status and progress counts.</summary>
public sealed class CrawlJob
{
    /// <summary>Reads a job from its payload.</summary>
    /// <param name="payload">The payload.</param>
    public CrawlJob(JsonObject payload)
    {
        Raw = payload ?? throw new ArgumentNullException(nameof(payload));
        Id = JsonRead.String(payload["id"]) ?? "";
        Status = JsonRead.String(payload["status"]) ?? "";
        Total = JsonRead.Int(payload["total"]);
        Completed = JsonRead.Int(payload["completed"]);
        Failed = JsonRead.Int(payload["failed"]);
        Cost = payload["cost"] as JsonObject ?? new JsonObject();
    }

    /// <summary>The job id.</summary>
    public string Id { get; }

    /// <summary>The status, for example <c>running</c> or <c>completed</c>.</summary>
    public string Status { get; }

    /// <summary>Pages known so far.</summary>
    public int Total { get; }

    /// <summary>Pages done.</summary>
    public int Completed { get; }

    /// <summary>Pages that failed.</summary>
    public int Failed { get; }

    /// <summary>The job's running cost. Empty when absent.</summary>
    public JsonObject Cost { get; }

    /// <summary>The whole payload, untouched.</summary>
    public JsonObject Raw { get; }

    /// <summary>True once the job has stopped: completed, failed or cancelled.</summary>
    public bool IsFinished => Status is "completed" or "failed" or "cancelled";
}

/// <summary>One URL found by <see cref="SnoopScanClient.MapAsync"/>.</summary>
public sealed class MapLink
{
    /// <summary>Reads a link from a <c>{url, title, source}</c> object or a bare URL string.</summary>
    /// <param name="payload">The link.</param>
    public MapLink(JsonNode payload)
    {
        Raw = payload ?? throw new ArgumentNullException(nameof(payload));
        if (payload is JsonObject obj)
        {
            Url = JsonRead.String(obj["url"]) ?? "";
            Title = JsonRead.String(obj["title"]);
            Source = JsonRead.String(obj["source"]);
        }
        else
        {
            Url = JsonRead.String(payload) ?? "";
        }
    }

    /// <summary>The URL.</summary>
    public string Url { get; }

    /// <summary>The page title, when known.</summary>
    public string? Title { get; }

    /// <summary>Where the URL was found, for example a sitemap.</summary>
    public string? Source { get; }

    /// <summary>The link as it arrived.</summary>
    public JsonNode Raw { get; }
}

/// <summary>One page of crawl or batch results, plus the cursor for the next.</summary>
public sealed class CrawlPage
{
    /// <summary>Creates a page of results.</summary>
    /// <param name="documents">The documents on this page.</param>
    /// <param name="nextCursor">The cursor for the next page, or null on the last one.</param>
    public CrawlPage(IReadOnlyList<Document> documents, string? nextCursor)
    {
        Documents = documents ?? throw new ArgumentNullException(nameof(documents));
        NextCursor = nextCursor;
    }

    /// <summary>The documents on this page.</summary>
    public IReadOnlyList<Document> Documents { get; }

    /// <summary>Pass this to the next call to read on; null when there are no more pages.</summary>
    public string? NextCursor { get; }
}
