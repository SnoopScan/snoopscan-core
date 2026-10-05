package com.snoopscan;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The input to {@link SnoopScan#extract(ExtractRequest)}: the URLs, and either
 * your own JSON {@code schema} or a named {@code template}, never both.
 *
 * <pre>{@code
 * ExtractRequest request = ExtractRequest.builder()
 *     .urls("https://shop.example/product/123")
 *     .template("product")
 *     .build();
 * }</pre>
 *
 * <p>A template is a curated schema whose fields are the ones sites already
 * publish in their own markup, so they usually come back without a model
 * being called at all. {@link SnoopScan#templates()} lists them.
 */
public final class ExtractRequest {

    private final List<String> urls;
    private final Map<String, Object> schema;
    private final String template;
    private final String prompt;
    private final Map<String, Object> options;

    private ExtractRequest(Builder builder) {
        this.urls = Collections.unmodifiableList(new ArrayList<>(builder.urls));
        this.schema = builder.schema;
        this.template = builder.template;
        this.prompt = builder.prompt;
        this.options = Collections.unmodifiableMap(new LinkedHashMap<>(builder.options));
    }

    /**
     * Starts a request.
     *
     * @return a new builder
     */
    public static Builder builder() {
        return new Builder();
    }

    /**
     * The URLs to extract from.
     *
     * @return an unmodifiable list
     */
    public List<String> getUrls() {
        return urls;
    }

    /**
     * The JSON schema, when one was given.
     *
     * @return the schema, or {@code null}
     */
    public Map<String, Object> getSchema() {
        return schema;
    }

    /**
     * The template name, when one was given.
     *
     * @return the template, or {@code null}
     */
    public String getTemplate() {
        return template;
    }

    /**
     * Extra guidance for the model, when one was given.
     *
     * @return the prompt, or {@code null}
     */
    public String getPrompt() {
        return prompt;
    }

    /**
     * Other body fields, such as {@code scrapeOptions}.
     *
     * @return an unmodifiable map
     */
    public Map<String, Object> getOptions() {
        return options;
    }

    /** Builds an {@link ExtractRequest}. */
    public static final class Builder {

        private final List<String> urls = new ArrayList<>();
        private Map<String, Object> schema;
        private String template;
        private String prompt;
        private final Map<String, Object> options = new LinkedHashMap<>();

        private Builder() {}

        /**
         * Sets the URLs to extract from.
         *
         * @param urls the URLs
         * @return this builder
         */
        public Builder urls(List<String> urls) {
            this.urls.clear();
            if (urls != null) {
                this.urls.addAll(urls);
            }
            return this;
        }

        /**
         * Sets the URLs to extract from.
         *
         * @param urls the URLs
         * @return this builder
         */
        public Builder urls(String... urls) {
            return urls(urls == null ? null : Arrays.asList(urls));
        }

        /**
         * Sets your own JSON schema. Do not also set a template.
         *
         * @param schema the JSON schema
         * @return this builder
         */
        public Builder schema(Map<String, Object> schema) {
            this.schema = schema;
            return this;
        }

        /**
         * Names a template, e.g. {@code product} or {@code article}. Do not also set a schema.
         *
         * @param template the template name
         * @return this builder
         */
        public Builder template(String template) {
            this.template = template;
            return this;
        }

        /**
         * Adds guidance for the model.
         *
         * @param prompt the prompt
         * @return this builder
         */
        public Builder prompt(String prompt) {
            this.prompt = prompt;
            return this;
        }

        /**
         * Adds other body fields, merged in as given.
         *
         * @param options the fields, keyed by the API's own names
         * @return this builder
         */
        public Builder options(Map<String, Object> options) {
            if (options != null) {
                this.options.putAll(options);
            }
            return this;
        }

        /**
         * Adds one other body field.
         *
         * @param key the API's own field name
         * @param value the value
         * @return this builder
         */
        public Builder option(String key, Object value) {
            this.options.put(key, value);
            return this;
        }

        /**
         * Builds the request. The schema-or-template rule is checked by
         * {@link SnoopScan#extract(ExtractRequest)}, before anything is sent.
         *
         * @return the request
         */
        public ExtractRequest build() {
            return new ExtractRequest(this);
        }
    }
}
