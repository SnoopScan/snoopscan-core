defmodule SnoopScan.HTTP do
  @moduledoc false
  # Request plumbing: headers, the envelope, deadlines and the retry policy.
  #
  # Req's own retry is switched off and the policy lives here instead, so the
  # rules are identical to every other SnoopScan SDK.

  alias SnoopScan.{Client, Error}

  @version "0.1.0"
  @user_agent "snoopscan-elixir/#{@version}"

  # `timeout` (ms) in a request body is the ENGINE's own budget: how long it
  # may keep trying tiers server-side. The client's HTTP deadline must outlast
  # it, or the two clocks race and the caller sees a client timeout instead
  # of the engine's clean JSON answer. 10s covers connection setup and
  # transfer that sit outside the engine's own accounting.
  @timeout_margin_ms 10_000

  @retryable_statuses [500, 502, 503, 504]
  @max_retry_after_s 60
  @base_backoff_ms 500
  @max_backoff_ms 8_000

  @doc false
  def version, do: @version

  @doc false
  def user_agent, do: @user_agent

  @doc false
  # The HTTP deadline (ms) for a request body: never narrower than the
  # client's own, widened when the body asks the engine for a longer budget.
  @spec http_timeout_for(term(), pos_integer()) :: pos_integer()
  def http_timeout_for(%{"timeout" => engine_ms}, client_ms) when is_number(engine_ms) do
    max(client_ms, ceil_int(engine_ms + @timeout_margin_ms))
  end

  def http_timeout_for(_body, client_ms), do: client_ms

  @doc false
  # Options:
  #   * :safe - true when repeating the call cannot start duplicate work
  #   * :json - a map to send as the JSON body
  #   * :multipart - Req `form_multipart` fields
  #   * :query - query parameters (keyword list)
  @spec request(Client.t(), :get | :post | :delete, String.t(), keyword()) ::
          {:ok, term()} | {:error, Error.t()}
  def request(%Client{} = client, method, path, opts) do
    safe? = Keyword.fetch!(opts, :safe)
    run(client, method, path, opts, safe?, 0)
  end

  defp run(client, method, path, opts, safe?, attempt) do
    case attempt(client, method, path, opts, safe?) do
      {:ok, data} ->
        {:ok, data}

      {:error, error, retry?} ->
        if retry? and attempt < client.max_retries do
          Process.sleep(wait_ms(error, attempt))
          run(client, method, path, opts, safe?, attempt + 1)
        else
          {:error, error}
        end
    end
  end

  defp attempt(client, method, path, opts, safe?) do
    timeout =
      case Keyword.fetch(opts, :json) do
        {:ok, body} -> http_timeout_for(body, client.timeout)
        :error -> client.timeout
      end

    headers = %{
      "authorization" => "Bearer #{client.api_key}",
      "user-agent" => @user_agent,
      "accept" => "application/json"
    }

    body_opts =
      cond do
        Keyword.has_key?(opts, :json) -> [json: Keyword.fetch!(opts, :json)]
        # No content type of our own: Req writes the multipart boundary.
        Keyword.has_key?(opts, :multipart) -> [form_multipart: Keyword.fetch!(opts, :multipart)]
        true -> []
      end

    req =
      client.req_options
      |> Req.new()
      |> Req.merge(
        [
          method: method,
          url: client.base_url <> path <> query_string(opts[:query]),
          headers: headers,
          retry: false,
          decode_body: false,
          receive_timeout: timeout
        ] ++ body_opts
      )

    case Req.request(req) do
      {:ok, %Req.Response{} = response} ->
        handle_response(response, safe?)

      {:error, exception} ->
        {:error, transport_error(exception, client, path, timeout), false}
    end
  end

  defp handle_response(%Req.Response{status: status} = response, safe?) do
    retry_after = retry_after(response)

    case decode(response.body) do
      {:ok, %{"success" => true} = payload} ->
        {:ok, payload["data"]}

      {:ok, %{"success" => _} = payload} ->
        error = envelope_error(payload["error"], status, retry_after)
        # A 5xx with the engine's own verdict (BLOCKED, TARGET_ERROR, ...) is
        # an answer; repeating the work gives the same answer. Only INTERNAL
        # means something went wrong that another attempt may not hit.
        retry? =
          status == 429 or (safe? and status in @retryable_statuses and error.code == "INTERNAL")

        {:error, error, retry?}

      _ ->
        # Something in front of the API answered: a gateway, a load balancer,
        # an error page. Reported as INTERNAL with the status.
        error = %Error{
          code: "INTERNAL",
          message: "Non-JSON response from the API (HTTP #{status})",
          detail: %{"status_code" => status},
          status: status,
          retry_after: retry_after
        }

        {:error, error, status == 429 or (safe? and status in @retryable_statuses)}
    end
  end

  defp envelope_error(error, status, retry_after) do
    error = if is_map(error), do: error, else: %{}

    %Error{
      code: string_or(error["code"], "INTERNAL"),
      message: string_or(error["message"], "Unknown error"),
      detail: if(is_map(error["detail"]), do: error["detail"], else: %{}),
      status: status,
      retry_after: retry_after
    }
  end

  defp string_or(value, _default) when is_binary(value), do: value
  defp string_or(_value, default), do: default

  defp transport_error(exception, client, path, timeout) do
    if Map.get(exception, :reason) == :timeout do
      %Error{
        code: "TIMEOUT",
        message: "Request to #{path} timed out after #{format_seconds(timeout)}s"
      }
    else
      %Error{
        code: "NETWORK_ERROR",
        message: "Could not reach #{client.base_url}: #{Exception.message(exception)}"
      }
    end
  end

  defp decode(body) when is_binary(body) do
    case Jason.decode(body) do
      {:ok, payload} when is_map(payload) -> {:ok, payload}
      _ -> :error
    end
  end

  defp decode(_body), do: :error

  defp retry_after(response) do
    case Req.Response.get_header(response, "retry-after") do
      [value | _] -> parse_seconds(String.trim(value))
      [] -> nil
    end
  end

  defp parse_seconds(value) do
    case Integer.parse(value) do
      {n, ""} when n >= 0 ->
        n

      _ ->
        case Float.parse(value) do
          {n, ""} when n >= 0 -> n
          _ -> nil
        end
    end
  end

  # A 429 with a numeric Retry-After waits that long (capped); everything
  # else backs off exponentially with up to 25% jitter.
  defp wait_ms(%Error{status: 429, retry_after: seconds}, _attempt) when is_number(seconds) do
    ceil_int(min(seconds, @max_retry_after_s) * 1000)
  end

  defp wait_ms(_error, attempt) do
    base = min(@base_backoff_ms * Integer.pow(2, attempt), @max_backoff_ms)
    base + ceil_int(:rand.uniform() * base * 0.25)
  end

  defp query_string(nil), do: ""
  defp query_string([]), do: ""
  defp query_string(params), do: "?" <> URI.encode_query(params)

  defp ceil_int(n) when is_integer(n), do: n
  defp ceil_int(n) when is_float(n), do: trunc(Float.ceil(n))

  @doc false
  def format_seconds(ms) when rem(ms, 1000) == 0, do: Integer.to_string(div(ms, 1000))
  def format_seconds(ms), do: :erlang.float_to_binary(ms / 1000, [:compact, decimals: 3])

  @doc false
  # One path segment, escaped.
  def segment(id), do: URI.encode(to_string(id), &URI.char_unreserved?/1)
end
