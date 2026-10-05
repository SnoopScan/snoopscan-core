# frozen_string_literal: true

require_relative "test_helper"

class ConfigTest < SnoopScanTest
  def test_the_api_key_comes_from_the_environment_when_none_is_passed
    with_env("SNOOPSCAN_API_KEY" => "sk_env", "SNOOPSCAN_BASE_URL" => @server.url) do
      @server.ok({ "monitors" => [] })
      SnoopScan::Client.new.monitors
    end

    assert_equal "Bearer sk_env", requests.first.header("Authorization")
  end

  def test_an_explicit_key_wins_over_the_environment
    with_env("SNOOPSCAN_API_KEY" => "sk_env") do
      @server.ok({ "monitors" => [] })
      SnoopScan::Client.new(api_key: "sk_explicit", base_url: @server.url).monitors
    end

    assert_equal "Bearer sk_explicit", requests.first.header("Authorization")
  end

  def test_a_missing_key_fails_at_construction
    with_env("SNOOPSCAN_API_KEY" => nil) do
      error = assert_raises(ArgumentError) { SnoopScan::Client.new }
      assert_equal "No API key: pass one or set SNOOPSCAN_API_KEY. " \
                   "Create one at https://snoopscan.com/app/keys", error.message
    end
  end

  def test_the_base_url_defaults_to_the_hosted_api
    with_env("SNOOPSCAN_BASE_URL" => nil) do
      assert_equal "https://api.snoopscan.com", SnoopScan::Client.new(api_key: "k").base_url
    end
  end

  def test_the_base_url_comes_from_the_environment_with_trailing_slashes_stripped
    with_env("SNOOPSCAN_BASE_URL" => "http://localhost:8099//") do
      assert_equal "http://localhost:8099", SnoopScan::Client.new(api_key: "k").base_url
    end
    assert_equal "https://x.example", SnoopScan::Client.new(api_key: "k", base_url: "https://x.example/").base_url
  end

  def test_every_request_carries_the_standard_headers
    @server.ok({ "markdown" => "" })
    client.scrape("https://example.com")
    request = requests.first

    assert_equal "Bearer sk_test", request.header("Authorization")
    assert_equal "snoopscan-ruby/#{SnoopScan::VERSION}", request.header("User-Agent")
    assert_equal "application/json", request.header("Accept")
    assert_equal "application/json", request.header("Content-Type")
  end

  def test_the_engine_timeout_widens_the_http_deadline
    assert_equal 130.0, SnoopScan::Client.http_timeout_for({ "timeout" => 120_000 }, 60)
  end

  def test_the_client_default_is_never_narrowed
    assert_equal 120, SnoopScan::Client.http_timeout_for({ "timeout" => 5_000 }, 120)
  end

  def test_no_engine_timeout_falls_back_to_the_client_default
    assert_equal 120, SnoopScan::Client.http_timeout_for({}, 120)
    assert_equal 120, SnoopScan::Client.http_timeout_for({ "query" => "widgets" }, 120)
  end

  def test_a_non_numeric_timeout_is_ignored
    assert_equal 120, SnoopScan::Client.http_timeout_for({ "timeout" => "soon" }, 120)
    assert_equal 120, SnoopScan::Client.http_timeout_for({ "timeout" => true }, 120)
  end

  def test_a_scrape_with_a_long_engine_timeout_is_not_cut_off_by_the_client_deadline
    @server.enqueue(body: { "success" => true, "data" => { "markdown" => "slow" } }, delay: 0.5)
    page = client(timeout: 0.2).scrape("https://example.com", timeout: 1_000)

    assert_equal "slow", page.markdown
  end
end
