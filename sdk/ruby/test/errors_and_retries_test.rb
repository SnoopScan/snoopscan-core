# frozen_string_literal: true

require_relative "test_helper"

class ErrorsAndRetriesTest < SnoopScanTest
  def test_an_error_envelope_raises_with_code_message_detail_and_status
    @server.fail_with(502, "BLOCKED", "The site refused every tier", { "tiers" => %w[http browser] })
    error = assert_raises(SnoopScan::Error) { client.scrape("https://example.com") }

    assert_equal "BLOCKED", error.code
    assert_equal "The site refused every tier", error.api_message
    assert_equal "BLOCKED: The site refused every tier", error.message
    assert_equal "BLOCKED: The site refused every tier", error.to_s
    assert_equal({ "tiers" => %w[http browser] }, error.detail)
    assert_equal 502, error.status
    assert_predicate error, :blocked?
    refute_predicate error, :target_error?
    refute_predicate error, :rate_limited?
  end

  def test_predicates_and_empty_detail
    target = SnoopScan::Error.new("TARGET_ERROR", "404 at the target")
    limited = SnoopScan::Error.new("RATE_LIMITED", "slow down")

    assert_predicate target, :target_error?
    assert_equal({}, target.detail)
    assert_predicate limited, :rate_limited?
    assert_kind_of StandardError, target
  end

  def test_a_non_json_502_is_internal_with_the_status_and_a_create_is_not_retried
    @server.enqueue(status: 502, body: "<html>Bad Gateway</html>", headers: { "Content-Type" => "text/html" })
    error = assert_raises(SnoopScan::Error) { client.crawl("https://example.com") }

    assert_equal "INTERNAL", error.code
    assert_equal "Non-JSON response from the API (HTTP 502)", error.api_message
    assert_equal({ "status_code" => 502 }, error.detail)
    assert_equal 502, error.status
    assert_equal 1, requests.size
  end

  def test_json_without_a_success_field_is_internal
    @server.enqueue(status: 200, body: { "hello" => "world" })
    error = assert_raises(SnoopScan::Error) { client.crawl("https://example.com") }

    assert_equal "INTERNAL", error.code
    assert_equal({ "status_code" => 200 }, error.detail)
  end

  def test_429_with_retry_after_zero_then_success
    @server.fail_with(429, "RATE_LIMITED", "slow down", headers: { "Retry-After" => "0" })
    @server.ok({ "markdown" => "# ok" })
    page = client.scrape("https://example.com")

    assert_equal "# ok", page.markdown
    assert_equal 2, requests.size
    assert_equal [0], @pauses
  end

  def test_429_is_retried_even_on_a_create
    @server.fail_with(429, "RATE_LIMITED", "slow down", headers: { "Retry-After" => "0" })
    @server.ok({ "id" => "job_1", "status" => "scraping" })

    assert_equal "job_1", client.crawl("https://example.com").id
    assert_equal 2, requests.size
  end

  def test_retry_after_is_capped_at_sixty_seconds
    @server.fail_with(429, "RATE_LIMITED", "slow down", headers: { "Retry-After" => "3600" })
    @server.ok({ "markdown" => "" })
    client.scrape("https://example.com")

    assert_equal [60], @pauses
  end

  def test_a_503_non_json_then_success_on_a_get
    @server.enqueue(status: 503, body: "upstream unavailable", headers: { "Content-Type" => "text/plain" })
    @server.ok({ "id" => "job_1", "status" => "completed", "total" => 3, "completed" => 3 })
    job = client.crawl_status("job_1")

    assert_predicate job, :finished?
    assert_equal 3, job.total
    assert_equal 2, requests.size
    assert_equal 1, @pauses.size
    assert_operator @pauses.first, :>=, 0.5
    assert_operator @pauses.first, :<=, 0.625
  end

  def test_an_internal_envelope_on_a_safe_post_is_retried
    @server.fail_with(500, "INTERNAL", "boom")
    @server.ok({ "markdown" => "fine" })

    assert_equal "fine", client.scrape("https://example.com").markdown
    assert_equal 2, requests.size
  end

  def test_a_blocked_envelope_on_scrape_is_the_engines_answer_and_not_retried
    @server.fail_with(502, "BLOCKED", "blocked")
    assert_raises(SnoopScan::Error) { client.scrape("https://example.com") }

    assert_equal 1, requests.size
  end

  def test_a_503_on_crawl_is_not_retried
    @server.enqueue(status: 503, body: "unavailable")
    error = assert_raises(SnoopScan::Error) { client.crawl("https://example.com") }

    assert_equal 503, error.status
    assert_equal 1, requests.size
  end

  def test_a_4xx_other_than_429_is_not_retried
    @server.fail_with(400, "INVALID_REQUEST", "bad url")
    error = assert_raises(SnoopScan::Error) { client.scrape("nope") }

    assert_equal "INVALID_REQUEST", error.code
    assert_equal 1, requests.size
  end

  def test_429_every_time_gives_rate_limited_after_three_requests
    3.times { @server.fail_with(429, "RATE_LIMITED", "slow down", headers: { "Retry-After" => "0" }) }
    error = assert_raises(SnoopScan::Error) { client(max_retries: 2).scrape("https://example.com") }

    assert_predicate error, :rate_limited?
    assert_equal 0, error.retry_after
    assert_equal 3, requests.size
  end

  def test_max_retries_zero_disables_retries
    @server.fail_with(429, "RATE_LIMITED", "slow down", headers: { "Retry-After" => "0" })
    assert_raises(SnoopScan::Error) { client(max_retries: 0).scrape("https://example.com") }

    assert_equal 1, requests.size
  end

  def test_a_client_timeout_is_timeout_and_not_retried
    @server.enqueue(status: 200, body: { "success" => true, "data" => {} }, delay: 1)
    error = assert_raises(SnoopScan::Error) { client(timeout: 0.2).scrape("https://example.com") }

    assert_equal "TIMEOUT", error.code
    assert_equal "Request to /v1/scrape timed out after 0.2s", error.api_message
    assert_nil error.status
    assert_equal 1, requests.size
  end

  def test_a_connection_failure_is_network_error
    port = @server.port
    @server.stop
    snoop = SnoopScan::Client.new(api_key: "sk_test", base_url: "http://127.0.0.1:#{port}")
    error = assert_raises(SnoopScan::Error) { snoop.monitors }

    assert_equal "NETWORK_ERROR", error.code
    assert error.api_message.start_with?("Could not reach http://127.0.0.1:#{port}: ")
  end
end
