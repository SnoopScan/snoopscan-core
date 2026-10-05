package com.snoopscan;

import java.nio.charset.StandardCharsets;
import java.nio.file.Path;

/**
 * What {@link SnoopScan#parse(ParseInput)} reads: exactly one of a URL, a
 * file on disk, or a document already in memory.
 *
 * <pre>{@code
 * client.parse(ParseInput.url("https://example.com/report.pdf"));
 * client.parse(ParseInput.path(Paths.get("contract.docx")));
 * client.parse(ParseInput.content(bytes, "invoice.pdf"));
 * }</pre>
 */
public final class ParseInput {

    static final String EXACTLY_ONE = "parse takes exactly one of url, path or content";

    private final String url;
    private final Path path;
    private final byte[] content;
    private final String filename;

    private ParseInput(String url, Path path, byte[] content, String filename) {
        this.url = url;
        this.path = path;
        this.content = content;
        this.filename = filename;
    }

    /**
     * A document on the web. The engine fetches it and reads PDFs, HTML and
     * text. A Word document ({@code .docx}) must be downloaded and passed as a
     * path or content instead.
     *
     * @param url the document's URL
     * @return the input
     * @throws IllegalArgumentException when the URL is null or empty
     */
    public static ParseInput url(String url) {
        if (url == null || url.isEmpty()) {
            throw new IllegalArgumentException(EXACTLY_ONE);
        }
        return new ParseInput(url, null, null, null);
    }

    /**
     * A file on disk, uploaded as it is. The filename sent is the file's own name.
     *
     * @param path the file
     * @return the input
     * @throws IllegalArgumentException when the path is null
     */
    public static ParseInput path(Path path) {
        return path(path, null);
    }

    /**
     * A file on disk, uploaded as it is, under the given filename.
     *
     * @param path the file
     * @param filename the name to send, or {@code null} for the file's own name
     * @return the input
     * @throws IllegalArgumentException when the path is null
     */
    public static ParseInput path(Path path, String filename) {
        if (path == null) {
            throw new IllegalArgumentException(EXACTLY_ONE);
        }
        return new ParseInput(null, path, null, filename);
    }

    /**
     * A document in memory. The filename tells the engine what kind it is.
     *
     * @param content the bytes
     * @param filename the name to send, or {@code null} for {@code document}
     * @return the input
     * @throws IllegalArgumentException when the content is null
     */
    public static ParseInput content(byte[] content, String filename) {
        if (content == null) {
            throw new IllegalArgumentException(EXACTLY_ONE);
        }
        return new ParseInput(null, null, content.clone(), filename == null ? "document" : filename);
    }

    /**
     * Text in memory, sent as UTF-8. The filename tells the engine what kind it is.
     *
     * @param content the text
     * @param filename the name to send, or {@code null} for {@code document.txt}
     * @return the input
     * @throws IllegalArgumentException when the content is null or empty
     */
    public static ParseInput content(String content, String filename) {
        if (content == null || content.isEmpty()) {
            throw new IllegalArgumentException(EXACTLY_ONE);
        }
        return new ParseInput(
                null, null, content.getBytes(StandardCharsets.UTF_8), filename == null ? "document.txt" : filename);
    }

    /**
     * Bytes in memory, sent as {@code document}.
     *
     * @param content the bytes
     * @return the input
     */
    public static ParseInput content(byte[] content) {
        return content(content, null);
    }

    /**
     * Text in memory, sent as {@code document.txt}.
     *
     * @param content the text
     * @return the input
     */
    public static ParseInput content(String content) {
        return content(content, null);
    }

    String getUrl() {
        return url;
    }

    Path getPath() {
        return path;
    }

    byte[] getContent() {
        return content;
    }

    String getFilename() {
        return filename;
    }
}
