using System;
using System.Collections.Generic;
using System.Globalization;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;

namespace SnoopScan;

/// <summary>
/// Client for the SnoopScan web scraping API. Method and option names are the API's own
/// names, in .NET casing; option dictionaries use the API's camelCase keys and are merged
/// into the request body as they are.
/// </summary>
/// <example>
/// <code>
/// using var snoop = new SnoopScanClient(); // reads SNOOPSCAN_API_KEY
/// var page = await snoop.ScrapeAsync("https://example.com/");
/// Console.WriteLine(page.Markdown);
/// </code>
/// </example>
public sealed partial class SnoopScanClient : IDisposable
{
    /// <summary>This package's version.</summary>
    public const string Version = "0.1.0";

    /// <summary>The hosted API. A self-hosted engine is usually <c>http://localhost:8099</c>.</summary>
    public const string DefaultBaseUrl = "https://api.snoopscan.com";

    internal const string UserAgent = "snoopscan-dotnet/" + Version;

    internal const string MissingKeyMessage =
        "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys";

    // `timeout` (milliseconds) in a request body is the ENGINE's own budget: how long it may
    // keep trying tiers server-side. It is a different clock from this client's HTTP deadline.
    // Left alone, a caller asking the engine for 120s races a 120s client deadline, and the
    // client's own timeout can fire before the engine's clean JSON error arrives. The margin
    // covers connection setup and transfer outside the engine's own accounting.
    private static readonly TimeSpan TimeoutMargin = TimeSpan.FromSeconds(10);
    private static readonly TimeSpan RetryAfterCap = TimeSpan.FromSeconds(60);
    private static readonly TimeSpan BackoffBase = TimeSpan.FromSeconds(0.5);
    private static readonly TimeSpan BackoffCap = TimeSpan.FromSeconds(8);

    private readonly HttpClient _http;
    private readonly bool _ownsHttp;
    private readonly string _apiKey;
    private bool _disposed;

    /// <summary>
    /// Creates a client. The API key and base URL fall back to <c>SNOOPSCAN_API_KEY</c> and
    /// <c>SNOOPSCAN_BASE_URL</c>.
    /// </summary>
    /// <param name="options">Settings; null uses every default.</param>
    /// <param name="httpClient">
    /// An <see cref="HttpClient"/> to send with (for a proxy, custom handler or test double).
    /// The client does not dispose one you pass. Its own <see cref="HttpClient.Timeout"/> still
    /// applies, so set it to <see cref="Timeout.InfiniteTimeSpan"/> and let this client's
    /// deadline govern.
    /// </param>
    /// <exception cref="ArgumentException">No API key was given or found in the environment.</exception>
    /// <exception cref="ArgumentOutOfRangeException">Timeout is not positive, or MaxRetries is negative.</exception>
    public SnoopScanClient(SnoopScanOptions? options = null, HttpClient? httpClient = null)
        : this(options, httpClient, Environment.GetEnvironmentVariable)
    {
    }

    /// <summary>Creates a client with this API key and every other default.</summary>
    /// <param name="apiKey">The API key.</param>
    /// <exception cref="ArgumentException">The key is empty and none is in the environment.</exception>
    public SnoopScanClient(string apiKey)
        : this(new SnoopScanOptions { ApiKey = apiKey })
    {
    }

    internal SnoopScanClient(SnoopScanOptions? options, HttpClient? httpClient, Func<string, string?> env)
    {
        options ??= new SnoopScanOptions();

        var apiKey = NonEmpty(options.ApiKey) ?? NonEmpty(env("SNOOPSCAN_API_KEY"));
        if (apiKey is null)
        {
            throw new ArgumentException(MissingKeyMessage);
        }
        if (options.Timeout <= TimeSpan.Zero && options.Timeout != System.Threading.Timeout.InfiniteTimeSpan)
        {
            throw new ArgumentOutOfRangeException(nameof(options), "Timeout must be positive.");
        }
        if (options.MaxRetries < 0)
        {
            throw new ArgumentOutOfRangeException(nameof(options), "MaxRetries must be 0 or more.");
        }

        _apiKey = apiKey;
        BaseUrl = (NonEmpty(options.BaseUrl) ?? NonEmpty(env("SNOOPSCAN_BASE_URL")) ?? DefaultBaseUrl).TrimEnd('/');
        Timeout = options.Timeout;
        MaxRetries = options.MaxRetries;

        if (httpClient is null)
        {
            // This client enforces its own per-request deadline, which an engine timeout can
            // widen past any fixed HttpClient.Timeout, so the HttpClient's own is switched off.
            _http = new HttpClient { Timeout = System.Threading.Timeout.InfiniteTimeSpan };
            _ownsHttp = true;
        }
        else
        {
            _http = httpClient;
        }
    }

    /// <summary>The API base URL, without a trailing slash.</summary>
    public string BaseUrl { get; }

    /// <summary>The client's own HTTP deadline for one request.</summary>
    public TimeSpan Timeout { get; }

    /// <summary>Retries after the first attempt.</summary>
    public int MaxRetries { get; }

    /// <summary>How the client waits between retries. Replaced by tests to keep them fast.</summary>
    internal Func<TimeSpan, CancellationToken, Task> Delay { get; set; } = Task.Delay;

    /// <summary>Disposes the underlying <see cref="HttpClient"/> if this client created it.</summary>
    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }
        _disposed = true;
        if (_ownsHttp)
        {
            _http.Dispose();
        }
    }

    // -- plumbing -------------------------------------------------------------

    private static string? NonEmpty(string? value) => string.IsNullOrEmpty(value) ? null : value;

    /// <summary>
    /// The HTTP deadline for a request body: the client default, widened to the engine's own
    /// <c>timeout</c> (milliseconds) plus a margin when that is larger. Never narrower than the
    /// client default; a non-numeric <c>timeout</c> is ignored.
    /// </summary>
    internal static TimeSpan HttpTimeoutFor(JsonObject? body, TimeSpan clientDefault)
    {
        if (body is null || body["timeout"] is not JsonValue value || value.GetValueKind() != JsonValueKind.Number)
        {
            return clientDefault;
        }
        if (clientDefault == System.Threading.Timeout.InfiniteTimeSpan)
        {
            return clientDefault;
        }
        var engineMs = JsonRead.Number(value) ?? 0;
        var widened = TimeSpan.FromMilliseconds(engineMs) + TimeoutMargin;
        return widened > clientDefault ? widened : clientDefault;
    }

    /// <summary>Whether a failed attempt may be repeated. See the README's Retries section.</summary>
    internal static bool ShouldRetry(SnoopScanException error, bool safeToRepeat)
    {
        if (error.Status == 429)
        {
            // The rate limiter refused before anything ran, so repeating is always safe.
            return true;
        }
        if (error.Status is 500 or 502 or 503 or 504)
        {
            // Only when the call reads rather than creates, and only when the failure is not
            // the engine's verdict: a non-envelope body (a gateway answered) and the envelope
            // code INTERNAL both surface as INTERNAL. BLOCKED, TARGET_ERROR and the rest are
            // answers, and repeating them repeats the same work for the same answer.
            return safeToRepeat && error.Code == "INTERNAL";
        }
        return false;
    }

    internal static TimeSpan RetryDelay(SnoopScanException error, int retryIndex)
    {
        if (error.Status == 429 && error.RetryAfter is { } retryAfter)
        {
            if (retryAfter < TimeSpan.Zero)
            {
                return TimeSpan.Zero;
            }
            return retryAfter > RetryAfterCap ? RetryAfterCap : retryAfter;
        }
        var backoff = TimeSpan.FromTicks(BackoffBase.Ticks * (1L << Math.Min(retryIndex, 16)));
        if (backoff > BackoffCap)
        {
            backoff = BackoffCap;
        }
#if NET6_0_OR_GREATER
        var jitter = Random.Shared.NextDouble() * 0.25;
#else
        var jitter = new Random().NextDouble() * 0.25;
#endif
        return TimeSpan.FromTicks((long)(backoff.Ticks * (1 + jitter)));
    }

    private async Task<JsonNode?> SendAsync(
        HttpMethod method,
        string path,
        JsonObject? body,
        bool safeToRepeat,
        CancellationToken cancellationToken,
        string? query = null,
        Func<HttpContent>? upload = null)
    {
        if (_disposed)
        {
            throw new ObjectDisposedException(nameof(SnoopScanClient));
        }
        var deadline = HttpTimeoutFor(body, Timeout);
        for (var attempt = 0; ; attempt++)
        {
            try
            {
                return await SendOnceAsync(method, path, query, body, upload, deadline, cancellationToken).ConfigureAwait(false);
            }
            catch (SnoopScanException error) when (attempt < MaxRetries && ShouldRetry(error, safeToRepeat))
            {
                await Delay(RetryDelay(error, attempt), cancellationToken).ConfigureAwait(false);
            }
        }
    }

    private async Task<JsonNode?> SendOnceAsync(
        HttpMethod method,
        string path,
        string? query,
        JsonObject? body,
        Func<HttpContent>? upload,
        TimeSpan deadline,
        CancellationToken cancellationToken)
    {
        using var request = new HttpRequestMessage(method, BaseUrl + path + (query ?? ""));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _apiKey);
        request.Headers.TryAddWithoutValidation("User-Agent", UserAgent);
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        if (upload is not null)
        {
            // Multipart: no Content-Type of our own, so the content writes its boundary.
            request.Content = upload();
        }
        else if (body is not null)
        {
            var content = new ByteArrayContent(Encoding.UTF8.GetBytes(body.ToJsonString()));
            content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
            request.Content = content;
        }

        using var deadlineSource = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        if (deadline != System.Threading.Timeout.InfiniteTimeSpan)
        {
            deadlineSource.CancelAfter(deadline);
        }

        try
        {
            using var response = await _http
                .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, deadlineSource.Token)
                .ConfigureAwait(false);
#if NET5_0_OR_GREATER
            var bytes = await response.Content.ReadAsByteArrayAsync(deadlineSource.Token).ConfigureAwait(false);
#else
            var bytes = await response.Content.ReadAsByteArrayAsync().ConfigureAwait(false);
#endif
            return Unwrap(response, bytes);
        }
        catch (OperationCanceledException cancelled) when (cancellationToken.IsCancellationRequested)
        {
            // The caller cancelled: that is theirs to see as cancellation, not as a timeout.
            throw new OperationCanceledException(cancelled.Message, cancelled, cancellationToken);
        }
        catch (OperationCanceledException cancelled)
        {
            // Our own deadline, or the HttpClient's own Timeout on an injected client.
            throw new SnoopScanException(
                "TIMEOUT",
                $"Request to {path} timed out after {Seconds(deadline)}s",
                innerException: cancelled);
        }
        catch (HttpRequestException failure)
        {
            throw new SnoopScanException(
                "NETWORK_ERROR",
                $"Could not reach {BaseUrl}: {failure.Message}",
                innerException: failure);
        }
    }

    /// <summary>
    /// Returns the envelope's <c>data</c>, or throws. A non-JSON body means something in front
    /// of the API answered (a proxy, a load balancer, an error page), so it is INTERNAL with the
    /// status rather than a raw HTTP exception callers cannot branch on.
    /// </summary>
    private static JsonNode? Unwrap(HttpResponseMessage response, byte[] bytes)
    {
        var status = (int)response.StatusCode;
        var retryAfter = response.Headers.RetryAfter?.Delta;

        JsonObject? payload = null;
        try
        {
            payload = JsonNode.Parse(bytes) as JsonObject;
        }
        catch (JsonException)
        {
        }
        catch (ArgumentException)
        {
        }

        if (payload is null || !payload.ContainsKey("success"))
        {
            throw new SnoopScanException(
                "INTERNAL",
                $"Non-JSON response from the API (HTTP {status})",
                new JsonObject { ["status_code"] = status },
                status,
                retryAfter);
        }

        if (payload["success"] is JsonValue ok && ok.GetValueKind() == JsonValueKind.True)
        {
            var data = payload["data"];
            payload.Remove("data");
            return data;
        }

        var error = payload["error"] as JsonObject;
        var detail = error?["detail"] as JsonObject;
        throw new SnoopScanException(
            JsonRead.String(error?["code"]) ?? "INTERNAL",
            JsonRead.String(error?["message"]) ?? "Unknown error",
            detail is null ? null : (JsonObject)detail.DeepClone(),
            status,
            retryAfter);
    }

    private static string Seconds(TimeSpan span) =>
        span.TotalSeconds.ToString("0.###", CultureInfo.InvariantCulture);

    private static string Segment(string id)
    {
        if (string.IsNullOrEmpty(id))
        {
            throw new ArgumentException("An id is required.", nameof(id));
        }
        return Uri.EscapeDataString(id);
    }

    private static JsonNode? ToNode(object? value) => value switch
    {
        null => null,
        JsonNode node => node.DeepClone(),
        JsonElement element => JsonNode.Parse(element.GetRawText()),
        _ => JsonSerializer.SerializeToNode(value, value.GetType()),
    };

    /// <summary>A body of the given leading fields, then the caller's options as-is.</summary>
    private static JsonObject Body(IDictionary<string, object?>? options, params (string Key, JsonNode? Value)[] fields)
    {
        var body = new JsonObject();
        foreach (var (key, value) in fields)
        {
            body[key] = value;
        }
        Merge(body, options);
        return body;
    }

    private static void Merge(JsonObject body, IDictionary<string, object?>? options)
    {
        if (options is null)
        {
            return;
        }
        foreach (var pair in options)
        {
            body[pair.Key] = ToNode(pair.Value);
        }
    }

    private static JsonArray StringArray(IEnumerable<string> values, string paramName)
    {
        if (values is null)
        {
            throw new ArgumentNullException(paramName);
        }
        var array = new JsonArray();
        foreach (var value in values)
        {
            array.Add(JsonValue.Create(value));
        }
        return array;
    }

    private static JsonObject AsObject(JsonNode? data) => data as JsonObject ?? new JsonObject();

    private static string Required(string value, string paramName)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw new ArgumentException("A value is required.", paramName);
        }
        return value;
    }
}
