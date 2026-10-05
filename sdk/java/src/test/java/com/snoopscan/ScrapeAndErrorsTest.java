package com.snoopscan;

import static org.testng.Assert.assertEquals;
import static org.testng.Assert.assertFalse;
import static org.testng.Assert.assertNull;
import static org.testng.Assert.assertTrue;
import static org.testng.Assert.expectThrows;

import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.testng.annotations.Test;

public class ScrapeAndErrorsTest {

    @Test
    public void scrapeSendsTheBodyAndHeadersAndParsesTheDocument() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"markdown\":\"# Hi\",\"links\":[\"https://example.com/a\"],"
                    + "\"metadata\":{\"title\":\"Example\",\"url\":\"https://example.com/\",\"pageType\":\"article\","
                    + "\"wordCount\":42,\"extractionConfidence\":0.3},"
                    + "\"cost\":{\"tier\":\"http\",\"tiers_attempted\":[\"cache\",\"http\"],\"proxy_used\":true,"
                    + "\"proxy_bytes\":1234,\"browser_ms\":0,\"cached\":false},"
                    + "\"brandNewField\":{\"x\":1}}");
            Map<String, Object> options = new LinkedHashMap<>();
            options.put("formats", Arrays.asList("markdown", "links"));
            options.put("onlyMainContent", true);

            Document doc = api.client().scrape("https://example.com/", options);

            MockApi.Recorded req = api.last();
            assertEquals(req.method, "POST");
            assertEquals(req.path, "/v1/scrape");
            assertEquals(req.header("Authorization"), "Bearer sk_test");
            assertEquals(req.header("User-Agent"), "snoopscan-java/0.1.0");
            assertEquals(req.header("Accept"), "application/json");
            assertEquals(req.header("Content-Type"), "application/json");
            Map<String, Object> body = req.json();
            assertEquals(body.get("url"), "https://example.com/");
            assertEquals(body.get("formats"), Arrays.asList("markdown", "links"));
            assertEquals(body.get("onlyMainContent"), true);

            assertEquals(doc.getMarkdown(), "# Hi");
            assertEquals(doc.getTitle(), "Example");
            assertEquals(doc.getUrl(), "https://example.com/");
            assertEquals(doc.getPageType(), "article");
            assertEquals(doc.getWordCount(), 42);
            assertTrue(doc.isSuspect());
            assertEquals(doc.getLinks(), Arrays.asList("https://example.com/a"));
            assertNull(doc.getJson());
            assertEquals(doc.getCost().getTier(), "http");
            assertEquals(doc.getCost().getTiersAttempted(), Arrays.asList("cache", "http"));
            assertTrue(doc.getCost().isProxyUsed());
            assertEquals(doc.getCost().getProxyBytes(), 1234L);
            assertFalse(doc.getCost().isCached());
            assertTrue(doc.getRaw().containsKey("brandNewField"));
            // Integers stay Long in generic maps.
            assertEquals(Json.map(doc.getRaw().get("brandNewField")).get("x"), 1L);
        }
    }

    @Test
    public void documentDefaultsWhenMetadataIsMissing() {
        Document doc = Document.fromMap(new LinkedHashMap<>());
        assertEquals(doc.getPageType(), "unknown");
        assertEquals(doc.getWordCount(), 0);
        assertEquals(doc.getExtractionConfidence(), 0.0);
        assertTrue(doc.isSuspect());
        assertTrue(doc.getLinks().isEmpty());
        assertTrue(doc.getMetadata().isEmpty());
        assertNull(doc.getCost().getTier());
        assertTrue(doc.getCost().getTiersAttempted().isEmpty());
    }

    @Test
    public void errorEnvelopeBecomesSnoopScanException() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(502, "{\"success\":false,\"error\":{\"code\":\"BLOCKED\",\"message\":\"The site refused us\","
                    + "\"detail\":{\"tier\":\"browser\"}}}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().scrape("https://example.com/"));
            assertEquals(e.getCode(), "BLOCKED");
            assertEquals(e.getApiMessage(), "The site refused us");
            assertEquals(e.getMessage(), "BLOCKED: The site refused us");
            assertEquals(e.getDetail().get("tier"), "browser");
            assertEquals(e.getStatus(), 502);
            assertNull(e.getRetryAfter());
            assertTrue(e.isBlocked());
            assertFalse(e.isTargetError());
            assertFalse(e.isRateLimited());
        }
    }

    @Test
    public void predicatesMatchTheirCodes() {
        assertTrue(new SnoopScanException("TARGET_ERROR", "404").isTargetError());
        assertTrue(new SnoopScanException("RATE_LIMITED", "slow down").isRateLimited());
        SnoopScanException plain = new SnoopScanException("FETCH_FAILED", "nope");
        assertFalse(plain.isBlocked());
        assertTrue(plain.getDetail().isEmpty());
        assertEquals(plain.getStatus(), 0);
    }

    @Test
    public void unreachableApiIsNetworkError() {
        SnoopScan client = SnoopScan.builder()
                .apiKey("sk_test")
                .baseUrl("http://127.0.0.1:1")
                .env(name -> null)
                .build();
        SnoopScanException e = expectThrows(SnoopScanException.class, () -> client.scrape("https://example.com/"));
        assertEquals(e.getCode(), "NETWORK_ERROR");
        assertTrue(e.getApiMessage().startsWith("Could not reach http://127.0.0.1:1: "), e.getApiMessage());
        assertEquals(e.getStatus(), 0);
    }

    @Test
    public void mapReturnsLinks() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"links\":[{\"url\":\"https://example.com/a\",\"title\":\"A\",\"source\":\"sitemap\"},"
                    + "\"https://example.com/b\"]}");
            List<MapLink> links = api.client().map("https://example.com/");
            assertEquals(links.size(), 2);
            assertEquals(links.get(0).getUrl(), "https://example.com/a");
            assertEquals(links.get(0).getTitle(), "A");
            assertEquals(links.get(0).getSource(), "sitemap");
            assertEquals(links.get(1).getUrl(), "https://example.com/b");
            assertEquals(api.last().path, "/v1/map");

            api.ok("{}");
            assertTrue(api.client().map("https://example.com/").isEmpty());
        }
    }
}
