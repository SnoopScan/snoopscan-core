defmodule SnoopScan.CrawlJob do
  @moduledoc """
  A crawl or batch job: what `SnoopScan.crawl/3`, `SnoopScan.crawl_status/2`,
  `SnoopScan.batch_scrape/3` and friends return.

  `finished` is true once the status is `completed`, `failed` or `cancelled`.
  """

  defstruct id: nil,
            status: nil,
            total: 0,
            completed: 0,
            failed: 0,
            cost: %{},
            finished: false,
            raw: %{}

  @type t :: %__MODULE__{
          id: String.t() | nil,
          status: String.t() | nil,
          total: non_neg_integer(),
          completed: non_neg_integer(),
          failed: non_neg_integer(),
          cost: map(),
          finished: boolean(),
          raw: map()
        }

  @finished_statuses ["completed", "failed", "cancelled"]

  @doc "Builds a `CrawlJob` from the API's job payload."
  @spec from_payload(map()) :: t()
  def from_payload(data) when is_map(data) do
    status = data["status"]

    %__MODULE__{
      id: data["id"],
      status: status,
      total: data["total"] || 0,
      completed: data["completed"] || 0,
      failed: data["failed"] || 0,
      cost: data["cost"] || %{},
      finished: status in @finished_statuses,
      raw: data
    }
  end
end
