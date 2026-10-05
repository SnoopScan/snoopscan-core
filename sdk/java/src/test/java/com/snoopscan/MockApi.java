package com.snoopscan;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** A local HTTP server on 127.0.0.1 that records every request and answers from a queue. */
final class MockApi implements AutoCloseable {

    static final class Recorded {
        final String method;
        final String path;
        final String rawQuery;
        final Map<String, String> headers;
        final byte[] body;

        Recorded(String method, String path, String rawQuery, Map<String, String> headers, byte[] body) {
            this.method = method;
            this.path = path;
            this.rawQuery = rawQuery;
            this.headers = headers;
            this.body = body;
        }

        String header(String name) {
            return headers.get(name.toLowerCase());
        }

        String bodyText() {
            return new String(body, StandardCharsets.UTF_8);
        }

        Map<String, Object> json() {
            return Json.map(Json.read(bodyText()));
        }

        Map<String, String> query() {
            Map<String, String> out = new LinkedHashMap<>();
            if (rawQuery == null) {
                return out;
            }
            for (String pair : rawQuery.split("&")) {
                int eq = pair.indexOf('=');
                out.put(
                        URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8),
                        URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8));
            }
            return out;
        }
    }

    private static final class Reply {
        final int status;
        final String body;
        final Map<String, String> headers;

        Reply(int status, String body, Map<String, String> headers) {
            this.status = status;
            this.body = body;
            this.headers = headers;
        }
    }

    private final HttpServer server;
    private final Deque<Reply> replies = new ArrayDeque<>();
    private final List<Recorded> requests = Collections.synchronizedList(new ArrayList<>());

    MockApi() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/", exchange -> {
            byte[] body;
            try (InputStream in = exchange.getRequestBody()) {
                body = in.readAllBytes();
            }
            Map<String, String> headers = new LinkedHashMap<>();
            exchange.getRequestHeaders().forEach((k, v) -> headers.put(k.toLowerCase(), String.join(",", v)));
            requests.add(new Recorded(
                    exchange.getRequestMethod(),
                    exchange.getRequestURI().getRawPath(),
                    exchange.getRequestURI().getRawQuery(),
                    headers,
                    body));
            Reply reply;
            synchronized (replies) {
                reply = replies.isEmpty()
                        ? new Reply(599, "no reply queued", Collections.emptyMap())
                        : replies.size() == 1 && sticky ? replies.peekFirst() : replies.pollFirst();
            }
            byte[] out = reply.body.getBytes(StandardCharsets.UTF_8);
            reply.headers.forEach((k, v) -> exchange.getResponseHeaders().add(k, v));
            if (!reply.headers.containsKey("Content-Type")) {
                exchange.getResponseHeaders().add("Content-Type", "application/json");
            }
            exchange.sendResponseHeaders(reply.status, out.length == 0 ? -1 : out.length);
            try (OutputStream os = exchange.getResponseBody()) {
                os.write(out);
            }
        });
        server.start();
    }

    private volatile boolean sticky;

    /** The last queued reply repeats forever. */
    MockApi sticky() {
        this.sticky = true;
        return this;
    }

    String baseUrl() {
        return "http://127.0.0.1:" + server.getAddress().getPort();
    }

    MockApi reply(int status, String body) {
        return reply(status, body, Collections.emptyMap());
    }

    MockApi reply(int status, String body, Map<String, String> headers) {
        synchronized (replies) {
            replies.addLast(new Reply(status, body, headers));
        }
        return this;
    }

    MockApi ok(String dataJson) {
        return reply(200, "{\"success\":true,\"data\":" + dataJson + "}");
    }

    MockApi fail(int status, String code, String message) {
        return reply(status, "{\"success\":false,\"error\":{\"code\":\"" + code + "\",\"message\":\"" + message + "\"}}");
    }

    List<Recorded> requests() {
        return new ArrayList<>(requests);
    }

    Recorded last() {
        List<Recorded> all = requests();
        return all.get(all.size() - 1);
    }

    SnoopScan client() {
        return client(2);
    }

    SnoopScan client(int maxRetries) {
        return SnoopScan.builder()
                .apiKey("sk_test")
                .baseUrl(baseUrl() + "/")
                .maxRetries(maxRetries)
                .env(name -> null)
                .build();
    }

    @Override
    public void close() {
        server.stop(0);
    }
}
