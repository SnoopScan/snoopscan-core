defmodule SnoopScan.Error do
  @moduledoc """
  An error from the SnoopScan API, or from the client itself.

  Carries the API's machine-readable `code` so callers can branch on it:
  `BLOCKED` and `TARGET_ERROR` mean different things and deserve different
  handling.

    * `:code` - the machine code, for example `"BLOCKED"`, `"RATE_LIMITED"`,
      or a client-side code: `"NETWORK_ERROR"`, `"TIMEOUT"`,
      `"INVALID_REQUEST"` (bad arguments, caught before any request), or
      `"INTERNAL"` (the API answered with something that was not its JSON
      envelope).
    * `:message` - a human-readable message.
    * `:detail` - a map with more context; empty when the API sent none.
    * `:status` - the HTTP status, or `nil` when there was no response.
    * `:retry_after` - seconds from the `Retry-After` header, when present.

  `Exception.message/1` returns `"CODE: message"`.
  """

  defexception code: "INTERNAL",
               message: "Unknown error",
               detail: %{},
               status: nil,
               retry_after: nil

  @type t :: %__MODULE__{
          code: String.t(),
          message: String.t(),
          detail: map(),
          status: non_neg_integer() | nil,
          retry_after: number() | nil
        }

  @impl true
  def message(%__MODULE__{code: code, message: message}), do: "#{code}: #{message}"

  @doc "True when the target refused us at every tier (`BLOCKED`)."
  @spec blocked?(t()) :: boolean()
  def blocked?(%__MODULE__{code: code}), do: code == "BLOCKED"

  @doc """
  True for `TARGET_ERROR`: the site responded, but not with the page (a
  genuine 404 or 5xx, not us being blocked). Retrying will not help.
  """
  @spec target_error?(t()) :: boolean()
  def target_error?(%__MODULE__{code: code}), do: code == "TARGET_ERROR"

  @doc "True when the API's rate limiter refused the call (`RATE_LIMITED`)."
  @spec rate_limited?(t()) :: boolean()
  def rate_limited?(%__MODULE__{code: code}), do: code == "RATE_LIMITED"

  @doc false
  @spec invalid(String.t()) :: t()
  def invalid(message), do: %__MODULE__{code: "INVALID_REQUEST", message: message}
end
