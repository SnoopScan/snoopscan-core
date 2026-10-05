package com.snoopscan;

import java.util.Collections;
import java.util.Map;

/** A crawl or batch job: its id, where it has got to, and what it has cost so far. */
public final class CrawlJob {

    private final String id;
    private final String status;
    private final int total;
    private final int completed;
    private final int failed;
    private final Map<String, Object> cost;
    private final Map<String, Object> raw;

    private CrawlJob(Map<String, Object> data) {
        this.raw = Collections.unmodifiableMap(data);
        this.id = Json.string(data.get("id"));
        this.status = Json.string(data.get("status"));
        this.total = (int) Json.number(data.get("total"));
        this.completed = (int) Json.number(data.get("completed"));
        this.failed = (int) Json.number(data.get("failed"));
        this.cost = Collections.unmodifiableMap(Json.map(data.get("cost")));
    }

    /**
     * Reads a job from an API payload.
     *
     * @param data the payload; {@code null} gives an empty job
     * @return the job
     */
    public static CrawlJob fromMap(Map<String, Object> data) {
        return new CrawlJob(data == null ? Collections.<String, Object>emptyMap() : data);
    }

    /**
     * The job id.
     *
     * @return the id
     */
    public String getId() {
        return id;
    }

    /**
     * The job status, e.g. {@code scraping}, {@code completed}, {@code failed} or {@code cancelled}.
     *
     * @return the status
     */
    public String getStatus() {
        return status;
    }

    /**
     * Pages the job has found so far.
     *
     * @return the total, 0 when unknown
     */
    public int getTotal() {
        return total;
    }

    /**
     * Pages done.
     *
     * @return the count
     */
    public int getCompleted() {
        return completed;
    }

    /**
     * Pages that failed.
     *
     * @return the count
     */
    public int getFailed() {
        return failed;
    }

    /**
     * The job's cost so far.
     *
     * @return an unmodifiable map, empty when absent
     */
    public Map<String, Object> getCost() {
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
     * Whether the job has stopped: completed, failed or cancelled.
     *
     * @return {@code true} once no more pages will arrive
     */
    public boolean isFinished() {
        return "completed".equals(status) || "failed".equals(status) || "cancelled".equals(status);
    }

    @Override
    public String toString() {
        return "CrawlJob{id=" + id + ", status=" + status + ", total=" + total + ", completed=" + completed
                + ", failed=" + failed + "}";
    }
}
