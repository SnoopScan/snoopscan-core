package com.snoopscan;

import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * What a request actually cost. Failed requests carry no cost, so every field
 * has an empty default: {@code null}, 0, {@code false} or an empty list.
 *
 * <p>A cache hit reports the accounting of the fetch that filled it, so
 * {@link #getTier()} is never {@code null} on a page that was really fetched once.
 */
public final class Cost {

    private final String tier;
    private final List<String> tiersAttempted;
    private final boolean proxyUsed;
    private final String proxyType;
    private final long proxyBytes;
    private final long browserMs;
    private final String extractionPath;
    private final boolean cached;

    private Cost(Map<String, Object> raw) {
        this.tier = Json.string(raw.get("tier"));
        this.tiersAttempted = Collections.unmodifiableList(Json.strings(raw.get("tiers_attempted")));
        this.proxyUsed = Json.bool(raw.get("proxy_used"));
        this.proxyType = Json.string(raw.get("proxy_type"));
        this.proxyBytes = Json.number(raw.get("proxy_bytes"));
        this.browserMs = Json.number(raw.get("browser_ms"));
        this.extractionPath = Json.string(raw.get("extraction_path"));
        this.cached = Json.bool(raw.get("cached"));
    }

    /**
     * Reads a cost object as the API sends it (snake_case keys).
     *
     * @param raw the {@code cost} object; {@code null} gives an empty cost
     * @return the cost
     */
    public static Cost fromMap(Map<String, Object> raw) {
        return new Cost(raw == null ? Collections.<String, Object>emptyMap() : raw);
    }

    /**
     * The tier that answered.
     *
     * @return the tier, or {@code null}
     */
    public String getTier() {
        return tier;
    }

    /**
     * Every tier tried, in order.
     *
     * @return an unmodifiable list, never {@code null}
     */
    public List<String> getTiersAttempted() {
        return tiersAttempted;
    }

    /**
     * Whether a proxy carried the request.
     *
     * @return {@code true} when a proxy was used
     */
    public boolean isProxyUsed() {
        return proxyUsed;
    }

    /**
     * The kind of proxy used.
     *
     * @return the proxy type, or {@code null}
     */
    public String getProxyType() {
        return proxyType;
    }

    /**
     * Bytes sent through a proxy.
     *
     * @return the byte count, 0 when none
     */
    public long getProxyBytes() {
        return proxyBytes;
    }

    /**
     * Milliseconds a browser ran for this request.
     *
     * @return the milliseconds, 0 when none
     */
    public long getBrowserMs() {
        return browserMs;
    }

    /**
     * How the content was extracted.
     *
     * @return the extraction path, or {@code null}
     */
    public String getExtractionPath() {
        return extractionPath;
    }

    /**
     * Whether the answer came from cache.
     *
     * @return {@code true} for a cache hit
     */
    public boolean isCached() {
        return cached;
    }

    @Override
    public String toString() {
        return "Cost{tier=" + tier + ", tiersAttempted=" + tiersAttempted + ", proxyUsed=" + proxyUsed
                + ", proxyType=" + proxyType + ", proxyBytes=" + proxyBytes + ", browserMs=" + browserMs
                + ", extractionPath=" + extractionPath + ", cached=" + cached + "}";
    }
}
