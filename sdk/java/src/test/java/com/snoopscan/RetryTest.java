package com.snoopscan;

import static org.testng.Assert.assertEquals;
import static org.testng.Assert.expectThrows;

import java.time.Duration;
import java.util.Collections;
import org.testng.annotations.Test;

public class RetryTest {

    private static final String BAD_GATEWAY_PAGE = "<html><body>502 Bad Gateway</body></html>";

    @Test
    public void nonJsonBodyIsInternalAndACreateIsNotRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(502, BAD_GATEWAY_PAGE, Collections.singletonMap("Content-Type", "text/html"));
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().crawl("https://example.com/"));
            assertEquals(e.getCode(), "INTERNAL");
            assertEquals(e.getApiMessage(), "Non-JSON response from the API (HTTP 502)");
            assertEquals(e.getDetail().get("status_code"), 502L);
            assertEquals(e.getStatus(), 502);
            assertEquals(api.requests().size(), 1);
        }
    }

    @Test
    public void jsonWithoutSuccessFieldIsInternal() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(200, "{\"hello\":\"world\"}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client(0).search("widgets"));
            assertEquals(e.getCode(), "INTERNAL");
            assertEquals(e.getApiMessage(), "Non-JSON response from the API (HTTP 200)");
        }
    }

    @Test
    public void rateLimitedThenSuccessIsRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(429, "{\"success\":false,\"error\":{\"code\":\"RATE_LIMITED\",\"message\":\"slow down\"}}",
                    Collections.singletonMap("Retry-After", "0"));
            api.ok("{\"markdown\":\"ok\"}");
            Document doc = api.client().scrape("https://example.com/");
            assertEquals(doc.getMarkdown(), "ok");
            assertEquals(api.requests().size(), 2);
        }
    }

    @Test
    public void gatewayErrorOnAGetIsRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(503, "Service Unavailable", Collections.singletonMap("Content-Type", "text/plain"));
            api.ok("{\"id\":\"job_1\",\"status\":\"completed\",\"total\":3,\"completed\":3}");
            CrawlJob job = api.client().crawlStatus("job_1");
            assertEquals(job.getStatus(), "completed");
            assertEquals(job.getTotal(), 3);
            assertEquals(api.requests().size(), 2);
            assertEquals(api.last().method, "GET");
            assertEquals(api.last().path, "/v1/crawl/job_1");
        }
    }

    @Test
    public void internalEnvelopeOnAReadIsRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.fail(500, "INTERNAL", "oops");
            api.ok("{\"links\":[]}");
            api.client().map("https://example.com/");
            assertEquals(api.requests().size(), 2);
        }
    }

    @Test
    public void blockedIsTheEnginesAnswerAndIsNotRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.fail(502, "BLOCKED", "refused");
            api.ok("{\"markdown\":\"should not be reached\"}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().scrape("https://example.com/"));
            assertEquals(e.getCode(), "BLOCKED");
            assertEquals(api.requests().size(), 1);
        }
    }

    @Test
    public void serverErrorOnACreateIsNotRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(503, "Service Unavailable", Collections.singletonMap("Content-Type", "text/plain"));
            api.ok("{\"id\":\"job_1\",\"status\":\"scraping\"}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().crawl("https://example.com/"));
            assertEquals(e.getStatus(), 503);
            assertEquals(api.requests().size(), 1);
        }
    }

    @Test
    public void rateLimitedEveryTimeGivesUpAfterThreeAttempts() throws Exception {
        try (MockApi api = new MockApi()) {
            api.sticky().reply(429,
                    "{\"success\":false,\"error\":{\"code\":\"RATE_LIMITED\",\"message\":\"slow down\"}}",
                    Collections.singletonMap("Retry-After", "0"));
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client(2).crawl("https://example.com/"));
            assertEquals(e.getCode(), "RATE_LIMITED");
            assertEquals(e.getStatus(), 429);
            assertEquals(e.getRetryAfter(), Duration.ZERO);
            assertEquals(api.requests().size(), 3);
        }
    }

    @Test
    public void zeroRetriesMeansOneAttempt() throws Exception {
        try (MockApi api = new MockApi()) {
            api.sticky().reply(429,
                    "{\"success\":false,\"error\":{\"code\":\"RATE_LIMITED\",\"message\":\"slow down\"}}",
                    Collections.singletonMap("Retry-After", "0"));
            expectThrows(SnoopScanException.class, () -> api.client(0).scrape("https://example.com/"));
            assertEquals(api.requests().size(), 1);
        }
    }

    @Test
    public void clientErrorsAreNotRetried() throws Exception {
        try (MockApi api = new MockApi()) {
            api.fail(400, "INVALID_REQUEST", "bad");
            api.ok("{}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().scrape("https://example.com/"));
            assertEquals(e.getCode(), "INVALID_REQUEST");
            assertEquals(api.requests().size(), 1);
        }
    }

    @Test
    public void backoffGrowsAndIsCapped() {
        for (int i = 0; i < 20; i++) {
            long first = SnoopScan.backoff(0).toMillis();
            long second = SnoopScan.backoff(1).toMillis();
            long late = SnoopScan.backoff(10).toMillis();
            assertEquals(first >= 500 && first <= 625, true, "first " + first);
            assertEquals(second >= 1000 && second <= 1250, true, "second " + second);
            assertEquals(late >= 8000 && late <= 10000, true, "late " + late);
        }
    }
}
