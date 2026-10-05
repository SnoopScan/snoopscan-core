# frozen_string_literal: true

$LOAD_PATH.unshift(File.expand_path("../lib", __dir__))
$LOAD_PATH.unshift(__dir__)

require "minitest/autorun"
require "snoopscan"
require "support/mock_server"

# Shared setup: a mock server per test and a client pointed at it, with the
# retry backoff sleep recorded instead of slept.
class SnoopScanTest < Minitest::Test
  def setup
    @server = MockServer.new
    @pauses = []
  end

  def teardown
    @server.stop
  end

  def client(**options)
    c = SnoopScan::Client.new(api_key: "sk_test", base_url: @server.url, **options)
    pauses = @pauses
    c.define_singleton_method(:pause) { |seconds| pauses << seconds }
    c
  end

  def requests
    @server.requests
  end

  def with_env(values)
    saved = values.keys.to_h { |k| [k, ENV.fetch(k, nil)] }
    values.each { |k, v| v.nil? ? ENV.delete(k) : ENV[k] = v }
    yield
  ensure
    saved.each { |k, v| v.nil? ? ENV.delete(k) : ENV[k] = v }
  end
end
