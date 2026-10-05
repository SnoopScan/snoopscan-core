defmodule SnoopScan do
  @moduledoc """
  Elixir client for SnoopScan, the web scraping API for AI agents.

      client = SnoopScan.new(api_key: System.fetch_env!("SNOOPSCAN_API_KEY"))
      {:ok, page} = SnoopScan.scrape(client, "https://example.com")
      page.markdown

  Every function takes the client first and returns `{:ok, result}` or
  `{:error, %SnoopScan.Error{}}`. Each has a bang variant (`scrape!/3`,
  `crawl!/3`, ...) that returns the result or raises the error.

  API options are passed as a keyword list or a map, with the API's own
  camelCase names: `formats: ["markdown"]`, `onlyMainContent: true`,
  `includeSubdomains: true`, or `%{"maxTier" => "browser"}`. They are merged
  into the JSON body as they are. Generic results are maps with string keys.
  """

  alias SnoopScan.{Client, CrawlJob, Document, Error, HTTP}

  @default_base_url "https://api.snoopscan.com"
  @no_key_message "No API key: pass one or set SNOOPSCAN_API_KEY. " <>
                    "Create one at https://snoopscan.com/app/keys"
  @extract_message "give either schema or template, not both and not neither: " <>
                     "a template IS a schema"

  @typedoc "API options: a keyword list (`limit: 10`) or a map with string keys."
  @type options :: keyword() | map()

  @typedoc "The result of every non-bang function."
  @type result(t) :: {:ok, t} | {:error, Error.t()}

  # -- client -----------------------------------------------------------------

  @doc """
  Builds a client.

  Options:

    * `:api_key` - defaults to the `SNOOPSCAN_API_KEY` environment variable.
      Raises `ArgumentError` when there is no key at all.
    * `:base_url` - defaults to `SNOOPSCAN_BASE_URL`, else
      `#{@default_base_url}`. A self-hosted engine is usually
      `http://localhost:8099`. Trailing slashes are stripped.
    * `:timeout` - the HTTP deadline in milliseconds (default `120_000`). A
      request body carrying a longer engine `timeout` widens it for that
      request.
    * `:max_retries` - retries after the first attempt (default `2`); `0`
      disables them.
    * `:req_options` - extra `Req` options merged into every request, for a
      custom Finch pool, proxy settings, or a test plug.
  """
  @spec new(keyword()) :: Client.t()
  def new(opts \\ []) when is_list(opts) do
    api_key = present(opts[:api_key]) || present(System.get_env("SNOOPSCAN_API_KEY"))
    api_key || raise ArgumentError, @no_key_message

    base_url =
      present(opts[:base_url]) || present(System.get_env("SNOOPSCAN_BASE_URL")) ||
        @default_base_url

    timeout = Keyword.get(opts, :timeout, 120_000)
    max_retries = Keyword.get(opts, :max_retries, 2)
    req_options = Keyword.get(opts, :req_options, [])

    unless is_integer(timeout) and timeout > 0 do
      raise ArgumentError, ":timeout must be a positive integer (milliseconds)"
    end

    unless is_integer(max_retries) and max_retries >= 0 do
      raise ArgumentError, ":max_retries must be a non-negative integer"
    end

    unless is_list(req_options) do
      raise ArgumentError, ":req_options must be a keyword list"
    end

    %Client{
      api_key: api_key,
      base_url: String.replace(base_url, ~r{/+$}, ""),
      timeout: timeout,
      max_retries: max_retries,
      req_options: req_options
    }
  end

  defp present(value) when is_binary(value) and value != "", do: value
  defp present(_), do: nil

  # -- pages ------------------------------------------------------------------

  @doc """
  Fetches and extracts one URL. `POST /v1/scrape`.

      {:ok, page} = SnoopScan.scrape(client, "https://example.com", formats: ["markdown", "html"])
  """
  @spec scrape(Client.t(), String.t(), options()) :: result(Document.t())
  def scrape(%Client{} = client, url, opts \\ []) do
    with {:ok, data} <- post(client, "/v1/scrape", Map.put(options(opts), "url", url), true) do
      {:ok, Document.from_payload(data || %{})}
    end
  end

  @doc "Starts a crawl and returns at once with the job. `POST /v1/crawl`. Never retried on a 5xx."
  @spec crawl(Client.t(), String.t(), options()) :: result(CrawlJob.t())
  def crawl(%Client{} = client, url, opts \\ []) do
    client
    |> post("/v1/crawl", Map.put(options(opts), "url", url), false)
    |> to_job()
  end

  @doc "A crawl's progress. `GET /v1/crawl/{id}`."
  @spec crawl_status(Client.t(), String.t()) :: result(CrawlJob.t())
  def crawl_status(%Client{} = client, id) do
    client |> get("/v1/crawl/" <> HTTP.segment(id)) |> to_job()
  end

  @doc """
  One page of a crawl's results, plus the cursor for the next (`nil` on the
  last page). `GET /v1/crawl/{id}/pages`.

  Results are paginated rather than inlined because a 10,000-page crawl must
  not arrive as one JSON body.

  Options: `:cursor` (default `nil`) and `:limit` (default `50`).
  """
  @spec crawl_pages(Client.t(), String.t(), keyword()) ::
          result({[Document.t()], String.t() | nil})
  def crawl_pages(%Client{} = client, id, opts \\ []) do
    pages(client, "/v1/crawl/" <> HTTP.segment(id) <> "/pages", opts)
  end

  @doc "The URLs a crawl failed on. `GET /v1/crawl/{id}/errors`."
  @spec crawl_errors(Client.t(), String.t()) :: result([map()])
  def crawl_errors(%Client{} = client, id) do
    client |> get("/v1/crawl/" <> HTTP.segment(id) <> "/errors") |> unwrap_list("errors")
  end

  @doc "Cancels a crawl. `DELETE /v1/crawl/{id}`."
  @spec cancel_crawl(Client.t(), String.t()) :: result(CrawlJob.t())
  def cancel_crawl(%Client{} = client, id) do
    client |> delete("/v1/crawl/" <> HTTP.segment(id)) |> to_job()
  end

  @doc """
  Starts a crawl, waits until it finishes, then returns every page.

  Options besides the API's own:

    * `:poll_interval` - milliseconds between status checks (default `3_000`)
    * `:max_wait` - milliseconds to wait before giving up with a `TIMEOUT`
      error (default `900_000`)

  Convenience only. For anything large, start the crawl with `crawl/3` and
  read pages with `crawl_pages/3` as they arrive, rather than holding the
  whole result in memory.
  """
  @spec crawl_and_wait(Client.t(), String.t(), options()) :: result([Document.t()])
  def crawl_and_wait(%Client{} = client, url, opts \\ []) do
    {poll_interval, api} = Map.pop(options(opts), "poll_interval", 3_000)
    {max_wait, api} = Map.pop(api, "max_wait", 900_000)
    deadline = System.monotonic_time(:millisecond) + max_wait

    with {:ok, job} <- crawl(client, url, api),
         :ok <- wait_for(client, job.id, deadline, poll_interval, max_wait) do
      collect_pages(client, job.id, nil, [])
    end
  end

  defp wait_for(client, id, deadline, poll_interval, max_wait) do
    if System.monotonic_time(:millisecond) < deadline do
      case crawl_status(client, id) do
        {:ok, %CrawlJob{finished: true}} ->
          :ok

        {:ok, _running} ->
          Process.sleep(poll_interval)
          wait_for(client, id, deadline, poll_interval, max_wait)

        {:error, _} = error ->
          error
      end
    else
      {:error,
       %Error{
         code: "TIMEOUT",
         message: "Crawl #{id} did not finish within #{HTTP.format_seconds(max_wait)}s"
       }}
    end
  end

  defp collect_pages(client, id, cursor, acc) do
    case crawl_pages(client, id, cursor: cursor) do
      {:ok, {docs, nil}} -> {:ok, Enum.concat(Enum.reverse([docs | acc]))}
      {:ok, {docs, next}} -> collect_pages(client, id, next, [docs | acc])
      {:error, _} = error -> error
    end
  end

  # -- batch ------------------------------------------------------------------

  @doc "Starts a batch scrape of a list of URLs. `POST /v1/batch/scrape`. Never retried on a 5xx."
  @spec batch_scrape(Client.t(), [String.t()], options()) :: result(CrawlJob.t())
  def batch_scrape(%Client{} = client, urls, opts \\ []) when is_list(urls) do
    client
    |> post("/v1/batch/scrape", Map.put(options(opts), "urls", urls), false)
    |> to_job()
  end

  @doc "A batch's progress. `GET /v1/batch/{id}`."
  @spec batch_status(Client.t(), String.t()) :: result(CrawlJob.t())
  def batch_status(%Client{} = client, id) do
    client |> get("/v1/batch/" <> HTTP.segment(id)) |> to_job()
  end

  @doc """
  One page of a batch's results, plus the next cursor. `GET /v1/batch/{id}/pages`.
  Options: `:cursor` and `:limit` (default `50`).
  """
  @spec batch_pages(Client.t(), String.t(), keyword()) ::
          result({[Document.t()], String.t() | nil})
  def batch_pages(%Client{} = client, id, opts \\ []) do
    pages(client, "/v1/batch/" <> HTTP.segment(id) <> "/pages", opts)
  end

  # -- discovery and search ---------------------------------------------------

  @doc """
  Discovers URLs on a site without fetching page bodies. Fast and cheap.
  `POST /v1/map`. Returns the links, each a map with `"url"`, `"title"` and
  `"source"`.
  """
  @spec map(Client.t(), String.t(), options()) :: result([map()])
  def map(%Client{} = client, url, opts \\ []) do
    client
    |> post("/v1/map", Map.put(options(opts), "url", url), true)
    |> unwrap_list("links")
  end

  @doc "Searches the web. `POST /v1/search`."
  @spec search(Client.t(), String.t(), options()) :: result(map())
  def search(%Client{} = client, query, opts \\ []) do
    post(client, "/v1/search", Map.put(options(opts), "query", query), true)
  end

  # -- extract ----------------------------------------------------------------

  @doc """
  Schema-constrained extraction. `POST /v1/extract`.

  Give exactly one of `:schema` (your own JSON schema, a map) or `:template`
  (a named template such as `"product"`; see `templates/1`). A template IS a
  schema, so both or neither returns an `INVALID_REQUEST` error before any
  request is sent. `:prompt` is optional.

      SnoopScan.extract(client, ["https://shop.example/p/1"], template: "product")

  Returns one map per URL: `"url"`, `"data"`, `"confidence"` and `"error"`.
  A row with an `"error"` means the page genuinely lacked the fields.
  """
  @spec extract(Client.t(), [String.t()], options()) :: result([map()])
  def extract(%Client{} = client, urls, opts \\ []) when is_list(urls) do
    {schema, api} = Map.pop(options(opts), "schema")
    {template, api} = Map.pop(api, "template")
    {prompt, api} = Map.pop(api, "prompt")

    if is_nil(schema) == is_nil(template) do
      {:error, Error.invalid(@extract_message)}
    else
      body =
        api
        |> Map.put("urls", urls)
        |> put_present("schema", schema)
        |> put_present("template", template)
        |> put_present("prompt", prompt)

      post(client, "/v1/extract", body, true)
    end
  end

  @doc "The named extraction templates this deployment offers, with their fields. `GET /v1/templates`."
  @spec templates(Client.t()) :: result([map()])
  def templates(%Client{} = client) do
    client |> get("/v1/templates") |> unwrap_list("templates")
  end

  # -- parse ------------------------------------------------------------------

  @doc """
  Turns a document into markdown: PDF, DOCX, HTML, TXT or Markdown.

  Takes exactly one of:

    * `url:` - a document on the web. The engine fetches it and reads PDFs,
      HTML and text, answering in the same shape as an upload. A `.docx` URL
      is refused: download it and pass `path:`.
    * `path:` - a file on disk, uploaded as it is.
    * `content:` - the document itself, as a binary. `filename:` says what
      kind it is (default `"document.txt"` for valid UTF-8 text, `"document"`
      otherwise).

  Returns a map with `"markdown"`, `"kind"`, `"metadata"` and `"cost"`.
  """
  @spec parse(Client.t(), keyword()) :: result(map())
  def parse(%Client{} = client, opts) when is_list(opts) do
    given =
      for key <- [:url, :path, :content], opts[key] not in [nil, ""], do: key

    case given do
      [:url] -> parse_url(client, opts[:url])
      [:path] -> parse_path(client, opts[:path], opts[:filename])
      [:content] -> parse_content(client, opts[:content], opts[:filename])
      _ -> {:error, Error.invalid("parse takes exactly one of url, path or content")}
    end
  end

  defp parse_url(client, url) do
    path = url |> String.split("?", parts: 2) |> hd() |> String.downcase()

    if String.ends_with?(path, ".docx") do
      {:error,
       Error.invalid(
         "A Word document is read from a file, not a URL: download it and pass a path."
       )}
    else
      body = %{"url" => url, "formats" => ["markdown"], "parsers" => ["pdf"]}

      with {:ok, data} <- post(client, "/v1/scrape", body, true) do
        data = data || %{}
        meta = data["metadata"] || %{}

        {:ok,
         %{
           "markdown" => data["markdown"] || "",
           "url" => meta["sourceURL"] || meta["url"] || url,
           "kind" => "url",
           "metadata" => meta,
           "cost" => data["cost"]
         }}
      end
    end
  end

  defp parse_path(client, path, filename) do
    case File.read(path) do
      {:ok, bytes} ->
        upload(client, bytes, filename || Path.basename(to_string(path)))

      {:error, reason} ->
        {:error, Error.invalid("Could not read #{path}: #{:file.format_error(reason)}")}
    end
  end

  defp parse_content(client, content, filename) when is_binary(content) do
    default = if String.valid?(content), do: "document.txt", else: "document"
    upload(client, content, filename || default)
  end

  defp parse_content(_client, _content, _filename) do
    {:error, Error.invalid("parse content must be a binary")}
  end

  defp upload(client, bytes, filename) do
    HTTP.request(client, :post, "/v1/parse",
      safe: true,
      multipart: [file: {bytes, filename: filename}]
    )
  end

  # -- platforms, company and domain -----------------------------------------

  @doc """
  Every product a store publishes, from its own catalog endpoint (Shopify,
  WooCommerce, Squarespace, Magento). `POST /v1/products`.
  """
  @spec products(Client.t(), String.t(), options()) :: result(map())
  def products(%Client{} = client, url, opts \\ []) do
    post(client, "/v1/products", Map.put(options(opts), "url", url), true)
  end

  @doc """
  A site's posts from its API (WordPress, Substack, Squarespace, Discourse)
  or its RSS/Atom feed. `POST /v1/posts`.
  """
  @spec posts(Client.t(), String.t(), options()) :: result(map())
  def posts(%Client{} = client, url, opts \\ []) do
    post(client, "/v1/posts", Map.put(options(opts), "url", url), true)
  end

  @doc """
  What a company's own site says about itself: firmographics plus, unless
  `contacts: false`, the emails, social links and contact form it publishes.
  `POST /v1/company`.
  """
  @spec company(Client.t(), String.t(), options()) :: result(map())
  def company(%Client{} = client, url, opts \\ []) do
    post(client, "/v1/company", Map.put(options(opts), "url", url), true)
  end

  @doc """
  What is known about a domain rather than a page: registration, DNS and
  backlinks. Each part is opt-out (`registration: false`, `dns: false`,
  `backlinks: false`). `POST /v1/domain`.
  """
  @spec domain(Client.t(), String.t(), options()) :: result(map())
  def domain(%Client{} = client, domain, opts \\ []) do
    post(client, "/v1/domain", Map.put(options(opts), "domain", domain), true)
  end

  @doc """
  A full report on a domain (`depth`, `snapshots`, `verifyLinks`).
  `POST /v1/domain/report`. Hosted API only.
  """
  @spec domain_report(Client.t(), String.t(), options()) :: result(map())
  def domain_report(%Client{} = client, domain, opts \\ []) do
    post(client, "/v1/domain/report", Map.put(options(opts), "domain", domain), true)
  end

  @doc "Screens a list of domains (`dns`). `POST /v1/domain/screen`. Hosted API only."
  @spec domain_screen(Client.t(), [String.t()], options()) :: result(map())
  def domain_screen(%Client{} = client, domains, opts \\ []) when is_list(domains) do
    post(client, "/v1/domain/screen", Map.put(options(opts), "domains", domains), true)
  end

  @doc """
  Archived snapshots of a domain (`years`, `snapshots`).
  `POST /v1/domain/history/snapshots`. Hosted API only.
  """
  @spec domain_snapshots(Client.t(), String.t(), options()) :: result(map())
  def domain_snapshots(%Client{} = client, domain, opts \\ []) do
    post(client, "/v1/domain/history/snapshots", Map.put(options(opts), "domain", domain), true)
  end

  # -- monitors ---------------------------------------------------------------

  @doc """
  Creates a monitor that watches pages for changes. `POST /v1/monitor`.
  Never retried on a 5xx.

  Pass one URL as a string (sent as `url`) or several as a list (sent as
  `urls`). Options: `intervalMinutes` (at least 5, default 60), `goal`,
  `webhook`.
  """
  @spec create_monitor(Client.t(), String.t(), String.t() | [String.t()], options()) ::
          result(map())
  def create_monitor(%Client{} = client, name, urls, opts \\ []) do
    key = if is_list(urls), do: "urls", else: "url"
    body = options(opts) |> Map.put("name", name) |> Map.put(key, urls)
    post(client, "/v1/monitor", body, false)
  end

  @doc "Every monitor on the account. `GET /v1/monitor`."
  @spec monitors(Client.t()) :: result([map()])
  def monitors(%Client{} = client) do
    client |> get("/v1/monitor") |> unwrap_list("monitors")
  end

  @doc "One monitor. `GET /v1/monitor/{id}`."
  @spec monitor(Client.t(), String.t()) :: result(map())
  def monitor(%Client{} = client, id) do
    get(client, "/v1/monitor/" <> HTTP.segment(id))
  end

  @doc "Deletes a monitor. `DELETE /v1/monitor/{id}`."
  @spec delete_monitor(Client.t(), String.t()) :: :ok | {:error, Error.t()}
  def delete_monitor(%Client{} = client, id) do
    with {:ok, _} <- delete(client, "/v1/monitor/" <> HTTP.segment(id)), do: :ok
  end

  @doc "Runs a check right now and returns it. `POST /v1/monitor/{id}/run`. Never retried on a 5xx."
  @spec run_monitor(Client.t(), String.t()) :: result(map())
  def run_monitor(%Client{} = client, id) do
    post(client, "/v1/monitor/" <> HTTP.segment(id) <> "/run", %{}, false)
  end

  @doc "A monitor's recent checks. `GET /v1/monitor/{id}/checks`. Options: `:limit` (default `20`)."
  @spec monitor_checks(Client.t(), String.t(), keyword()) :: result([map()])
  def monitor_checks(%Client{} = client, id, opts \\ []) do
    client
    |> get("/v1/monitor/" <> HTTP.segment(id) <> "/checks", limit: Keyword.get(opts, :limit, 20))
    |> unwrap_list("checks")
  end

  # -- bang variants ----------------------------------------------------------

  @doc "Like `scrape/3`, but returns the document or raises `SnoopScan.Error`."
  @spec scrape!(Client.t(), String.t(), options()) :: Document.t()
  def scrape!(client, url, opts \\ []), do: bang(scrape(client, url, opts))
  @doc "Like `crawl/3`, but raises on error."
  @spec crawl!(Client.t(), String.t(), options()) :: CrawlJob.t()
  def crawl!(client, url, opts \\ []), do: bang(crawl(client, url, opts))
  @doc "Like `crawl_status/2`, but raises on error."
  @spec crawl_status!(Client.t(), String.t()) :: CrawlJob.t()
  def crawl_status!(client, id), do: bang(crawl_status(client, id))
  @doc "Like `crawl_pages/3`, but returns `{documents, next_cursor}` or raises."
  @spec crawl_pages!(Client.t(), String.t(), keyword()) :: {[Document.t()], String.t() | nil}
  def crawl_pages!(client, id, opts \\ []), do: bang(crawl_pages(client, id, opts))
  @doc "Like `crawl_errors/2`, but raises on error."
  @spec crawl_errors!(Client.t(), String.t()) :: [map()]
  def crawl_errors!(client, id), do: bang(crawl_errors(client, id))
  @doc "Like `cancel_crawl/2`, but raises on error."
  @spec cancel_crawl!(Client.t(), String.t()) :: CrawlJob.t()
  def cancel_crawl!(client, id), do: bang(cancel_crawl(client, id))
  @doc "Like `crawl_and_wait/3`, but raises on error."
  @spec crawl_and_wait!(Client.t(), String.t(), options()) :: [Document.t()]
  def crawl_and_wait!(client, url, opts \\ []), do: bang(crawl_and_wait(client, url, opts))
  @doc "Like `batch_scrape/3`, but raises on error."
  @spec batch_scrape!(Client.t(), [String.t()], options()) :: CrawlJob.t()
  def batch_scrape!(client, urls, opts \\ []), do: bang(batch_scrape(client, urls, opts))
  @doc "Like `batch_status/2`, but raises on error."
  @spec batch_status!(Client.t(), String.t()) :: CrawlJob.t()
  def batch_status!(client, id), do: bang(batch_status(client, id))
  @doc "Like `batch_pages/3`, but raises on error."
  @spec batch_pages!(Client.t(), String.t(), keyword()) :: {[Document.t()], String.t() | nil}
  def batch_pages!(client, id, opts \\ []), do: bang(batch_pages(client, id, opts))
  @doc "Like `map/3`, but raises on error."
  @spec map!(Client.t(), String.t(), options()) :: [map()]
  def map!(client, url, opts \\ []), do: bang(map(client, url, opts))
  @doc "Like `search/3`, but raises on error."
  @spec search!(Client.t(), String.t(), options()) :: map()
  def search!(client, query, opts \\ []), do: bang(search(client, query, opts))
  @doc "Like `extract/3`, but raises on error."
  @spec extract!(Client.t(), [String.t()], options()) :: [map()]
  def extract!(client, urls, opts \\ []), do: bang(extract(client, urls, opts))
  @doc "Like `templates/1`, but raises on error."
  @spec templates!(Client.t()) :: [map()]
  def templates!(client), do: bang(templates(client))
  @doc "Like `parse/2`, but raises on error."
  @spec parse!(Client.t(), keyword()) :: map()
  def parse!(client, opts), do: bang(parse(client, opts))
  @doc "Like `products/3`, but raises on error."
  @spec products!(Client.t(), String.t(), options()) :: map()
  def products!(client, url, opts \\ []), do: bang(products(client, url, opts))
  @doc "Like `posts/3`, but raises on error."
  @spec posts!(Client.t(), String.t(), options()) :: map()
  def posts!(client, url, opts \\ []), do: bang(posts(client, url, opts))
  @doc "Like `company/3`, but raises on error."
  @spec company!(Client.t(), String.t(), options()) :: map()
  def company!(client, url, opts \\ []), do: bang(company(client, url, opts))
  @doc "Like `domain/3`, but raises on error."
  @spec domain!(Client.t(), String.t(), options()) :: map()
  def domain!(client, domain, opts \\ []), do: bang(domain(client, domain, opts))
  @doc "Like `domain_report/3`, but raises on error."
  @spec domain_report!(Client.t(), String.t(), options()) :: map()
  def domain_report!(client, domain, opts \\ []), do: bang(domain_report(client, domain, opts))
  @doc "Like `domain_screen/3`, but raises on error."
  @spec domain_screen!(Client.t(), [String.t()], options()) :: map()
  def domain_screen!(client, domains, opts \\ []), do: bang(domain_screen(client, domains, opts))

  @doc "Like `domain_snapshots/3`, but raises on error."
  @spec domain_snapshots!(Client.t(), String.t(), options()) :: map()
  def domain_snapshots!(client, domain, opts \\ []),
    do: bang(domain_snapshots(client, domain, opts))

  @doc "Like `create_monitor/4`, but raises on error."
  @spec create_monitor!(Client.t(), String.t(), String.t() | [String.t()], options()) :: map()
  def create_monitor!(client, name, urls, opts \\ []),
    do: bang(create_monitor(client, name, urls, opts))

  @doc "Like `monitors/1`, but raises on error."
  @spec monitors!(Client.t()) :: [map()]
  def monitors!(client), do: bang(monitors(client))
  @doc "Like `monitor/2`, but raises on error."
  @spec monitor!(Client.t(), String.t()) :: map()
  def monitor!(client, id), do: bang(monitor(client, id))
  @doc "Like `delete_monitor/2`, but returns `:ok` or raises."
  @spec delete_monitor!(Client.t(), String.t()) :: :ok
  def delete_monitor!(client, id), do: bang(delete_monitor(client, id))
  @doc "Like `run_monitor/2`, but raises on error."
  @spec run_monitor!(Client.t(), String.t()) :: map()
  def run_monitor!(client, id), do: bang(run_monitor(client, id))
  @doc "Like `monitor_checks/3`, but raises on error."
  @spec monitor_checks!(Client.t(), String.t(), keyword()) :: [map()]
  def monitor_checks!(client, id, opts \\ []), do: bang(monitor_checks(client, id, opts))

  defp bang({:ok, value}), do: value
  defp bang(:ok), do: :ok
  defp bang({:error, %Error{} = error}), do: raise(error)

  # -- helpers ----------------------------------------------------------------

  defp post(client, path, body, safe?) do
    HTTP.request(client, :post, path, safe: safe?, json: body)
  end

  defp get(client, path, query \\ []) do
    HTTP.request(client, :get, path, safe: true, query: query)
  end

  defp delete(client, path) do
    HTTP.request(client, :delete, path, safe: true)
  end

  defp pages(client, path, opts) do
    query =
      [limit: Keyword.get(opts, :limit, 50)] ++
        case Keyword.get(opts, :cursor) do
          cursor when cursor in [nil, ""] -> []
          cursor -> [cursor: cursor]
        end

    with {:ok, data} <- get(client, path, query) do
      data = data || %{}
      docs = Enum.map(data["pages"] || [], &Document.from_payload/1)
      {:ok, {docs, next_cursor(data["next"])}}
    end
  end

  @doc false
  # The `cursor` query parameter of the `next` link, URL-decoded.
  def next_cursor(next) when is_binary(next) and next != "" do
    case URI.parse(next).query do
      nil -> nil
      query -> query |> URI.decode_query() |> Map.get("cursor") |> present()
    end
  end

  def next_cursor(_), do: nil

  defp to_job({:ok, data}) when is_map(data), do: {:ok, CrawlJob.from_payload(data)}
  defp to_job({:ok, _}), do: {:ok, CrawlJob.from_payload(%{})}
  defp to_job({:error, _} = error), do: error

  defp unwrap_list({:ok, data}, key) when is_map(data), do: {:ok, data[key] || []}
  defp unwrap_list({:ok, _}, _key), do: {:ok, []}
  defp unwrap_list({:error, _} = error, _key), do: error

  defp put_present(map, _key, nil), do: map
  defp put_present(map, _key, ""), do: map
  defp put_present(map, key, value), do: Map.put(map, key, value)

  @doc false
  # API options as a string-keyed map. Keyword lists (also nested ones, such
  # as `scrapeOptions: [formats: ["markdown"]]`) become maps; key names are
  # kept exactly as given.
  @spec options(options() | nil) :: map()
  def options(nil), do: %{}

  def options(opts) when is_list(opts) or is_map(opts) do
    unless is_map(opts) or Keyword.keyword?(opts) do
      raise ArgumentError, "options must be a keyword list or a map, got: #{inspect(opts)}"
    end

    Map.new(opts, fn {key, value} -> {to_string(key), jsonable(value)} end)
  end

  defp jsonable([{key, _} | _] = list) when is_atom(key) do
    if Keyword.keyword?(list), do: options(list), else: list
  end

  defp jsonable(%{__struct__: _} = struct), do: struct
  defp jsonable(map) when is_map(map), do: Map.new(map, fn {k, v} -> {k, jsonable(v)} end)
  defp jsonable(list) when is_list(list), do: Enum.map(list, &jsonable/1)
  defp jsonable(value), do: value
end
