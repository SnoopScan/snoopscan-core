package com.snoopscan;

import java.util.Collections;
import java.util.List;

/**
 * One page of a crawl's or batch's results, plus the cursor for the next.
 *
 * <p>Results are paginated rather than inlined because a 10,000-page crawl
 * must not arrive as a single JSON body.
 */
public final class CrawlPage {

    private final List<Document> documents;
    private final String nextCursor;

    CrawlPage(List<Document> documents, String nextCursor) {
        this.documents = Collections.unmodifiableList(documents);
        this.nextCursor = nextCursor;
    }

    /**
     * The documents on this page.
     *
     * @return an unmodifiable list
     */
    public List<Document> getDocuments() {
        return documents;
    }

    /**
     * The cursor to pass for the next page.
     *
     * @return the cursor, or {@code null} when this is the last page
     */
    public String getNextCursor() {
        return nextCursor;
    }
}
