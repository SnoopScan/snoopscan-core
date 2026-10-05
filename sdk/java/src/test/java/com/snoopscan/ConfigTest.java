package com.snoopscan;

import static org.testng.Assert.assertEquals;
import static org.testng.Assert.expectThrows;

import java.time.Duration;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import org.testng.annotations.Test;

public class ConfigTest {

    @Test
    public void apiKeyAndBaseUrlComeFromTheEnvironment() throws Exception {
        try (MockApi api = new MockApi()) {
            Map<String, String> env = new HashMap<>();
            env.put("SNOOPSCAN_API_KEY", "sk_from_env");
            env.put("SNOOPSCAN_BASE_URL", api.baseUrl() + "///");
            SnoopScan client = SnoopScan.builder().env(env::get).build();
            assertEquals(client.getBaseUrl(), api.baseUrl());

            api.ok("{\"monitors\":[]}");
            client.monitors();
            assertEquals(api.last().header("Authorization"), "Bearer sk_from_env");
            assertEquals(api.last().path, "/v1/monitor");
        }
    }

    @Test
    public void anExplicitKeyAndBaseUrlWinOverTheEnvironment() {
        Map<String, String> env = new HashMap<>();
        env.put("SNOOPSCAN_API_KEY", "sk_from_env");
        env.put("SNOOPSCAN_BASE_URL", "http://env.example");
        SnoopScan client = SnoopScan.builder()
                .apiKey("sk_explicit")
                .baseUrl("http://localhost:8099/")
                .env(env::get)
                .build();
        assertEquals(client.getBaseUrl(), "http://localhost:8099");
    }

    @Test
    public void defaultsApply() {
        SnoopScan client = SnoopScan.builder().apiKey("sk").env(name -> null).build();
        assertEquals(client.getBaseUrl(), "https://api.snoopscan.com");
        assertEquals(client.getTimeout(), Duration.ofSeconds(120));
        assertEquals(client.getMaxRetries(), 2);
        assertEquals(SnoopScan.VERSION, "0.1.0");
    }

    @Test
    public void aMissingKeyFailsAtConstruction() {
        IllegalStateException e = expectThrows(IllegalStateException.class,
                () -> SnoopScan.builder().env(name -> null).build());
        assertEquals(e.getMessage(),
                "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys");
        expectThrows(IllegalStateException.class,
                () -> SnoopScan.builder().apiKey("  ").env(Collections.singletonMap("SNOOPSCAN_API_KEY", "")::get).build());
    }

    @Test
    public void badSettingsAreRefused() {
        expectThrows(IllegalArgumentException.class, () -> SnoopScan.builder().maxRetries(-1));
        expectThrows(IllegalArgumentException.class, () -> SnoopScan.builder().timeout(Duration.ZERO));
    }

    @Test
    public void aLargerEngineTimeoutWidensTheHttpDeadline() {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("timeout", 120_000L);
        assertEquals(SnoopScan.httpTimeoutFor(body, Duration.ofSeconds(60)), Duration.ofSeconds(130));
    }

    @Test
    public void theClientDefaultIsNeverNarrowed() {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("timeout", 5_000L);
        assertEquals(SnoopScan.httpTimeoutFor(body, Duration.ofSeconds(120)), Duration.ofSeconds(120));
    }

    @Test
    public void noEngineTimeoutFallsBackToTheClientDefault() {
        assertEquals(SnoopScan.httpTimeoutFor(new LinkedHashMap<>(), Duration.ofSeconds(120)), Duration.ofSeconds(120));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("query", "widgets");
        assertEquals(SnoopScan.httpTimeoutFor(body, Duration.ofSeconds(120)), Duration.ofSeconds(120));
    }

    @Test
    public void aNonNumericTimeoutIsIgnored() {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("timeout", "soon");
        assertEquals(SnoopScan.httpTimeoutFor(body, Duration.ofSeconds(120)), Duration.ofSeconds(120));
        body.put("timeout", 1.5e5);
        assertEquals(SnoopScan.httpTimeoutFor(body, Duration.ofSeconds(120)), Duration.ofSeconds(160));
    }

    @Test
    public void aSlowResponseIsTimeout() throws Exception {
        com.sun.net.httpserver.HttpServer server = com.sun.net.httpserver.HttpServer.create(
                new java.net.InetSocketAddress(java.net.InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/", exchange -> {
            try {
                Thread.sleep(3_000);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            exchange.close();
        });
        server.start();
        try {
            SnoopScan client = SnoopScan.builder()
                    .apiKey("sk")
                    .baseUrl("http://127.0.0.1:" + server.getAddress().getPort())
                    .timeout(Duration.ofMillis(300))
                    .env(name -> null)
                    .build();
            SnoopScanException e = expectThrows(SnoopScanException.class, () -> client.crawlStatus("job_1"));
            assertEquals(e.getCode(), "TIMEOUT");
            assertEquals(e.getApiMessage(), "Request to /v1/crawl/job_1 timed out after 0.3s");
        } finally {
            server.stop(0);
        }
    }

    @Test
    public void aCustomHttpClientIsUsed() throws Exception {
        try (MockApi api = new MockApi()) {
            api.ok("{\"id\":\"m1\"}");
            SnoopScan client = SnoopScan.builder()
                    .apiKey("sk")
                    .baseUrl(api.baseUrl())
                    .httpClient(java.net.http.HttpClient.newBuilder()
                            .version(java.net.http.HttpClient.Version.HTTP_1_1)
                            .build())
                    .env(name -> null)
                    .build();
            assertEquals(client.monitor("m1").get("id"), "m1");
        }
    }
}
