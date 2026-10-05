using System;

namespace SnoopScan;

/// <summary>
/// Settings for a <see cref="SnoopScanClient"/>. Every field is optional: the API key and
/// base URL fall back to the <c>SNOOPSCAN_API_KEY</c> and <c>SNOOPSCAN_BASE_URL</c>
/// environment variables.
/// </summary>
public sealed class SnoopScanOptions
{
    /// <summary>
    /// The API key. When null or empty, <c>SNOOPSCAN_API_KEY</c> is read. Create one at
    /// https://snoopscan.com/app/keys.
    /// </summary>
    public string? ApiKey { get; set; }

    /// <summary>
    /// Where the API lives. When null or empty, <c>SNOOPSCAN_BASE_URL</c> is read, else
    /// <see cref="SnoopScanClient.DefaultBaseUrl"/>. A self-hosted engine is usually
    /// <c>http://localhost:8099</c>. Trailing slashes are removed.
    /// </summary>
    public string? BaseUrl { get; set; }

    /// <summary>
    /// The client's own deadline for one HTTP request, 120 seconds by default. A request
    /// body carrying a larger engine <c>timeout</c> widens it for that request.
    /// </summary>
    public TimeSpan Timeout { get; set; } = TimeSpan.FromSeconds(120);

    /// <summary>
    /// Retries after the first attempt, 2 by default (so up to 3 attempts). 0 disables
    /// retries. See the README for which failures are retried.
    /// </summary>
    public int MaxRetries { get; set; } = 2;
}
