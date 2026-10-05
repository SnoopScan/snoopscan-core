using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;

namespace SnoopScan.Tests;

/// <summary>One request as the handler saw it.</summary>
internal sealed record RecordedRequest(
    HttpMethod Method,
    Uri Uri,
    IReadOnlyDictionary<string, string> Headers,
    string? ContentType,
    byte[] Body)
{
    public string Path => Uri.AbsolutePath;

    public string BodyText => Encoding.UTF8.GetString(Body);

    public JsonObject Json => (JsonObject)JsonNode.Parse(Body)!;

    public string Header(string name) => Headers.TryGetValue(name, out var value) ? value : "";
}

/// <summary>
/// An HttpMessageHandler that records every request and answers from a queue, so the client
/// runs its real HTTP code path with no network.
/// </summary>
internal sealed class MockHttp : HttpMessageHandler
{
    private readonly Queue<Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>>> _answers = new();

    public List<RecordedRequest> Requests { get; } = new();

    /// <summary>Used once the queue is empty; throws by default so a stray request fails the test.</summary>
    public Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>>? Fallback { get; set; }

    public MockHttp Respond(int status, string body, params (string Name, string Value)[] headers)
    {
        _answers.Enqueue((_, _) => Task.FromResult(Make(status, body, headers)));
        return this;
    }

    public MockHttp Ok(JsonNode? data) =>
        Respond(200, new JsonObject { ["success"] = true, ["data"] = data }.ToJsonString());

    public MockHttp Error(int status, string code, string message, JsonObject? detail = null, params (string Name, string Value)[] headers)
    {
        var error = new JsonObject { ["code"] = code, ["message"] = message };
        if (detail is not null)
        {
            error["detail"] = detail;
        }
        return Respond(status, new JsonObject { ["success"] = false, ["error"] = error }.ToJsonString(), headers);
    }

    public MockHttp Answer(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> answer)
    {
        _answers.Enqueue(answer);
        return this;
    }

    public static HttpResponseMessage Make(int status, string body, params (string Name, string Value)[] headers)
    {
        var response = new HttpResponseMessage((HttpStatusCode)status)
        {
            Content = new StringContent(body, Encoding.UTF8),
        };
        foreach (var (name, value) in headers)
        {
            response.Headers.TryAddWithoutValidation(name, value);
        }
        return response;
    }

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var header in request.Headers)
        {
            headers[header.Key] = string.Join(", ", header.Value);
        }
        byte[] body = Array.Empty<byte>();
        string? contentType = null;
        if (request.Content is not null)
        {
            foreach (var header in request.Content.Headers)
            {
                headers[header.Key] = string.Join(", ", header.Value);
            }
            contentType = request.Content.Headers.ContentType?.ToString();
            body = await request.Content.ReadAsByteArrayAsync(cancellationToken);
        }
        Requests.Add(new RecordedRequest(request.Method, request.RequestUri!, headers, contentType, body));

        if (_answers.Count > 0)
        {
            return await _answers.Dequeue()(request, cancellationToken);
        }
        if (Fallback is not null)
        {
            return await Fallback(request, cancellationToken);
        }
        throw new InvalidOperationException($"Unexpected request: {request.Method} {request.RequestUri}");
    }
}

internal static class TestClient
{
    public const string BaseUrl = "http://api.test";

    public static SnoopScanClient Create(MockHttp http, int maxRetries = 2, TimeSpan? timeout = null)
    {
        var client = new SnoopScanClient(
            new SnoopScanOptions
            {
                ApiKey = "sk_test",
                BaseUrl = BaseUrl,
                MaxRetries = maxRetries,
                Timeout = timeout ?? TimeSpan.FromSeconds(120),
            },
            new HttpClient(http) { Timeout = Timeout.InfiniteTimeSpan },
            _ => null);
        client.Delay = (_, token) => Task.Delay(TimeSpan.Zero, token);
        return client;
    }

    public static IReadOnlyList<string> Keys(JsonObject obj) => obj.Select(pair => pair.Key).ToList();
}
