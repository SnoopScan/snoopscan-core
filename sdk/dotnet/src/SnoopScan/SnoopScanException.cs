using System;
using System.Text.Json.Nodes;

namespace SnoopScan;

/// <summary>
/// A failure reported by the API, or by this client on its behalf (<c>TIMEOUT</c>,
/// <c>NETWORK_ERROR</c>, <c>INTERNAL</c> for a non-JSON answer). Carries the API's
/// machine-readable <see cref="Code"/> so callers can branch on it: <c>BLOCKED</c> and
/// <c>TARGET_ERROR</c> mean different things and deserve different handling.
/// </summary>
/// <remarks>
/// The Python and JavaScript clients call this <c>SnoopScanError</c>; .NET names
/// exception types with an <c>Exception</c> suffix. <see cref="Exception.Message"/> is
/// <c>"CODE: message"</c>.
/// </remarks>
public class SnoopScanException : Exception
{
    /// <summary>Creates an error with a code and message.</summary>
    /// <param name="code">The machine-readable code, for example <c>BLOCKED</c>.</param>
    /// <param name="message">The human-readable message.</param>
    /// <param name="detail">Extra structured detail; empty when null.</param>
    /// <param name="status">The HTTP status, or null when there was no response.</param>
    /// <param name="retryAfter">The response's <c>Retry-After</c>, when it had one.</param>
    /// <param name="innerException">The underlying cause, if any.</param>
    public SnoopScanException(
        string code,
        string message,
        JsonObject? detail = null,
        int? status = null,
        TimeSpan? retryAfter = null,
        Exception? innerException = null)
        : base($"{code}: {message}", innerException)
    {
        Code = code;
        ApiMessage = message;
        Detail = detail ?? new JsonObject();
        Status = status;
        RetryAfter = retryAfter;
    }

    /// <summary>The machine-readable code, for example <c>BLOCKED</c> or <c>RATE_LIMITED</c>.</summary>
    public string Code { get; }

    /// <summary>The message alone, without the code prefix that <see cref="Exception.Message"/> carries.</summary>
    public string ApiMessage { get; }

    /// <summary>Structured detail from the API. Empty when the API sent none.</summary>
    public JsonObject Detail { get; }

    /// <summary>The HTTP status of the response, or null when no response arrived.</summary>
    public int? Status { get; }

    /// <summary>How long the API asked us to wait, from a <c>Retry-After</c> header.</summary>
    public TimeSpan? RetryAfter { get; }

    /// <summary>The target refused us (<c>BLOCKED</c>). Retrying as-is will not help.</summary>
    public bool IsBlocked => Code == "BLOCKED";

    /// <summary>
    /// The site responded, but not with the page (<c>TARGET_ERROR</c>): a genuine 404 or 5xx,
    /// not us being blocked. Retrying will not help.
    /// </summary>
    public bool IsTargetError => Code == "TARGET_ERROR";

    /// <summary>The API's rate limiter refused the request (<c>RATE_LIMITED</c>).</summary>
    public bool IsRateLimited => Code == "RATE_LIMITED";
}
