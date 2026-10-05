package com.snoopscan;

import java.time.Duration;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * An error from the SnoopScan API, or from reaching it.
 *
 * <p>Carries the API's machine-readable code so callers can branch on it:
 * {@code BLOCKED} and {@code TARGET_ERROR} mean different things and deserve
 * different handling. The Python and JavaScript clients call this type
 * {@code SnoopScanError}; Java names exceptions {@code ...Exception}.
 *
 * <p>Client-side codes: {@code INTERNAL} (a non-JSON answer, meaning something
 * in front of the API replied), {@code TIMEOUT} (the HTTP deadline passed, or
 * a crawl did not finish in time) and {@code NETWORK_ERROR} (the API could not
 * be reached at all).
 */
public class SnoopScanException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    private final String code;
    private final String apiMessage;
    private final transient Map<String, Object> detail;
    private final int status;
    private final Duration retryAfter;

    /**
     * Creates an error with no HTTP response attached.
     *
     * @param code the machine-readable code, e.g. {@code BLOCKED}
     * @param message the human-readable message
     */
    public SnoopScanException(String code, String message) {
        this(code, message, null, 0, null, null);
    }

    /**
     * Creates an error.
     *
     * @param code the machine-readable code, e.g. {@code BLOCKED}
     * @param message the human-readable message
     * @param detail extra structured detail; {@code null} means none
     * @param status the HTTP status, or 0 when there was no response
     * @param retryAfter the response's {@code Retry-After}, or {@code null}
     * @param cause the underlying cause, or {@code null}
     */
    public SnoopScanException(
            String code,
            String message,
            Map<String, Object> detail,
            int status,
            Duration retryAfter,
            Throwable cause) {
        super(code + ": " + message, cause);
        this.code = code;
        this.apiMessage = message;
        this.detail = detail == null
                ? Collections.<String, Object>emptyMap()
                : Collections.unmodifiableMap(new LinkedHashMap<>(detail));
        this.status = status;
        this.retryAfter = retryAfter;
    }

    /**
     * The machine-readable code, e.g. {@code BLOCKED} or {@code RATE_LIMITED}.
     *
     * @return the code
     */
    public String getCode() {
        return code;
    }

    /**
     * The message alone, without the code prefix that {@link #getMessage()} carries.
     *
     * @return the message
     */
    public String getApiMessage() {
        return apiMessage;
    }

    /**
     * Structured detail from the error envelope. Empty when there was none.
     *
     * @return an unmodifiable map, never {@code null}
     */
    public Map<String, Object> getDetail() {
        return detail;
    }

    /**
     * The HTTP status of the response, or 0 when there was no response.
     *
     * @return the status
     */
    public int getStatus() {
        return status;
    }

    /**
     * How long the API asked the caller to wait, from {@code Retry-After}.
     *
     * @return the wait, or {@code null} when the response had no numeric header
     */
    public Duration getRetryAfter() {
        return retryAfter;
    }

    /**
     * The target refused us. Retrying the same request as-is will not help.
     *
     * @return {@code true} when the code is {@code BLOCKED}
     */
    public boolean isBlocked() {
        return "BLOCKED".equals(code);
    }

    /**
     * The site responded, but not with the page: a genuine 404 or 5xx, not us
     * being blocked. Retrying will not help.
     *
     * @return {@code true} when the code is {@code TARGET_ERROR}
     */
    public boolean isTargetError() {
        return "TARGET_ERROR".equals(code);
    }

    /**
     * The API's rate limiter refused the request.
     *
     * @return {@code true} when the code is {@code RATE_LIMITED}
     */
    public boolean isRateLimited() {
        return "RATE_LIMITED".equals(code);
    }
}
