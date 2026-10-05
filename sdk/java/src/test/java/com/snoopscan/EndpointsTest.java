package com.snoopscan;

import static org.testng.Assert.assertEquals;
import static org.testng.Assert.assertFalse;
import static org.testng.Assert.assertNull;
import static org.testng.Assert.assertTrue;
import static org.testng.Assert.expectThrows;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.testng.annotations.Test;

public class EndpointsTest {

    // -- extract -------------------------------------------------------------

    @Test
    public void extractWithATemplateSendsNoSchema() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("[{\"url\":\"https://shop.example/p/1\",\"data\":{\"name\":\"Mug\"},\"confidence\":0.9,\"error\":null}]");
            List<Map<String, Object>> rows = api.client().extract(ExtractRequest.builder()
                    .urls("https://shop.example/p/1")
                    .template("product")
                    .build());
            assertEquals(rows.size(), 1);
            assertEquals(Json.map(rows.get(0).get("data")).get("name"), "Mug");
            Map<String, Object> body = api.last().json();
            assertEquals(api.last().path, "/v1/extract");
            assertEquals(body.get("urls"), Collections.singletonList("https://shop.example/p/1"));
            assertEquals(body.get("template"), "product");
            assertFalse(body.containsKey("schema"));
            assertFalse(body.containsKey("prompt"));
        }
    }

    @Test
    public void extractWithASchemaAndPrompt() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("[]");
            Map<String, Object> schema = new LinkedHashMap<>();
            schema.put("type", "object");
            schema.put("properties", Collections.singletonMap("name", Collections.singletonMap("type", "string")));
            api.client().extract(ExtractRequest.builder()
                    .urls(Arrays.asList("https://a.example", "https://b.example"))
                    .schema(schema)
                    .prompt("Extract product details")
                    .option("scrapeOptions", Collections.singletonMap("onlyMainContent", true))
                    .build());
            Map<String, Object> body = api.last().json();
            assertEquals(body.get("schema"), schema);
            assertEquals(body.get("prompt"), "Extract product details");
            assertFalse(body.containsKey("template"));
            assertEquals(Json.map(body.get("scrapeOptions")).get("onlyMainContent"), true);
        }
    }

    @Test
    public void extractWithBothOrNeitherIsRefusedBeforeSending() throws Exception {
        try (MockApi api = new MockApi()) {
            SnoopScan client = api.client();
            IllegalArgumentException both = expectThrows(IllegalArgumentException.class,
                    () -> client.extract(ExtractRequest.builder()
                            .urls("https://a.example")
                            .schema(Collections.singletonMap("type", "object"))
                            .template("product")
                            .build()));
            assertEquals(both.getMessage(),
                    "give either schema or template, not both and not neither: a template IS a schema");
            expectThrows(IllegalArgumentException.class,
                    () -> client.extract(ExtractRequest.builder().urls("https://a.example").build()));
            assertEquals(api.requests().size(), 0);
        }
    }

    @Test
    public void templatesUnwrapsTheList() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"templates\":[{\"name\":\"product\",\"fields\":[\"name\",\"price\"]}]}");
            List<Map<String, Object>> templates = api.client().templates();
            assertEquals(templates.get(0).get("name"), "product");
            assertEquals(api.last().method, "GET");
            assertEquals(api.last().path, "/v1/templates");
        }
    }

    // -- crawl ---------------------------------------------------------------

    @Test
    public void crawlAndWaitPollsThenFollowsCursors() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"job_1\",\"status\":\"scraping\"}");
            api.ok("{\"id\":\"job_1\",\"status\":\"scraping\",\"total\":3,\"completed\":1}");
            api.ok("{\"id\":\"job_1\",\"status\":\"completed\",\"total\":3,\"completed\":3}");
            api.ok("{\"pages\":[{\"markdown\":\"one\"},{\"markdown\":\"two\"}],"
                    + "\"next\":\"https://api.snoopscan.com/v1/crawl/job_1/pages?limit=50&cursor=abc%2B1\"}");
            api.ok("{\"pages\":[{\"markdown\":\"three\"}]}");

            List<Document> docs = api.client().crawlAndWait(
                    "https://example.com/",
                    Collections.singletonMap("limit", 3),
                    Duration.ofMillis(5),
                    Duration.ofSeconds(30));

            assertEquals(docs.size(), 3);
            assertEquals(docs.get(2).getMarkdown(), "three");
            List<MockApi.Recorded> reqs = api.requests();
            assertEquals(reqs.size(), 5);
            assertEquals(reqs.get(0).path, "/v1/crawl");
            assertEquals(reqs.get(0).json().get("limit"), 3L);
            assertEquals(reqs.get(1).path, "/v1/crawl/job_1");
            assertEquals(reqs.get(3).path, "/v1/crawl/job_1/pages");
            assertFalse(reqs.get(3).query().containsKey("cursor"));
            assertEquals(reqs.get(4).query().get("cursor"), "abc+1");
            assertEquals(reqs.get(4).query().get("limit"), "50");
        }
    }

    @Test
    public void crawlAndWaitGivesUpAtMaxWait() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"job_9\",\"status\":\"scraping\"}");
            api.sticky().ok("{\"id\":\"job_9\",\"status\":\"scraping\"}");
            SnoopScanException e = expectThrows(SnoopScanException.class,
                    () -> api.client().crawlAndWait("https://example.com/", null,
                            Duration.ofMillis(20), Duration.ofMillis(100)));
            assertEquals(e.getCode(), "TIMEOUT");
            assertEquals(e.getApiMessage(), "Crawl job_9 did not finish within 0.1s");
        }
    }

    @Test
    public void crawlPagesParsesTheNextCursor() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"pages\":[{\"markdown\":\"a\",\"metadata\":{\"url\":\"https://example.com/a\"}}],"
                    + "\"next\":\"https://api.snoopscan.com/v1/crawl/job%201/pages?cursor=c2&limit=10\"}");
            CrawlPage page = api.client().crawlPages("job 1", null, 10);
            assertEquals(page.getNextCursor(), "c2");
            assertEquals(page.getDocuments().get(0).getUrl(), "https://example.com/a");
            assertEquals(api.last().path, "/v1/crawl/job%201/pages");
            assertEquals(api.last().query().get("limit"), "10");

            api.ok("{\"pages\":[]}");
            assertNull(api.client().crawlPages("job_1", "c2").getNextCursor());
            assertEquals(api.last().query().get("cursor"), "c2");
        }
    }

    @Test
    public void crawlJobEndpoints() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"job_1\",\"status\":\"cancelled\"}");
            CrawlJob cancelled = api.client().cancelCrawl("job_1");
            assertTrue(cancelled.isFinished());
            assertEquals(api.last().method, "DELETE");
            assertEquals(api.last().path, "/v1/crawl/job_1");

            api.ok("{\"errors\":[{\"url\":\"https://example.com/x\",\"error\":\"404\"}]}");
            assertEquals(api.client().crawlErrors("job_1").get(0).get("error"), "404");
            assertEquals(api.last().path, "/v1/crawl/job_1/errors");

            api.ok("{}");
            assertTrue(api.client().crawlErrors("job_1").isEmpty());
        }
    }

    @Test
    public void batchEndpoints() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"b1\",\"status\":\"scraping\"}");
            CrawlJob job = api.client().batchScrape(Arrays.asList("https://a.example", "https://b.example"),
                    Collections.singletonMap("formats", Collections.singletonList("markdown")));
            assertFalse(job.isFinished());
            assertEquals(api.last().path, "/v1/batch/scrape");
            assertEquals(api.last().json().get("urls"), Arrays.asList("https://a.example", "https://b.example"));

            api.ok("{\"id\":\"b1\",\"status\":\"completed\"}");
            assertTrue(api.client().batchStatus("b1").isFinished());
            assertEquals(api.last().path, "/v1/batch/b1");

            api.ok("{\"pages\":[{\"markdown\":\"x\"}]}");
            assertEquals(api.client().batchPages("b1").getDocuments().size(), 1);
            assertEquals(api.last().path, "/v1/batch/b1/pages");
        }
    }

    // -- parse ---------------------------------------------------------------

    @Test
    public void parseContentUploadsAMultipartFile() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"markdown\":\"hello\",\"kind\":\"txt\"}");
            Map<String, Object> out = api.client().parse(ParseInput.content("hello world", "notes.txt"));
            assertEquals(out.get("markdown"), "hello");
            MockApi.Recorded req = api.last();
            assertEquals(req.path, "/v1/parse");
            assertEquals(req.method, "POST");
            String contentType = req.header("Content-Type");
            assertTrue(contentType.startsWith("multipart/form-data; boundary="), contentType);
            String boundary = contentType.substring(contentType.indexOf("boundary=") + 9);
            String body = req.bodyText();
            assertTrue(body.startsWith("--" + boundary + "\r\n"), body);
            assertTrue(body.contains("Content-Disposition: form-data; name=\"file\"; filename=\"notes.txt\""), body);
            assertTrue(body.contains("\r\n\r\nhello world\r\n--" + boundary + "--"), body);
        }
    }

    @Test
    public void parseDefaultFilenamesAndPaths() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{}");
            api.client().parse(ParseInput.content("text only"));
            assertTrue(api.last().bodyText().contains("filename=\"document.txt\""));

            api.ok("{}");
            api.client().parse(ParseInput.content(new byte[] {1, 2, 3}));
            assertTrue(api.last().bodyText().contains("filename=\"document\""));

            Path file = Files.createTempFile("snoopscan-report", ".pdf");
            try {
                byte[] pdf = "%PDF-1.4 ÿ binary".getBytes(StandardCharsets.ISO_8859_1);
                Files.write(file, pdf);
                api.ok("{}");
                api.client().parse(ParseInput.path(file));
                MockApi.Recorded req = api.last();
                assertTrue(req.bodyText().contains("filename=\"" + file.getFileName() + "\""));
                String raw = new String(req.body, StandardCharsets.ISO_8859_1);
                assertTrue(raw.contains(new String(pdf, StandardCharsets.ISO_8859_1)), "bytes survive");
            } finally {
                Files.deleteIfExists(file);
            }
        }
    }

    @Test
    public void parseUrlScrapesWithThePdfParserAndReshapes() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"markdown\":\"# Report\",\"metadata\":{\"sourceURL\":\"https://example.com/r.pdf\","
                    + "\"title\":\"Report\"},\"cost\":{\"tier\":\"http\"}}");
            Map<String, Object> out = api.client().parse(ParseInput.url("https://example.com/r.pdf?x=1"));
            MockApi.Recorded req = api.last();
            assertEquals(req.path, "/v1/scrape");
            Map<String, Object> body = req.json();
            assertEquals(body.get("url"), "https://example.com/r.pdf?x=1");
            assertEquals(body.get("formats"), Collections.singletonList("markdown"));
            assertEquals(body.get("parsers"), Collections.singletonList("pdf"));
            assertEquals(out.get("markdown"), "# Report");
            assertEquals(out.get("url"), "https://example.com/r.pdf");
            assertEquals(out.get("kind"), "url");
            assertEquals(Json.map(out.get("metadata")).get("title"), "Report");
            assertEquals(Json.map(out.get("cost")).get("tier"), "http");

            api.ok("{}");
            Map<String, Object> empty = api.client().parse(ParseInput.url("https://example.com/x"));
            assertEquals(empty.get("markdown"), "");
            assertEquals(empty.get("url"), "https://example.com/x");
        }
    }

    @Test
    public void parseRefusesADocxUrlAndMissingInput() throws Exception {
        try (MockApi api = new MockApi()) {
            IllegalArgumentException e = expectThrows(IllegalArgumentException.class,
                    () -> api.client().parse(ParseInput.url("https://example.com/Contract.DOCX?dl=1")));
            assertEquals(e.getMessage(),
                    "A Word document is read from a file, not a URL: download it and pass a path.");
            IllegalArgumentException none = expectThrows(IllegalArgumentException.class,
                    () -> api.client().parse(null));
            assertEquals(none.getMessage(), "parse takes exactly one of url, path or content");
            expectThrows(IllegalArgumentException.class, () -> ParseInput.url(""));
            expectThrows(IllegalArgumentException.class, () -> ParseInput.content((byte[]) null));
            assertEquals(api.requests().size(), 0);
        }
    }

    // -- monitors ------------------------------------------------------------

    @Test
    public void monitorEndpoints() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"m1\"}");
            api.client().createMonitor("Pricing", "https://example.com/pricing",
                    Collections.singletonMap("intervalMinutes", 60));
            Map<String, Object> one = api.last().json();
            assertEquals(api.last().path, "/v1/monitor");
            assertEquals(one.get("name"), "Pricing");
            assertEquals(one.get("url"), "https://example.com/pricing");
            assertFalse(one.containsKey("urls"));
            assertEquals(one.get("intervalMinutes"), 60L);

            api.ok("{\"id\":\"m2\"}");
            api.client().createMonitor("Docs", Arrays.asList("https://a.example", "https://b.example"));
            Map<String, Object> many = api.last().json();
            assertEquals(many.get("urls"), Arrays.asList("https://a.example", "https://b.example"));
            assertFalse(many.containsKey("url"));

            api.ok("{\"monitors\":[{\"id\":\"m1\"},{\"id\":\"m2\"}]}");
            assertEquals(api.client().monitors().size(), 2);

            api.ok("{\"id\":\"m1\",\"name\":\"Pricing\"}");
            assertEquals(api.client().monitor("m1").get("name"), "Pricing");
            assertEquals(api.last().path, "/v1/monitor/m1");

            api.ok("null");
            api.client().deleteMonitor("m1");
            assertEquals(api.last().method, "DELETE");
            assertEquals(api.last().path, "/v1/monitor/m1");

            api.ok("{\"counts\":{\"same\":1}}");
            assertTrue(api.client().runMonitor("m1").containsKey("counts"));
            assertEquals(api.last().path, "/v1/monitor/m1/run");
            assertEquals(api.last().bodyText(), "{}");

            api.ok("{\"checks\":[{\"id\":\"c1\"}]}");
            assertEquals(api.client().monitorChecks("m1").size(), 1);
            assertEquals(api.last().path, "/v1/monitor/m1/checks");
            assertEquals(api.last().query().get("limit"), "20");
        }
    }

    @Test
    public void runMonitorIsNotRetriedOnAServerError() throws Exception {
        try (MockApi api = new MockApi()) {
            api.reply(502, "bad gateway");
            api.ok("{}");
            expectThrows(SnoopScanException.class, () -> api.client().runMonitor("m1"));
            assertEquals(api.requests().size(), 1);
        }
    }

    // -- platforms, company, domain -------------------------------------------

    @Test
    public void domainReportScreenAndSnapshotsHitTheirPaths() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"domain\":\"acme.com\"}");
            api.client().domainReport("acme.com", Collections.singletonMap("depth", "buyer"));
            assertEquals(api.last().path, "/v1/domain/report");
            assertEquals(api.last().json().get("domain"), "acme.com");
            assertEquals(api.last().json().get("depth"), "buyer");

            api.ok("{\"results\":[]}");
            api.client().domainScreen(Arrays.asList("a.com", "b.com"), Collections.singletonMap("dns", false));
            assertEquals(api.last().path, "/v1/domain/screen");
            assertEquals(api.last().json().get("domains"), Arrays.asList("a.com", "b.com"));
            assertEquals(api.last().json().get("dns"), false);

            api.ok("{}");
            api.client().domainSnapshots("acme.com", Collections.singletonMap("years", Arrays.asList(2019, 2020)));
            assertEquals(api.last().path, "/v1/domain/history/snapshots");
            assertEquals(api.last().json().get("domain"), "acme.com");
            assertEquals(api.last().json().get("years"), Arrays.asList(2019L, 2020L));
        }
    }

    @Test
    public void readEndpointsSendTheirBodies() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"platform\":\"shopify\"}");
            assertEquals(api.client().products("https://store.example").get("platform"), "shopify");
            assertEquals(api.last().path, "/v1/products");
            assertEquals(api.last().json().get("url"), "https://store.example");

            api.ok("{}");
            api.client().posts("https://blog.example", Collections.singletonMap("limit", 5));
            assertEquals(api.last().path, "/v1/posts");
            assertEquals(api.last().json().get("limit"), 5L);

            api.ok("{}");
            api.client().company("acme.com", Collections.singletonMap("contacts", false));
            assertEquals(api.last().path, "/v1/company");
            assertEquals(api.last().json().get("url"), "acme.com");

            api.ok("{}");
            api.client().domain("acme.com");
            assertEquals(api.last().path, "/v1/domain");
            assertEquals(api.last().json().get("domain"), "acme.com");

            api.ok("{\"web\":[]}");
            api.client().search("widgets", Collections.singletonMap("limit", 3));
            assertEquals(api.last().path, "/v1/search");
            assertEquals(api.last().json().get("query"), "widgets");
        }
    }
}
