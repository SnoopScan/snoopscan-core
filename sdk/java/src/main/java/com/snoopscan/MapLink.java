package com.snoopscan;

import java.util.Collections;
import java.util.Map;

/** One URL found by {@link SnoopScan#map(String)}: the URL, its title when known, and where it was found. */
public final class MapLink {

    private final String url;
    private final String title;
    private final String source;

    private MapLink(String url, String title, String source) {
        this.url = url;
        this.title = title;
        this.source = source;
    }

    static MapLink from(Object value) {
        if (value instanceof Map) {
            Map<String, Object> link = Json.map(value);
            return new MapLink(
                    Json.string(link.get("url")),
                    Json.string(link.get("title")),
                    Json.string(link.get("source")));
        }
        return new MapLink(Json.string(value), null, null);
    }

    /**
     * Reads a link from an API payload.
     *
     * @param link the link object; {@code null} gives an empty link
     * @return the link
     */
    public static MapLink fromMap(Map<String, Object> link) {
        return from(link == null ? Collections.emptyMap() : link);
    }

    /**
     * The URL.
     *
     * @return the URL
     */
    public String getUrl() {
        return url;
    }

    /**
     * The page title, when the source had one.
     *
     * @return the title, or {@code null}
     */
    public String getTitle() {
        return title;
    }

    /**
     * Where the URL was found, e.g. a sitemap or a page's links.
     *
     * @return the source, or {@code null}
     */
    public String getSource() {
        return source;
    }

    @Override
    public String toString() {
        return url;
    }
}
