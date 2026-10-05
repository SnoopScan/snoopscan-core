defmodule SnoopScan.Cost do
  @moduledoc """
  What a request actually cost to produce: the tier that answered, every tier
  attempted, proxy use, browser time, and whether it came from cache.

  The API sends these keys in snake_case; missing values default to `nil`,
  `0`, `false` or `[]`. Failed requests carry no cost.
  """

  defstruct tier: nil,
            tiers_attempted: [],
            proxy_used: false,
            proxy_type: nil,
            proxy_bytes: 0,
            browser_ms: 0,
            extraction_path: nil,
            cached: false

  @type t :: %__MODULE__{
          tier: String.t() | nil,
          tiers_attempted: [String.t()],
          proxy_used: boolean(),
          proxy_type: String.t() | nil,
          proxy_bytes: non_neg_integer(),
          browser_ms: non_neg_integer(),
          extraction_path: String.t() | nil,
          cached: boolean()
        }

  @doc "Builds a `Cost` from the API's `cost` map. Anything that is not a map gives an empty cost."
  @spec from_payload(term()) :: t()
  def from_payload(data) when is_map(data) do
    %__MODULE__{
      tier: data["tier"],
      tiers_attempted: data["tiers_attempted"] || [],
      proxy_used: data["proxy_used"] || false,
      proxy_type: data["proxy_type"],
      proxy_bytes: data["proxy_bytes"] || 0,
      browser_ms: data["browser_ms"] || 0,
      extraction_path: data["extraction_path"],
      cached: data["cached"] || false
    }
  end

  def from_payload(_), do: %__MODULE__{}
end
