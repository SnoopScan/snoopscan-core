defmodule SnoopScan.ConfigTest do
  # Reads and writes environment variables, so not async.
  use ExUnit.Case, async: false

  @vars ["SNOOPSCAN_API_KEY", "SNOOPSCAN_BASE_URL"]

  setup do
    saved = Map.new(@vars, &{&1, System.get_env(&1)})
    Enum.each(@vars, &System.delete_env/1)

    on_exit(fn ->
      Enum.each(saved, fn
        {name, nil} -> System.delete_env(name)
        {name, value} -> System.put_env(name, value)
      end)
    end)
  end

  test "the API key comes from SNOOPSCAN_API_KEY when none is passed" do
    System.put_env("SNOOPSCAN_API_KEY", "sk_from_env")
    assert SnoopScan.new().api_key == "sk_from_env"
    assert SnoopScan.new(api_key: "sk_explicit").api_key == "sk_explicit"
  end

  test "no key at all raises at construction" do
    assert_raise ArgumentError,
                 "No API key: pass one or set SNOOPSCAN_API_KEY. Create one at https://snoopscan.com/app/keys",
                 fn -> SnoopScan.new() end

    assert_raise ArgumentError, fn -> SnoopScan.new(api_key: "") end
  end

  test "the base URL defaults to the hosted API" do
    client = SnoopScan.new(api_key: "k")
    assert client.base_url == "https://api.snoopscan.com"
    assert client.timeout == 120_000
    assert client.max_retries == 2
  end

  test "the base URL comes from SNOOPSCAN_BASE_URL, trailing slashes stripped" do
    System.put_env("SNOOPSCAN_BASE_URL", "http://localhost:8099/")
    assert SnoopScan.new(api_key: "k").base_url == "http://localhost:8099"
    assert SnoopScan.new(api_key: "k", base_url: "https://x.test//").base_url == "https://x.test"
  end

  test "bad settings raise" do
    assert_raise ArgumentError, fn -> SnoopScan.new(api_key: "k", timeout: 0) end
    assert_raise ArgumentError, fn -> SnoopScan.new(api_key: "k", max_retries: -1) end
  end

  test "inspect does not show the key" do
    refute inspect(SnoopScan.new(api_key: "sk_secret")) =~ "sk_secret"
  end

  test "the user agent version matches the project version" do
    assert SnoopScan.HTTP.version() == to_string(Mix.Project.config()[:version])
  end
end
