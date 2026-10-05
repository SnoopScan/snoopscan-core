package com.snoopscan;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ThreadLocalRandom;
import java.util.function.Function;

/**
 * Java client for the SnoopScan web scraping API.
 *
 * <pre>{@code
 * SnoopScan client = SnoopScan.fromEnv();          // reads SNOOPSCAN_API_KEY
 * Document page = client.scrape("https://example.com/");
 * System.out.println(page.getMarkdown());
 * }</pre>
 *
 * <p>Method and option names are the API's own. Options are plain maps whose
 * keys are the API's camelCase field names ({@code formats},
 * {@code onlyMainContent}, {@code limit} ...), merged into the request body
 * as given, so an existing request body works unchanged.
 *
 * <p>Every call is synchronous. A client is immutable and safe to share
 * between threads.
 *
 * <p>Failures throw {@link SnoopScanException}. Invalid arguments (an extract
 * with both or neither of schema and template, a bad parse input) throw
 * {@link IllegalArgumentException} before any request is sent.
 */
public final class SnoopScan {

    /** This library's version. */
    public static final String VERSION = "0.1.0";

    /** The hosted API. A self-hosted engine is usually {@code http://localhost:8099}. */
    public static final String DEFAULT_BASE_URL = "https://api.snoopscan.com";

    /** The client's own HTTP deadline unless {@link Builder#timeout(Duration)} says otherwise. */
    public static final Duration DEFAULT_TIMEOUT = Duration.ofSeconds(120);

    /** Retries after the first attempt unless {@link Builder#maxRetries(int)} says otherwise. */
    public static final int DEFAULT_MAX_RETRIES = 2;

    static final String USER_AGENT = "snoopscan-java/" + VERSION;
    static final String NO_KEY =
            "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys";
    static final String SCHEMA_OR_TEMPLATE =
            "give either schema or template, not both and not neither: a template IS a schema";
    static final String DOCX_BY_URL =
            "A Word document is read from a file, not a URL: download it and pass a path.";

    // `timeout` (milliseconds) in a request body is the ENGINE's own budget:
    // how long it may keep trying tiers server-side. The client's own HTTP
    // deadline must outlast it, or the two race and a slow scrape surfaces as
    // a client timeout instead of the engine's clean error. 10 s of margin
    // covers connection setup and transfer outside the engine's accounting.
    private static final Duration TIMEOUT_MARGIN = Duration.ofSeconds(10);
    private static final Duration MAX_RETRY_AFTER = Duration.ofSeconds(60);
    private static final long BACKOFF_BASE_MS = 500;
    private static final long BACKOFF_CAP_MS = 8_000;
    private static final SecureRandom RANDOM = new SecureRandom();

    private final String apiKey;
    private final String baseUrl;
    private final Duration timeout;
    private final int maxRetries;
    private final HttpClient http;

    private SnoopScan(Builder builder) {
        Function<String, String> env = builder.env;
        String key = blankToNull(builder.apiKey);
        if (key == null) {
            key = blankToNull(env.apply("SNOOPSCAN_API_KEY"));
        }
        if (key == null) {
            throw new IllegalStateException(NO_KEY);
        }
        String base = blankToNull(builder.baseUrl);
        if (base == null) {
            base = blankToNull(env.apply("SNOOPSCAN_BASE_URL"));
        }
        if (base == null) {
            base = DEFAULT_BASE_URL;
        }
        this.apiKey = key;
        this.baseUrl = base.replaceAll("/+$", "");
        this.timeout = builder.timeout;
        this.maxRetries = builder.maxRetries;
        this.http = builder.httpClient != null ? builder.httpClient : HttpClient.newHttpClient();
    }

    /**
     * Starts configuring a client.
     *
     * @return a new builder
     */
    public static Builder builder() {
        return new Builder();
    }

    /**
     * A client configured from {@code SNOOPSCAN_API_KEY} and, when set,
     * {@code SNOOPSCAN_BASE_URL}.
     *
     * @return the client
     * @throws IllegalStateException when {@code SNOOPSCAN_API_KEY} is not set
     */
    public static SnoopScan fromEnv() {
        return builder().build();
    }

    /**
     * The base URL this client sends to, without a trailing slash.
     *
     * @return the base URL
     */
    public String getBaseUrl() {
        return baseUrl;
    }

    /**
     * The client's own HTTP deadline.
     *
     * @return the timeout
     */
    public Duration getTimeout() {
        return timeout;
    }

    /**
     * How many times a failed request may be retried after the first attempt.
     *
     * @return the retry count
     */
    public int getMaxRetries() {
        return maxRetries;
    }

    // -- pages ---------------------------------------------------------------

    /**
     * Fetches and extracts one URL.
     *
     * @param url the page to scrape
     * @return the page
     */
    public Document scrape(String url) {
        return scrape(url, null);
    }

    /**
     * Fetches and extracts one URL.
     *
     * @param url the page to scrape
     * @param options body fields such as {@code formats}, {@code onlyMainContent} or {@code timeout}
     * @return the page
     */
    public Document scrape(String url, Map<String, Object> options) {
        return Document.fromMap(Json.map(post("/v1/scrape", Json.body("url", url, options), true)));
    }

    // -- crawl ---------------------------------------------------------------

    /**
     * Starts a crawl. Returns at once with the job id; the crawl runs in the background.
     *
     * @param url where to start
     * @return the job
     */
    public CrawlJob crawl(String url) {
        return crawl(url, null);
    }

    /**
     * Starts a crawl. Returns at once with the job id; the crawl runs in the background.
     * Never retried on a server error, since a repeat could start a second crawl.
     *
     * @param url where to start
     * @param options body fields such as {@code limit}, {@code maxDepth} or {@code scrapeOptions}
     * @return the job
     */
    public CrawlJob crawl(String url, Map<String, Object> options) {
        return CrawlJob.fromMap(Json.map(post("/v1/crawl", Json.body("url", url, options), false)));
    }

    /**
     * Where a crawl has got to.
     *
     * @param id the job id
     * @return the job
     */
    public CrawlJob crawlStatus(String id) {
        return CrawlJob.fromMap(Json.map(get("/v1/crawl/" + segment(id), null)));
    }

    /**
     * The first page of a crawl's results, 50 documents at most.
     *
     * @param id the job id
     * @return the page
     */
    public CrawlPage crawlPages(String id) {
        return crawlPages(id, null, 50);
    }

    /**
     * One page of a crawl's results, 50 documents at most.
     *
     * @param id the job id
     * @param cursor the cursor from the previous page, or {@code null} for the first
     * @return the page
     */
    public CrawlPage crawlPages(String id, String cursor) {
        return crawlPages(id, cursor, 50);
    }

    /**
     * One page of a crawl's results.
     *
     * @param id the job id
     * @param cursor the cursor from the previous page, or {@code null} for the first
     * @param limit documents per page
     * @return the page
     */
    public CrawlPage crawlPages(String id, String cursor, int limit) {
        return pages("/v1/crawl/" + segment(id) + "/pages", cursor, limit);
    }

    /**
     * The pages a crawl could not fetch, and why.
     *
     * @param id the job id
     * @return the errors, empty when there were none
     */
    public List<Map<String, Object>> crawlErrors(String id) {
        return Json.listOfMaps(Json.map(get("/v1/crawl/" + segment(id) + "/errors", null)).get("errors"));
    }

    /**
     * Stops a crawl.
     *
     * @param id the job id
     * @return the job
     */
    public CrawlJob cancelCrawl(String id) {
        return CrawlJob.fromMap(Json.map(delete("/v1/crawl/" + segment(id))));
    }

    /**
     * Starts a crawl, waits for it to finish, then returns every page. Polls
     * every 3 seconds and gives up after 15 minutes.
     *
     * @param url where to start
     * @return every document the crawl produced
     */
    public List<Document> crawlAndWait(String url) {
        return crawlAndWait(url, null);
    }

    /**
     * Starts a crawl, waits for it to finish, then returns every page. Polls
     * every 3 seconds and gives up after 15 minutes.
     *
     * @param url where to start
     * @param options body fields for the crawl
     * @return every document the crawl produced
     */
    public List<Document> crawlAndWait(String url, Map<String, Object> options) {
        return crawlAndWait(url, options, Duration.ofSeconds(3), Duration.ofSeconds(900));
    }

    /**
     * Starts a crawl, waits for it to finish, then returns every page.
     *
     * <p>Convenience only. For anything large, start the crawl and read pages
     * as they arrive rather than holding the whole result in memory.
     *
     * @param url where to start
     * @param options body fields for the crawl
     * @param pollInterval how long to wait between status checks
     * @param maxWait how long to wait in total before throwing {@code TIMEOUT}
     * @return every document the crawl produced
     * @throws SnoopScanException with code {@code TIMEOUT} when the crawl outlasts {@code maxWait}
     */
    public List<Document> crawlAndWait(
            String url, Map<String, Object> options, Duration pollInterval, Duration maxWait) {
        CrawlJob job = crawl(url, options);
        long deadline = System.nanoTime() + maxWait.toNanos();
        boolean finished = false;
        while (System.nanoTime() < deadline) {
            if (crawlStatus(job.getId()).isFinished()) {
                finished = true;
                break;
            }
            sleep(pollInterval);
        }
        if (!finished) {
            throw new SnoopScanException(
                    "TIMEOUT", "Crawl " + job.getId() + " did not finish within " + seconds(maxWait) + "s");
        }
        List<Document> documents = new ArrayList<>();
        String cursor = null;
        do {
            CrawlPage page = crawlPages(job.getId(), cursor);
            documents.addAll(page.getDocuments());
            cursor = page.getNextCursor();
        } while (cursor != null && !cursor.isEmpty());
        return documents;
    }

    // -- batch ---------------------------------------------------------------

    /**
     * Starts scraping a list of URLs as one background job.
     *
     * @param urls the pages to scrape
     * @return the job
     */
    public CrawlJob batchScrape(List<String> urls) {
        return batchScrape(urls, null);
    }

    /**
     * Starts scraping a list of URLs as one background job. Never retried on a
     * server error, since a repeat could start a second job.
     *
     * @param urls the pages to scrape
     * @param options body fields such as {@code formats}
     * @return the job
     */
    public CrawlJob batchScrape(List<String> urls, Map<String, Object> options) {
        return CrawlJob.fromMap(Json.map(post("/v1/batch/scrape", Json.body("urls", urls, options), false)));
    }

    /**
     * Where a batch has got to.
     *
     * @param id the job id
     * @return the job
     */
    public CrawlJob batchStatus(String id) {
        return CrawlJob.fromMap(Json.map(get("/v1/batch/" + segment(id), null)));
    }

    /**
     * The first page of a batch's results, 50 documents at most.
     *
     * @param id the job id
     * @return the page
     */
    public CrawlPage batchPages(String id) {
        return batchPages(id, null, 50);
    }

    /**
     * One page of a batch's results, 50 documents at most.
     *
     * @param id the job id
     * @param cursor the cursor from the previous page, or {@code null} for the first
     * @return the page
     */
    public CrawlPage batchPages(String id, String cursor) {
        return batchPages(id, cursor, 50);
    }

    /**
     * One page of a batch's results.
     *
     * @param id the job id
     * @param cursor the cursor from the previous page, or {@code null} for the first
     * @param limit documents per page
     * @return the page
     */
    public CrawlPage batchPages(String id, String cursor, int limit) {
        return pages("/v1/batch/" + segment(id) + "/pages", cursor, limit);
    }

    // -- map, search, extract ------------------------------------------------

    /**
     * Discovers the URLs on a site without fetching page bodies. Fast and cheap.
     *
     * @param url the site
     * @return the links found
     */
    public List<MapLink> map(String url) {
        return map(url, null);
    }

    /**
     * Discovers the URLs on a site without fetching page bodies. Fast and cheap.
     *
     * @param url the site
     * @param options body fields such as {@code limit}, {@code search} or {@code includeSubdomains}
     * @return the links found
     */
    public List<MapLink> map(String url, Map<String, Object> options) {
        Object links = Json.map(post("/v1/map", Json.body("url", url, options), true)).get("links");
        List<MapLink> out = new ArrayList<>();
        for (Object link : Json.list(links)) {
            out.add(MapLink.from(link));
        }
        return out;
    }

    /**
     * Searches the web.
     *
     * @param query the search
     * @return the results
     */
    public Map<String, Object> search(String query) {
        return search(query, null);
    }

    /**
     * Searches the web, optionally scraping each result.
     *
     * @param query the search
     * @param options body fields such as {@code limit} or {@code scrapeOptions}
     * @return the results
     */
    public Map<String, Object> search(String query, Map<String, Object> options) {
        return Json.map(post("/v1/search", Json.body("query", query, options), true));
    }

    /**
     * Pulls structured fields from pages, against your schema or a named template.
     * Output is validated before it is returned, so a row with an {@code error}
     * means the page genuinely lacked the fields, not that the request should be retried.
     *
     * @param request the URLs and the schema or template
     * @return one row per URL: {@code {url, data, confidence, error}}
     * @throws IllegalArgumentException when both or neither of schema and template are set
     */
    public List<Map<String, Object>> extract(ExtractRequest request) {
        if (request == null || (request.getSchema() == null) == (request.getTemplate() == null)) {
            throw new IllegalArgumentException(SCHEMA_OR_TEMPLATE);
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("urls", request.getUrls());
        body.putAll(request.getOptions());
        if (request.getSchema() != null) {
            body.put("schema", request.getSchema());
        }
        if (request.getTemplate() != null) {
            body.put("template", request.getTemplate());
        }
        if (request.getPrompt() != null && !request.getPrompt().isEmpty()) {
            body.put("prompt", request.getPrompt());
        }
        return Json.listOfMaps(post("/v1/extract", body, true));
    }

    /**
     * The named extraction templates this deployment offers, with their fields.
     *
     * @return the templates
     */
    public List<Map<String, Object>> templates() {
        return Json.listOfMaps(Json.map(get("/v1/templates", null)).get("templates"));
    }

    // -- parse ---------------------------------------------------------------

    /**
     * Turns a document into markdown: PDF, DOCX, HTML, TXT or Markdown.
     *
     * <p>A file or in-memory document is uploaded to {@code /v1/parse}. A URL
     * is fetched by the engine through {@code /v1/scrape}, and the answer is
     * reshaped so callers need not care which ran.
     *
     * @param input exactly one of a URL, a path or content
     * @return {@code {markdown, url, kind, metadata, cost}}
     * @throws IllegalArgumentException when the input is missing, or a {@code .docx} is given by URL
     * @throws java.io.UncheckedIOException when a path cannot be read
     */
    public Map<String, Object> parse(ParseInput input) {
        if (input == null) {
            throw new IllegalArgumentException(ParseInput.EXACTLY_ONE);
        }
        if (input.getUrl() != null) {
            String url = input.getUrl();
            String pathPart = url.toLowerCase(Locale.ROOT).split("[?#]", 2)[0];
            if (pathPart.endsWith(".docx")) {
                throw new IllegalArgumentException(DOCX_BY_URL);
            }
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("url", url);
            body.put("formats", Collections.singletonList("markdown"));
            body.put("parsers", Collections.singletonList("pdf"));
            Map<String, Object> data = Json.map(post("/v1/scrape", body, true));
            Map<String, Object> meta = Json.map(data.get("metadata"));
            Object markdown = data.get("markdown");
            Object source = meta.get("sourceURL") != null ? meta.get("sourceURL") : meta.get("url");
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("markdown", markdown == null ? "" : markdown);
            out.put("url", source != null ? source : url);
            out.put("kind", "url");
            out.put("metadata", meta);
            out.put("cost", data.get("cost"));
            return out;
        }
        String filename;
        byte[] bytes;
        if (input.getPath() != null) {
            Path path = input.getPath();
            try {
                bytes = Files.readAllBytes(path);
            } catch (IOException e) {
                throw new java.io.UncheckedIOException(e);
            }
            filename = input.getFilename() != null
                    ? input.getFilename()
                    : Optional.ofNullable(path.getFileName()).map(Path::toString).orElse("document");
        } else {
            bytes = input.getContent();
            filename = input.getFilename();
        }
        String boundary = "snoopscan-" + Long.toHexString(RANDOM.nextLong()) + Long.toHexString(RANDOM.nextLong());
        byte[] multipart = multipart(boundary, "file", filename, bytes);
        return Json.map(send(
                "/v1/parse",
                () -> base("/v1/parse", timeout)
                        .header("Content-Type", "multipart/form-data; boundary=" + boundary)
                        .POST(HttpRequest.BodyPublishers.ofByteArray(multipart))
                        .build(),
                true,
                timeout));
    }

    // -- platforms, company, domain ------------------------------------------

    /**
     * Every product a store publishes, from its own catalogue endpoint
     * (Shopify, WooCommerce, Squarespace, Magento).
     *
     * @param url the store
     * @return {@code {platform, source, total, products, pages_fetched, cost}}
     */
    public Map<String, Object> products(String url) {
        return products(url, null);
    }

    /**
     * Every product a store publishes, from its own catalogue endpoint.
     *
     * @param url the store
     * @param options body fields such as {@code limit}
     * @return {@code {platform, source, total, products, pages_fetched, cost}}
     */
    public Map<String, Object> products(String url, Map<String, Object> options) {
        return Json.map(post("/v1/products", Json.body("url", url, options), true));
    }

    /**
     * A site's posts from its API (WordPress, Substack, Squarespace, Discourse)
     * or its RSS/Atom feed.
     *
     * @param url the site
     * @return {@code {platform, source, posts, cost}}
     */
    public Map<String, Object> posts(String url) {
        return posts(url, null);
    }

    /**
     * A site's posts from its API or its feed.
     *
     * @param url the site
     * @param options body fields such as {@code limit}
     * @return {@code {platform, source, posts, cost}}
     */
    public Map<String, Object> posts(String url, Map<String, Object> options) {
        return Json.map(post("/v1/posts", Json.body("url", url, options), true));
    }

    /**
     * What a company's own site says about itself: firmographics plus the
     * contacts it publishes.
     *
     * @param url the company's site or domain
     * @return {@code {domain, company, people, contacts, pagesRead, cost}}
     */
    public Map<String, Object> company(String url) {
        return company(url, null);
    }

    /**
     * What a company's own site says about itself. Pass {@code contacts: false}
     * for firmographics only.
     *
     * @param url the company's site or domain
     * @param options body fields such as {@code contacts}
     * @return {@code {domain, company, people, contacts, pagesRead, cost}}
     */
    public Map<String, Object> company(String url, Map<String, Object> options) {
        return Json.map(post("/v1/company", Json.body("url", url, options), true));
    }

    /**
     * What is known about a domain rather than a page: registration, DNS
     * records, and who links to it.
     *
     * @param domain the domain
     * @return {@code {domain, registration, dns, backlinks, cost}}
     */
    public Map<String, Object> domain(String domain) {
        return domain(domain, null);
    }

    /**
     * What is known about a domain. Each part is opt-out: {@code registration},
     * {@code dns} or {@code backlinks} set to {@code false} skips it.
     *
     * @param domain the domain
     * @param options body fields
     * @return {@code {domain, registration, dns, backlinks, cost}}
     */
    public Map<String, Object> domain(String domain, Map<String, Object> options) {
        return Json.map(post("/v1/domain", Json.body("domain", domain, options), true));
    }

    /**
     * A buyer's report on a domain. Hosted API only.
     *
     * @param domain the domain
     * @return the report
     */
    public Map<String, Object> domainReport(String domain) {
        return domainReport(domain, null);
    }

    /**
     * A buyer's report on a domain. Hosted API only.
     *
     * @param domain the domain
     * @param options body fields such as {@code depth}, {@code snapshots} or {@code verifyLinks}
     * @return the report
     */
    public Map<String, Object> domainReport(String domain, Map<String, Object> options) {
        return Json.map(post("/v1/domain/report", Json.body("domain", domain, options), true));
    }

    /**
     * Availability for a list of domain names. Hosted API only.
     *
     * @param domains up to 500 names
     * @return the screen
     */
    public Map<String, Object> domainScreen(List<String> domains) {
        return domainScreen(domains, null);
    }

    /**
     * Availability for a list of domain names. Hosted API only.
     *
     * @param domains up to 500 names
     * @param options body fields such as {@code dns}
     * @return the screen
     */
    public Map<String, Object> domainScreen(List<String> domains, Map<String, Object> options) {
        return Json.map(post("/v1/domain/screen", Json.body("domains", domains, options), true));
    }

    /**
     * Reads the archived snapshots a domain report left pending. Hosted API only.
     *
     * @param domain the domain
     * @return the snapshots
     */
    public Map<String, Object> domainSnapshots(String domain) {
        return domainSnapshots(domain, null);
    }

    /**
     * Reads the archived snapshots a domain report left pending. Hosted API only.
     *
     * @param domain the domain
     * @param options body fields such as {@code years} or {@code snapshots}
     * @return the snapshots
     */
    public Map<String, Object> domainSnapshots(String domain, Map<String, Object> options) {
        return Json.map(post("/v1/domain/history/snapshots", Json.body("domain", domain, options), true));
    }

    // -- monitors ------------------------------------------------------------

    /**
     * Watches pages for changes on a schedule.
     *
     * @param name a name for the monitor
     * @param urls the pages to watch
     * @return the monitor
     */
    public Map<String, Object> createMonitor(String name, List<String> urls) {
        return createMonitor(name, urls, null);
    }

    /**
     * Watches pages for changes on a schedule. Never retried on a server error,
     * since a repeat could create a duplicate monitor.
     *
     * @param name a name for the monitor
     * @param urls the pages to watch
     * @param options body fields such as {@code intervalMinutes}, {@code goal} or {@code webhook}
     * @return the monitor
     */
    public Map<String, Object> createMonitor(String name, List<String> urls, Map<String, Object> options) {
        return monitorBody(name, "urls", urls, options);
    }

    /**
     * Watches one page for changes on a schedule.
     *
     * @param name a name for the monitor
     * @param url the page to watch
     * @return the monitor
     */
    public Map<String, Object> createMonitor(String name, String url) {
        return createMonitor(name, url, null);
    }

    /**
     * Watches one page for changes on a schedule.
     *
     * @param name a name for the monitor
     * @param url the page to watch
     * @param options body fields such as {@code intervalMinutes}, {@code goal} or {@code webhook}
     * @return the monitor
     */
    public Map<String, Object> createMonitor(String name, String url, Map<String, Object> options) {
        return monitorBody(name, "url", url, options);
    }

    /**
     * Every monitor on this account.
     *
     * @return the monitors
     */
    public List<Map<String, Object>> monitors() {
        return Json.listOfMaps(Json.map(get("/v1/monitor", null)).get("monitors"));
    }

    /**
     * One monitor.
     *
     * @param id the monitor id
     * @return the monitor
     */
    public Map<String, Object> monitor(String id) {
        return Json.map(get("/v1/monitor/" + segment(id), null));
    }

    /**
     * Deletes a monitor.
     *
     * @param id the monitor id
     */
    public void deleteMonitor(String id) {
        delete("/v1/monitor/" + segment(id));
    }

    /**
     * Runs a check now. Never retried on a server error, since a repeat would
     * run (and charge for) a second check.
     *
     * @param id the monitor id
     * @return the check: {@code {counts, pages}}
     */
    public Map<String, Object> runMonitor(String id) {
        return Json.map(post("/v1/monitor/" + segment(id) + "/run", new LinkedHashMap<>(), false));
    }

    /**
     * A monitor's 20 most recent checks.
     *
     * @param id the monitor id
     * @return the checks
     */
    public List<Map<String, Object>> monitorChecks(String id) {
        return monitorChecks(id, 20);
    }

    /**
     * A monitor's recent checks.
     *
     * @param id the monitor id
     * @param limit how many
     * @return the checks
     */
    public List<Map<String, Object>> monitorChecks(String id, int limit) {
        Map<String, String> params = new LinkedHashMap<>();
        params.put("limit", String.valueOf(limit));
        return Json.listOfMaps(Json.map(get("/v1/monitor/" + segment(id) + "/checks", params)).get("checks"));
    }

    // -- plumbing ------------------------------------------------------------

    private Map<String, Object> monitorBody(String name, String key, Object urls, Map<String, Object> options) {
        Map<String, Object> body = Json.body("name", name, options);
        body.put(key, urls);
        return Json.map(post("/v1/monitor", body, false));
    }

    private CrawlPage pages(String path, String cursor, int limit) {
        Map<String, String> params = new LinkedHashMap<>();
        params.put("limit", String.valueOf(limit));
        if (cursor != null && !cursor.isEmpty()) {
            params.put("cursor", cursor);
        }
        Map<String, Object> data = Json.map(get(path, params));
        List<Document> documents = new ArrayList<>();
        for (Map<String, Object> row : Json.listOfMaps(data.get("pages"))) {
            documents.add(Document.fromMap(row));
        }
        return new CrawlPage(documents, cursorFrom(Json.string(data.get("next"))));
    }

    /** The {@code cursor} query parameter of a {@code next} link, URL-decoded; null when absent. */
    static String cursorFrom(String next) {
        if (next == null || next.isEmpty()) {
            return null;
        }
        String query;
        try {
            query = URI.create(next).getRawQuery();
        } catch (IllegalArgumentException e) {
            int at = next.indexOf('?');
            query = at < 0 ? null : next.substring(at + 1);
        }
        if (query == null) {
            return null;
        }
        for (String pair : query.split("&")) {
            int eq = pair.indexOf('=');
            String name = eq < 0 ? pair : pair.substring(0, eq);
            if ("cursor".equals(name)) {
                String value = eq < 0 ? "" : pair.substring(eq + 1);
                String decoded = URLDecoder.decode(value, StandardCharsets.UTF_8);
                return decoded.isEmpty() ? null : decoded;
            }
        }
        return null;
    }

    /**
     * The HTTP deadline for a request body: the client's own, widened when the
     * body carries a numeric engine {@code timeout} (milliseconds) to that plus
     * 10 seconds. Never narrower than the client's own.
     */
    static Duration httpTimeoutFor(Map<String, Object> body, Duration clientDefault) {
        Object engine = body == null ? null : body.get("timeout");
        if (!(engine instanceof Number)) {
            return clientDefault;
        }
        double ms = ((Number) engine).doubleValue();
        if (Double.isNaN(ms) || Double.isInfinite(ms)) {
            return clientDefault;
        }
        Duration widened = Duration.ofMillis((long) Math.ceil(ms)).plus(TIMEOUT_MARGIN);
        return widened.compareTo(clientDefault) > 0 ? widened : clientDefault;
    }

    private Object post(String path, Map<String, Object> body, boolean safeToRepeat) {
        Duration deadline = httpTimeoutFor(body, timeout);
        String json = Json.write(body);
        return send(
                path,
                () -> base(path, deadline)
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString(json, StandardCharsets.UTF_8))
                        .build(),
                safeToRepeat,
                deadline);
    }

    private Object get(String path, Map<String, String> params) {
        StringBuilder target = new StringBuilder(path);
        if (params != null && !params.isEmpty()) {
            char sep = '?';
            for (Map.Entry<String, String> param : params.entrySet()) {
                target.append(sep).append(query(param.getKey())).append('=').append(query(param.getValue()));
                sep = '&';
            }
        }
        String full = target.toString();
        return send(path, () -> base(full, timeout).GET().build(), true, timeout);
    }

    private Object delete(String path) {
        return send(path, () -> base(path, timeout).DELETE().build(), true, timeout);
    }

    private HttpRequest.Builder base(String pathAndQuery, Duration deadline) {
        return HttpRequest.newBuilder(URI.create(baseUrl + pathAndQuery))
                .timeout(deadline)
                .header("Authorization", "Bearer " + apiKey)
                .header("User-Agent", USER_AGENT)
                .header("Accept", "application/json");
    }

    /** Builds a fresh request for each attempt. */
    private interface RequestFactory {
        HttpRequest build();
    }

    private Object send(String path, RequestFactory factory, boolean safeToRepeat, Duration deadline) {
        int attempt = 0;
        while (true) {
            HttpResponse<byte[]> response;
            try {
                response = http.send(factory.build(), HttpResponse.BodyHandlers.ofByteArray());
            } catch (HttpTimeoutException e) {
                throw new SnoopScanException(
                        "TIMEOUT", "Request to " + path + " timed out after " + seconds(deadline) + "s",
                        null, 0, null, e);
            } catch (IOException e) {
                throw new SnoopScanException(
                        "NETWORK_ERROR", "Could not reach " + baseUrl + ": " + describe(e), null, 0, null, e);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new SnoopScanException(
                        "NETWORK_ERROR", "Could not reach " + baseUrl + ": interrupted", null, 0, null, e);
            }

            int status = response.statusCode();
            Duration retryAfter = retryAfter(response);
            Object payload;
            try {
                payload = Json.read(new String(response.body(), StandardCharsets.UTF_8));
            } catch (RuntimeException e) {
                payload = null;
            }
            boolean envelope = payload instanceof Map && ((Map<?, ?>) payload).containsKey("success");
            SnoopScanException error;
            if (!envelope) {
                // Something in front of the API answered: a proxy, a load
                // balancer, an error page. Report it as INTERNAL with the status.
                Map<String, Object> detail = new LinkedHashMap<>();
                detail.put("status_code", (long) status);
                error = new SnoopScanException(
                        "INTERNAL", "Non-JSON response from the API (HTTP " + status + ")",
                        detail, status, retryAfter, null);
            } else {
                Map<String, Object> map = Json.map(payload);
                if (Boolean.TRUE.equals(map.get("success"))) {
                    return map.get("data");
                }
                Map<String, Object> err = Json.map(map.get("error"));
                Object code = err.get("code");
                Object message = err.get("message");
                error = new SnoopScanException(
                        code == null ? "INTERNAL" : String.valueOf(code),
                        message == null ? "Unknown error" : String.valueOf(message),
                        Json.mapOrNull(err.get("detail")), status, retryAfter, null);
            }

            if (attempt >= maxRetries) {
                throw error;
            }
            Duration wait;
            if (status == 429) {
                // The rate limiter refused before anything ran: always safe to repeat.
                wait = retryAfter != null ? min(retryAfter, MAX_RETRY_AFTER) : backoff(attempt);
            } else if ((status == 500 || status == 502 || status == 503 || status == 504)
                    && safeToRepeat
                    && (!envelope || "INTERNAL".equals(error.getCode()))) {
                // A gateway or an unexpected server fault. BLOCKED, TARGET_ERROR
                // and the rest are the engine's answer, and repeat the same work.
                wait = backoff(attempt);
            } else {
                throw error;
            }
            sleep(wait);
            attempt++;
        }
    }

    private static Duration retryAfter(HttpResponse<?> response) {
        Optional<String> header = response.headers().firstValue("Retry-After");
        if (!header.isPresent()) {
            return null;
        }
        try {
            double value = Double.parseDouble(header.get().trim());
            if (value < 0 || Double.isNaN(value) || Double.isInfinite(value)) {
                return null;
            }
            return Duration.ofMillis((long) (value * 1000));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    static Duration backoff(int retry) {
        long ms = Math.min(BACKOFF_CAP_MS, BACKOFF_BASE_MS << Math.min(retry, 20));
        long jitter = (long) (ms * 0.25 * ThreadLocalRandom.current().nextDouble());
        return Duration.ofMillis(ms + jitter);
    }

    private static Duration min(Duration a, Duration b) {
        return a.compareTo(b) <= 0 ? a : b;
    }

    private static void sleep(Duration duration) {
        if (duration.isZero() || duration.isNegative()) {
            return;
        }
        try {
            Thread.sleep(duration.toMillis());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new SnoopScanException("NETWORK_ERROR", "Interrupted while waiting", null, 0, null, e);
        }
    }

    private static String describe(IOException e) {
        String message = e.getMessage();
        if (message == null || message.isEmpty()) {
            Throwable cause = e.getCause();
            message = cause != null && cause.getMessage() != null ? cause.getMessage() : e.getClass().getSimpleName();
        }
        return message;
    }

    /** Seconds as a plain number: {@code 120}, or {@code 0.5} for a fraction. */
    static String seconds(Duration duration) {
        long ms = duration.toMillis();
        if (ms % 1000 == 0) {
            return String.valueOf(ms / 1000);
        }
        return java.math.BigDecimal.valueOf(ms, 3).stripTrailingZeros().toPlainString();
    }

    /** Escapes an id as one path segment. */
    static String segment(String value) {
        if (value == null || value.isEmpty()) {
            throw new IllegalArgumentException("id must not be empty");
        }
        return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
    }

    private static String query(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8);
    }

    static byte[] multipart(String boundary, String field, String filename, byte[] content) {
        String safeName = filename.replace("\\", "\\\\").replace("\"", "\\\"").replace("\r", "").replace("\n", "");
        ByteArrayOutputStream out = new ByteArrayOutputStream(content.length + 256);
        String head = "--" + boundary + "\r\n"
                + "Content-Disposition: form-data; name=\"" + field + "\"; filename=\"" + safeName + "\"\r\n"
                + "Content-Type: application/octet-stream\r\n"
                + "\r\n";
        out.writeBytes(head.getBytes(StandardCharsets.UTF_8));
        out.writeBytes(content);
        out.writeBytes(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        return out.toByteArray();
    }

    private static String blankToNull(String value) {
        return value == null || value.trim().isEmpty() ? null : value.trim();
    }

    /**
     * Configures a {@link SnoopScan} client. Every setting is optional: the
     * API key and base URL fall back to {@code SNOOPSCAN_API_KEY} and
     * {@code SNOOPSCAN_BASE_URL}.
     */
    public static final class Builder {

        private String apiKey;
        private String baseUrl;
        private Duration timeout = DEFAULT_TIMEOUT;
        private int maxRetries = DEFAULT_MAX_RETRIES;
        private HttpClient httpClient;
        private Function<String, String> env = System::getenv;

        private Builder() {}

        /**
         * The API key. Wins over {@code SNOOPSCAN_API_KEY}.
         *
         * @param apiKey the key
         * @return this builder
         */
        public Builder apiKey(String apiKey) {
            this.apiKey = apiKey;
            return this;
        }

        /**
         * The API's base URL. Wins over {@code SNOOPSCAN_BASE_URL}; defaults to
         * {@value SnoopScan#DEFAULT_BASE_URL}. Trailing slashes are stripped.
         *
         * @param baseUrl the base URL, e.g. {@code http://localhost:8099} for a self-hosted engine
         * @return this builder
         */
        public Builder baseUrl(String baseUrl) {
            this.baseUrl = baseUrl;
            return this;
        }

        /**
         * The client's own HTTP deadline for each request. Default 120 seconds.
         * A request whose body carries a longer engine {@code timeout} gets a
         * deadline of that plus 10 seconds.
         *
         * @param timeout the deadline
         * @return this builder
         * @throws IllegalArgumentException when the timeout is null, zero or negative
         */
        public Builder timeout(Duration timeout) {
            if (timeout == null || timeout.isZero() || timeout.isNegative()) {
                throw new IllegalArgumentException("timeout must be positive");
            }
            this.timeout = timeout;
            return this;
        }

        /**
         * Retries after the first attempt. Default 2; 0 disables retrying.
         *
         * @param maxRetries the retry count
         * @return this builder
         * @throws IllegalArgumentException when negative
         */
        public Builder maxRetries(int maxRetries) {
            if (maxRetries < 0) {
                throw new IllegalArgumentException("maxRetries must not be negative");
            }
            this.maxRetries = maxRetries;
            return this;
        }

        /**
         * The HTTP client to send with, for a proxy, custom TLS or an executor
         * of your own. Its connect settings apply; the per-request deadline is
         * still this client's {@link #timeout(Duration)}.
         *
         * @param httpClient the client
         * @return this builder
         */
        public Builder httpClient(HttpClient httpClient) {
            this.httpClient = httpClient;
            return this;
        }

        /** Where environment variables are read from. For tests. */
        Builder env(Function<String, String> env) {
            this.env = env == null ? name -> null : env;
            return this;
        }

        /**
         * Builds the client.
         *
         * @return the client
         * @throws IllegalStateException when no API key was given and {@code SNOOPSCAN_API_KEY} is not set
         */
        public SnoopScan build() {
            return new SnoopScan(this);
        }
    }
}
