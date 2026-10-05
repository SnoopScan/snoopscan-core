defmodule SnoopScan.TestHelpers do
  @moduledoc false
  # Every test talks to a Req.Test plug, never the network. `respond/1`
  # answers requests in order (the last answer repeats) and records each
  # request as a message to the test process, which `requests/0` collects.

  @base_url "http://snoop.test"

  def base_url, do: @base_url

  def client(opts \\ []) do
    SnoopScan.new(
      Keyword.merge(
        [api_key: "sk_test", base_url: @base_url, req_options: [plug: {Req.Test, SnoopScan}]],
        opts
      )
    )
  end

  def ok(data), do: {200, %{"success" => true, "data" => data}}

  def fail(status, code, message, detail \\ nil) do
    error = %{"code" => code, "message" => message}
    error = if detail, do: Map.put(error, "detail", detail), else: error
    {status, %{"success" => false, "error" => error}}
  end

  def respond(responses) when is_list(responses) do
    {:ok, agent} = Agent.start_link(fn -> responses end)

    route(fn _conn ->
      Agent.get_and_update(agent, fn
        [only] -> {only, [only]}
        [next | rest] -> {next, rest}
      end)
    end)
  end

  # `fun` receives the recorded request and returns a response spec.
  def route(fun) do
    test = self()

    Req.Test.stub(SnoopScan, fn conn ->
      {:ok, body, conn} = Plug.Conn.read_body(conn)

      request = %{
        method: conn.method,
        path: conn.request_path,
        query: URI.decode_query(conn.query_string),
        raw_query: conn.query_string,
        headers: Map.new(conn.req_headers),
        body: body
      }

      send(test, {:snoopscan_request, request})
      reply(conn, fun.(request))
    end)
  end

  def requests(acc \\ []) do
    receive do
      {:snoopscan_request, request} -> requests([request | acc])
    after
      0 -> Enum.reverse(acc)
    end
  end

  def json_body(%{body: body}), do: Jason.decode!(body)

  defp reply(conn, {:transport, reason}), do: Req.Test.transport_error(conn, reason)
  defp reply(conn, {status, body}), do: reply(conn, {status, [], body})

  defp reply(conn, {status, headers, body}) do
    conn =
      Enum.reduce(headers, conn, fn {k, v}, conn -> Plug.Conn.put_resp_header(conn, k, v) end)

    if is_map(body) do
      conn
      |> Plug.Conn.put_resp_content_type("application/json")
      |> Plug.Conn.send_resp(status, Jason.encode!(body))
    else
      conn
      |> Plug.Conn.put_resp_content_type("text/html")
      |> Plug.Conn.send_resp(status, body)
    end
  end
end

ExUnit.start()
