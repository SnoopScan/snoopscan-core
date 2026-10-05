# frozen_string_literal: true

require "json"
require "net/http"
require "securerandom"
require "uri"

require_relative "version"
require_relative "error"
require_relative "types"

module SnoopScan
  # The SnoopScan API client. Standard library only: Net::HTTP and JSON.
  #
  #   snoop = SnoopScan::Client.new(api_key: "sk_...")
  #   page = snoop.scrape("https://example.com", onlyMainContent: true)
  #
  # Options are the API's own camelCase names and go into the request body
  # as-is. Generic results are Hashes with string keys, as JSON.parse gives
  # them.
  class Client
    DEFAULT_BASE_URL = "https://api.snoopscan.com"
    DEFAULT_TIMEOUT = 120
    DEFAULT_MAX_RETRIES = 2
    USER_AGENT = "snoopscan-ruby/#{VERSION}"
    NO_KEY_MESSAGE = "No API key: pass one or set SNOOPSCAN_API_KEY. " \
                     "Create one at https://snoopscan.com/app/keys"

    # A numeric `timeout` (ms) in a request body is the engine's own budget.
    # The HTTP deadline must outlast it, or this client gives up before the
    # engine answers. The margin covers connection setup and transfer.
    TIMEOUT_MARGIN = 10

    RETRY_STATUSES = [500, 502, 503, 504].freeze
    RETRY_AFTER_CAP = 60
    BACKOFF_BASE = 0.5
    BACKOFF_CAP = 8

    NETWORK_ERRORS = [
      SocketError, SystemCallError, IOError, EOFError, Net::HTTPBadResponse,
      OpenSSL::SSL::SSLError
    ].freeze
    private_constant :NETWORK_ERRORS

    attr_reader :base_url, :timeout, :max_retries

    # The HTTP deadline for a request carrying +body+: never narrower than
    # the client's own timeout, and wide enough for the engine's `timeout`.
    def self.http_timeout_for(body, client_default)
      engine_ms = body.is_a?(Hash) ? (body["timeout"] || body[:timeout]) : nil
      return client_default unless engine_ms.is_a?(Numeric)

      [client_default, (engine_ms / 1000.0) + TIMEOUT_MARGIN].max
    end

    # api_key:: defaults to ENV["SNOOPSCAN_API_KEY"].
    # base_url:: defaults to ENV["SNOOPSCAN_BASE_URL"], else the hosted API.
    # timeout:: seconds, this client's own HTTP deadline.
    # max_retries:: retries after the first attempt; 0 disables.
    # http_options:: extra options for Net::HTTP.start (for example
    #                ca_file, verify_mode or local_host).
    def initialize(api_key: nil, base_url: nil, timeout: DEFAULT_TIMEOUT,
                   max_retries: DEFAULT_MAX_RETRIES, http_options: {})
      key = present(api_key) || present(ENV.fetch("SNOOPSCAN_API_KEY", nil))
      raise ArgumentError, NO_KEY_MESSAGE unless key

      @api_key = key
      @base_url = (present(base_url) || present(ENV.fetch("SNOOPSCAN_BASE_URL", nil)) ||
                   DEFAULT_BASE_URL).sub(%r{/+\z}, "")
      @timeout = timeout
      @max_retries = [max_retries.to_i, 0].max
      @http_options = http_options || {}
    end

    def inspect
      "#<#{self.class.name} base_url=#{@base_url.inspect}>"
    end

    # -- pages -------------------------------------------------------------

    # Fetch and extract one URL.
    def scrape(url, **options)
      Document.from_payload(post("/v1/scrape", body(options, "url" => url)))
    end

    # Start a crawl. Returns at once with a job id.
    def crawl(url, **options)
      CrawlJob.from_payload(post("/v1/crawl", body(options, "url" => url), safe: false))
    end

    def crawl_status(job_id)
      CrawlJob.from_payload(get("/v1/crawl/#{segment(job_id)}"))
    end

    # One page of results and the cursor for the next: [documents, next_cursor].
    # next_cursor is nil on the last page.
    def crawl_pages(job_id, cursor: nil, limit: 50)
      pages("/v1/crawl/#{segment(job_id)}/pages", cursor, limit)
    end

    def crawl_errors(job_id)
      data = get("/v1/crawl/#{segment(job_id)}/errors")
      (data.is_a?(Hash) && data["errors"]) || []
    end

    def cancel_crawl(job_id)
      CrawlJob.from_payload(delete("/v1/crawl/#{segment(job_id)}"))
    end

    # Start a crawl, wait until it finishes, then return every page.
    #
    # Convenience only. For anything large, start the crawl and read pages
    # as they arrive rather than holding the whole result in memory.
    def crawl_and_wait(url, poll_interval: 3, max_wait: 900, **options)
      job = crawl(url, **options)
      deadline = monotonic + max_wait
      finished = false
      while monotonic < deadline
        if crawl_status(job.id).finished?
          finished = true
          break
        end
        pause(poll_interval)
      end
      unless finished
        raise Error.new("TIMEOUT", "Crawl #{job.id} did not finish within #{seconds(max_wait)}s")
      end

      documents = []
      cursor = nil
      loop do
        page, cursor = crawl_pages(job.id, cursor: cursor)
        documents.concat(page)
        return documents unless cursor
      end
    end

    # -- batch -------------------------------------------------------------

    def batch_scrape(urls, **options)
      CrawlJob.from_payload(post("/v1/batch/scrape", body(options, "urls" => Array(urls)), safe: false))
    end

    def batch_status(job_id)
      CrawlJob.from_payload(get("/v1/batch/#{segment(job_id)}"))
    end

    def batch_pages(job_id, cursor: nil, limit: 50)
      pages("/v1/batch/#{segment(job_id)}/pages", cursor, limit)
    end

    # -- discovery ---------------------------------------------------------

    # Discover URLs without fetching page bodies. Fast and cheap.
    # Returns a list of {"url", "title", "source"} Hashes.
    def map(url, **options)
      data = post("/v1/map", body(options, "url" => url))
      (data.is_a?(Hash) && data["links"]) || []
    end

    def search(query, **options)
      post("/v1/search", body(options, "query" => query))
    end

    # -- structured --------------------------------------------------------

    # Schema-constrained extraction. Give your own +schema+ or a named
    # +template+ (see #templates), exactly one of them.
    def extract(urls, schema = nil, prompt = nil, template: nil, **options)
      if schema.nil? == template.nil?
        raise ArgumentError,
              "give either schema or template, not both and not neither: a template IS a schema"
      end

      request_body = body(options, "urls" => Array(urls))
      request_body["schema"] = schema unless schema.nil?
      request_body["template"] = template unless template.nil?
      request_body["prompt"] = prompt if prompt && !prompt.to_s.empty?
      post("/v1/extract", request_body)
    end

    # The named templates this deployment offers, with their fields.
    def templates
      data = get("/v1/templates")
      (data.is_a?(Hash) && data["templates"]) || []
    end

    # Turn a document into markdown. Exactly one of:
    # url:: a document on the web, fetched by the engine.
    # path:: a file on disk, uploaded as it is.
    # content:: a String or binary String already in memory; +filename+ says
    #           what kind it is.
    def parse(url: nil, path: nil, content: nil, filename: nil)
      given = { url: url, path: path, content: content }.reject { |_, v| v.nil? || v == "" }
      raise ArgumentError, "parse takes exactly one of url, path or content" unless given.size == 1

      return parse_url(url) if given.key?(:url)

      if given.key?(:path)
        data = File.binread(path.to_s)
        name = filename || File.basename(path.to_s)
      else
        content = content.to_s unless content.is_a?(String)
        text = content.encoding != Encoding::BINARY
        data = content.b
        name = filename || (text ? "document.txt" : "document")
      end
      upload("/v1/parse", data, name)
    end

    # -- platforms ---------------------------------------------------------

    # A store's catalog from its own platform endpoint.
    def products(url, **options)
      post("/v1/products", body(options, "url" => url))
    end

    # A site's posts from its API or its RSS/Atom feed.
    def posts(url, **options)
      post("/v1/posts", body(options, "url" => url))
    end

    # -- company and domain ------------------------------------------------

    def company(url, **options)
      post("/v1/company", body(options, "url" => url))
    end

    def domain(domain, **options)
      post("/v1/domain", body(options, "domain" => domain))
    end

    # Hosted API only.
    def domain_report(domain, **options)
      post("/v1/domain/report", body(options, "domain" => domain))
    end

    # Hosted API only.
    def domain_screen(domains, **options)
      post("/v1/domain/screen", body(options, "domains" => Array(domains)))
    end

    # Hosted API only.
    def domain_snapshots(domain, **options)
      post("/v1/domain/history/snapshots", body(options, "domain" => domain))
    end

    # -- monitors ----------------------------------------------------------

    # An Array of URLs is sent as `urls`, one String as `url`.
    # Options: intervalMinutes, goal, webhook.
    def create_monitor(name, urls, **options)
      request_body = body(options, "name" => name)
      if urls.is_a?(Array)
        request_body["urls"] = urls
      else
        request_body["url"] = urls
      end
      post("/v1/monitor", request_body, safe: false)
    end

    def monitors
      data = get("/v1/monitor")
      (data.is_a?(Hash) && data["monitors"]) || []
    end

    def monitor(monitor_id)
      get("/v1/monitor/#{segment(monitor_id)}")
    end

    def delete_monitor(monitor_id)
      delete("/v1/monitor/#{segment(monitor_id)}")
      nil
    end

    # A check right now; returns it.
    def run_monitor(monitor_id)
      post("/v1/monitor/#{segment(monitor_id)}/run", {}, safe: false)
    end

    def monitor_checks(monitor_id, limit: 20)
      data = get("/v1/monitor/#{segment(monitor_id)}/checks", "limit" => limit)
      (data.is_a?(Hash) && data["checks"]) || []
    end

    private

    # -- plumbing ----------------------------------------------------------

    def present(value)
      value.nil? || value.to_s.empty? ? nil : value.to_s
    end

    def body(options, fixed)
      fixed.merge(options.transform_keys(&:to_s))
    end

    def segment(id)
      id.to_s.b.gsub(/[^A-Za-z0-9\-._~]/n) { |c| format("%%%02X", c.ord) }
    end

    def seconds(value)
      value.is_a?(Float) && value == value.floor ? value.to_i.to_s : value.to_s
    end

    def monotonic
      Process.clock_gettime(Process::CLOCK_MONOTONIC)
    end

    def pause(duration)
      sleep(duration) if duration.positive?
    end

    def pages(path, cursor, limit)
      params = { "limit" => limit }
      params["cursor"] = cursor if cursor && !cursor.to_s.empty?
      data = get(path, params)
      data = {} unless data.is_a?(Hash)
      documents = (data["pages"] || []).map { |row| Document.from_payload(row) }
      [documents, next_cursor(data["next"])]
    end

    def next_cursor(link)
      return nil if link.nil? || link.to_s.empty?

      query = URI.parse(link.to_s).query
      return nil unless query

      pair = URI.decode_www_form(query).find { |k, _| k == "cursor" }
      pair && !pair[1].empty? ? pair[1] : nil
    rescue URI::InvalidURIError, ArgumentError
      raw = link.to_s[/[?&]cursor=([^&#]*)/, 1]
      raw && URI.decode_www_form_component(raw)
    end

    def parse_url(url)
      if url.to_s.split("?", 2).first.to_s.downcase.end_with?(".docx")
        raise ArgumentError, "A Word document is read from a file, not a URL: download it and pass a path."
      end

      data = post("/v1/scrape", { "url" => url, "formats" => ["markdown"], "parsers" => ["pdf"] })
      data = {} unless data.is_a?(Hash)
      meta = data["metadata"].is_a?(Hash) ? data["metadata"] : {}
      {
        "markdown" => data["markdown"] || "",
        "url" => meta["sourceURL"] || meta["url"] || url,
        "kind" => "url",
        "metadata" => meta,
        "cost" => data["cost"]
      }
    end

    def get(path, params = nil)
      path = "#{path}?#{URI.encode_www_form(params)}" if params && !params.empty?
      request(:get, path, safe: true)
    end

    def delete(path)
      request(:delete, path, safe: true)
    end

    def post(path, request_body, safe: true)
      request(:post, path, json: request_body, safe: safe)
    end

    def upload(path, data, filename)
      boundary = "snoopscan-#{SecureRandom.hex(16)}"
      safe_name = filename.to_s.gsub(/["\r\n]/, "_")
      payload = String.new(encoding: Encoding::BINARY)
      payload << "--#{boundary}\r\n".b
      payload << "Content-Disposition: form-data; name=\"file\"; filename=\"#{safe_name}\"\r\n".b
      payload << "Content-Type: application/octet-stream\r\n\r\n".b
      payload << data
      payload << "\r\n--#{boundary}--\r\n".b
      request(:post, path, raw_body: payload,
                           content_type: "multipart/form-data; boundary=#{boundary}", safe: true)
    end

    # One call, with the retry policy: 429 always; 500/502/503/504 only on a
    # call that is safe to repeat and only when the engine did not answer
    # (no envelope, or INTERNAL). Transport errors and timeouts never retry.
    def request(method, path, json: nil, raw_body: nil, content_type: nil, safe: true)
      deadline = json ? self.class.http_timeout_for(json, @timeout) : @timeout
      encoded = json ? JSON.generate(json) : raw_body
      type = json ? "application/json" : content_type
      attempt = 0
      loop do
        status, headers, response_body = perform(method, path, encoded, type, deadline)
        data, error, envelope = interpret(status, headers, response_body)
        return data unless error

        retry_now = attempt < @max_retries && retryable?(status, envelope, error, safe)
        raise error unless retry_now

        pause(wait_before_retry(attempt, status, error))
        attempt += 1
      end
    end

    def retryable?(status, envelope, error, safe)
      return true if status == 429
      return false unless safe && RETRY_STATUSES.include?(status)

      !envelope || error.code == "INTERNAL"
    end

    def wait_before_retry(attempt, status, error)
      return [error.retry_after, RETRY_AFTER_CAP].min if status == 429 && error.retry_after

      [BACKOFF_BASE * (2**attempt), BACKOFF_CAP].min * (1 + (rand * 0.25))
    end

    def perform(method, path, encoded, type, deadline)
      uri = URI.parse("#{@base_url}#{path}")
      request = build_request(method, uri, encoded, type)
      options = {
        use_ssl: uri.scheme == "https",
        open_timeout: deadline, read_timeout: deadline, write_timeout: deadline
      }.merge(@http_options)
      Net::HTTP.start(uri.host, uri.port, nil, nil, nil, nil, options) do |http|
        response = http.request(request)
        [response.code.to_i, response, response.body.to_s]
      end
    rescue Timeout::Error
      raise Error.new("TIMEOUT", "Request to #{path.split('?', 2).first} timed out after #{seconds(deadline)}s")
    rescue *NETWORK_ERRORS => e
      raise Error.new("NETWORK_ERROR", "Could not reach #{@base_url}: #{e.message}")
    end

    def build_request(method, uri, encoded, type)
      klass = { get: Net::HTTP::Get, post: Net::HTTP::Post, delete: Net::HTTP::Delete }.fetch(method)
      request = klass.new(uri.request_uri)
      request["Authorization"] = "Bearer #{@api_key}"
      request["User-Agent"] = USER_AGENT
      request["Accept"] = "application/json"
      if encoded
        request["Content-Type"] = type
        request.body = encoded
      end
      request
    end

    # Returns [data, error, envelope?].
    def interpret(status, headers, response_body)
      retry_after = parse_retry_after(headers["Retry-After"])
      payload = begin
        JSON.parse(response_body.dup.force_encoding(Encoding::UTF_8))
      rescue JSON::ParserError, EncodingError
        nil
      end

      unless payload.is_a?(Hash) && payload.key?("success")
        # Something in front of the API answered: a proxy, a load balancer,
        # an error page.
        error = Error.new("INTERNAL", "Non-JSON response from the API (HTTP #{status})",
                          { "status_code" => status }, status: status, retry_after: retry_after)
        return [nil, error, false]
      end

      return [payload["data"], nil, true] if payload["success"]

      info = payload["error"].is_a?(Hash) ? payload["error"] : {}
      error = Error.new(info["code"] || "INTERNAL", info["message"] || "Unknown error",
                        info["detail"], status: status, retry_after: retry_after)
      [nil, error, true]
    end

    def parse_retry_after(value)
      return nil unless value.is_a?(String) && value.strip.match?(/\A\d+(\.\d+)?\z/)

      number = Float(value.strip)
      number == number.floor ? number.to_i : number
    end
  end
end
