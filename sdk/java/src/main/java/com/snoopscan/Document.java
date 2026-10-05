package com.snoopscan;

import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * A fetched, extracted page: the answer to a scrape, or one row of a crawl's
 * or batch's results.
 *
 * <p>The typed getters are a curated view. {@link #getRaw()} keeps the payload
 * exactly as it arrived, so anything the API adds later, or anything a caller
 * wants to dump verbatim, is never lost to parsing.
 */
public final class Document {

    private final String markdown;
    private final String html;
    private final String rawHtml;
    private final List<String> links;
    private final Map<String, Object> json;
    private final Map<String, Object> metadata;
    private final Cost cost;
    private final Map<String, Object> raw;

    private Document(Map<String, Object> data) {
        this.raw = Collections.unmodifiableMap(data);
        this.markdown = Json.string(data.get("markdown"));
        this.html = Json.string(data.get("html"));
        this.rawHtml = Json.string(data.get("rawHtml"));
        this.links = Collections.unmodifiableList(Json.strings(data.get("links")));
        this.json = Json.mapOrNull(data.get("json"));
        this.metadata = Collections.unmodifiableMap(Json.map(data.get("metadata")));
        this.cost = Cost.fromMap(Json.mapOrNull(data.get("cost")));
    }

    /**
     * Reads a document from a scrape payload or a crawl page row.
     *
     * @param data the payload; {@code null} gives an empty document
     * @return the document
     */
    public static Document fromMap(Map<String, Object> data) {
        return new Document(data == null ? Collections.<String, Object>emptyMap() : data);
    }

    /**
     * The page as markdown.
     *
     * @return the markdown, or {@code null} when it was not requested
     */
    public String getMarkdown() {
        return markdown;
    }

    /**
     * The cleaned HTML.
     *
     * @return the HTML, or {@code null} when it was not requested
     */
    public String getHtml() {
        return html;
    }

    /**
     * The HTML as the site sent it.
     *
     * @return the raw HTML, or {@code null} when it was not requested
     */
    public String getRawHtml() {
        return rawHtml;
    }

    /**
     * Links found on the page.
     *
     * @return an unmodifiable list, empty when none were requested
     */
    public List<String> getLinks() {
        return links;
    }

    /**
     * Structured data from the {@code json} format.
     *
     * @return the map, or {@code null} when it was not requested
     */
    public Map<String, Object> getJson() {
        return json;
    }

    /**
     * The page's metadata: title, url, pageType, wordCount, platform and more.
     *
     * @return an unmodifiable map, never {@code null}
     */
    public Map<String, Object> getMetadata() {
        return metadata;
    }

    /**
     * What this page cost to produce.
     *
     * @return the cost, never {@code null}
     */
    public Cost getCost() {
        return cost;
    }

    /**
     * The whole payload, untouched.
     *
     * @return an unmodifiable map
     */
    public Map<String, Object> getRaw() {
        return raw;
    }

    /**
     * The page title, from {@code metadata.title}.
     *
     * @return the title, or {@code null}
     */
    public String getTitle() {
        return Json.string(metadata.get("title"));
    }

    /**
     * The page URL, from {@code metadata.url}.
     *
     * @return the URL, or {@code null}
     */
    public String getUrl() {
        return Json.string(metadata.get("url"));
    }

    /**
     * What kind of page this is, from {@code metadata.pageType}.
     *
     * @return the page type, {@code "unknown"} when absent
     */
    public String getPageType() {
        Object value = metadata.get("pageType");
        return value == null ? "unknown" : String.valueOf(value);
    }

    /**
     * The page's word count, from {@code metadata.wordCount}.
     *
     * @return the word count, 0 when absent
     */
    public int getWordCount() {
        return (int) Json.number(metadata.get("wordCount"));
    }

    /**
     * How sure the engine is that it extracted the real content, 0 to 1.
     * Treat anything below 0.5 as suspect and cross-check it.
     *
     * @return the confidence, 0 when absent
     */
    public double getExtractionConfidence() {
        return Json.decimal(metadata.get("extractionConfidence"));
    }

    /**
     * Whether the extraction confidence is below 0.5.
     *
     * @return {@code true} when the content deserves a second look
     */
    public boolean isSuspect() {
        return getExtractionConfidence() < 0.5;
    }

    @Override
    public String toString() {
        return "Document{url=" + getUrl() + ", title=" + getTitle() + ", pageType=" + getPageType() + "}";
    }
}
