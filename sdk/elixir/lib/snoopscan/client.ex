defmodule SnoopScan.Client do
  @moduledoc """
  Client configuration, built by `SnoopScan.new/1`. Pass it as the first
  argument to every `SnoopScan` function.

  The API key is left out of `inspect/1` output so it does not end up in logs.
  """

  @derive {Inspect, except: [:api_key]}
  @enforce_keys [:api_key, :base_url]
  defstruct api_key: nil,
            base_url: nil,
            timeout: 120_000,
            max_retries: 2,
            req_options: []

  @type t :: %__MODULE__{
          api_key: String.t(),
          base_url: String.t(),
          timeout: pos_integer(),
          max_retries: non_neg_integer(),
          req_options: keyword()
        }
end
