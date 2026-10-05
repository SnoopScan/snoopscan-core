defmodule SnoopScan.Document do
  @moduledoc """
  One scraped page: the result of `SnoopScan.scrape/3`, and each row of
  `SnoopScan.crawl_pages/3` and `SnoopScan.batch_pages/3`.

  `raw` is the payload exactly as it arrived. The typed fields are a curated
  view: anything the API adds later, and anything you want to dump verbatim,
  is still there.
  """

  alias SnoopScan.Cost

  defstruct markdown: nil,
            html: nil,
            raw_html: nil,
            links: [],
            json: nil,
            metadata: %{},
            cost: %Cost{},
            raw: %{}

  @type t :: %__MODULE__{
          markdown: String.t() | nil,
          html: String.t() | nil,
          raw_html: String.t() | nil,
          links: list(),
          json: map() | nil,
          metadata: map(),
          cost: Cost.t(),
          raw: map()
        }

  @doc "Builds a `Document` from a scrape payload or a crawl page row."
  @spec from_payload(map()) :: t()
  def from_payload(data) when is_map(data) do
    %__MODULE__{
      markdown: data["markdown"],
      html: data["html"],
      raw_html: data["rawHtml"],
      links: data["links"] || [],
      json: data["json"],
      metadata: data["metadata"] || %{},
      cost: Cost.from_payload(data["cost"]),
      raw: data
    }
  end

  @doc "The page title, from `metadata.title`."
  @spec title(t()) :: String.t() | nil
  def title(%__MODULE__{metadata: meta}), do: meta["title"]

  @doc "The page URL, from `metadata.url`."
  @spec url(t()) :: String.t() | nil
  def url(%__MODULE__{metadata: meta}), do: meta["url"]

  @doc ~s(The engine's page classification, from `metadata.pageType`; `"unknown"` when absent.)
  @spec page_type(t()) :: String.t()
  def page_type(%__MODULE__{metadata: meta}), do: meta["pageType"] || "unknown"

  @doc "Words in the extracted content; `0` when absent."
  @spec word_count(t()) :: non_neg_integer()
  def word_count(%__MODULE__{metadata: meta}) do
    case meta["wordCount"] do
      n when is_integer(n) -> n
      n when is_float(n) -> trunc(n)
      _ -> 0
    end
  end

  @doc "How sure the engine is of its extraction, 0 to 1; `0.0` when absent."
  @spec extraction_confidence(t()) :: float()
  def extraction_confidence(%__MODULE__{metadata: meta}) do
    case meta["extractionConfidence"] do
      n when is_number(n) -> n / 1
      _ -> 0.0
    end
  end

  @doc "True when the extraction confidence is below 0.5. Cross-check such a page."
  @spec suspect?(t()) :: boolean()
  def suspect?(%__MODULE__{} = doc), do: extraction_confidence(doc) < 0.5
end
