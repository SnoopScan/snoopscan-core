# frozen_string_literal: true

module SnoopScan
  # What a request actually cost. Failed requests carry no cost.
  class Cost
    attr_reader :tier, :tiers_attempted, :proxy_used, :proxy_type, :proxy_bytes,
                :browser_ms, :extraction_path, :cached

    def self.from_payload(payload)
      c = payload.is_a?(Hash) ? payload : {}
      new(
        tier: c["tier"],
        tiers_attempted: c["tiers_attempted"] || [],
        proxy_used: c["proxy_used"] ? true : false,
        proxy_type: c["proxy_type"],
        proxy_bytes: (c["proxy_bytes"] || 0).to_i,
        browser_ms: (c["browser_ms"] || 0).to_i,
        extraction_path: c["extraction_path"],
        cached: c["cached"] ? true : false
      )
    end

    def initialize(tier: nil, tiers_attempted: [], proxy_used: false, proxy_type: nil,
                   proxy_bytes: 0, browser_ms: 0, extraction_path: nil, cached: false)
      @tier = tier
      @tiers_attempted = tiers_attempted
      @proxy_used = proxy_used
      @proxy_type = proxy_type
      @proxy_bytes = proxy_bytes
      @browser_ms = browser_ms
      @extraction_path = extraction_path
      @cached = cached
    end

    def proxy_used?
      proxy_used
    end

    def cached?
      cached
    end

    def to_h
      {
        tier: tier, tiers_attempted: tiers_attempted, proxy_used: proxy_used,
        proxy_type: proxy_type, proxy_bytes: proxy_bytes, browser_ms: browser_ms,
        extraction_path: extraction_path, cached: cached
      }
    end

    def ==(other)
      other.is_a?(Cost) && other.to_h == to_h
    end
  end

  # A fetched, extracted page: from a scrape, or one row of a crawl or batch.
  #
  # The typed readers are a curated view. +raw+ keeps the payload exactly as
  # it arrived, so anything the API adds later, or anything a caller wants to
  # dump verbatim, is never lost to parsing.
  class Document
    attr_reader :markdown, :html, :raw_html, :links, :json, :metadata, :cost, :raw

    def self.from_payload(payload)
      new(payload.is_a?(Hash) ? payload : {})
    end

    def initialize(data)
      @markdown = data["markdown"]
      @html = data["html"]
      @raw_html = data["rawHtml"]
      @links = data["links"] || []
      @json = data["json"]
      @metadata = data["metadata"].is_a?(Hash) ? data["metadata"] : {}
      @cost = Cost.from_payload(data["cost"])
      @raw = data
    end

    def title
      metadata["title"]
    end

    def url
      metadata["url"]
    end

    def page_type
      metadata["pageType"] || "unknown"
    end

    def word_count
      (metadata["wordCount"] || 0).to_i
    end

    # 0-1. Treat anything below 0.5 as suspect and cross-check it.
    def extraction_confidence
      (metadata["extractionConfidence"] || 0).to_f
    end

    def suspect?
      extraction_confidence < 0.5
    end
  end

  # A crawl or batch job. Returned when it starts, and by every status call.
  class CrawlJob
    FINISHED_STATUSES = %w[completed failed cancelled].freeze

    attr_reader :id, :status, :total, :completed, :failed, :cost, :raw

    def self.from_payload(payload)
      data = payload.is_a?(Hash) ? payload : {}
      new(
        id: data["id"],
        status: data["status"],
        total: (data["total"] || 0).to_i,
        completed: (data["completed"] || 0).to_i,
        failed: (data["failed"] || 0).to_i,
        cost: data["cost"].is_a?(Hash) ? data["cost"] : {},
        raw: data
      )
    end

    def initialize(id:, status:, total: 0, completed: 0, failed: 0, cost: {}, raw: {})
      @id = id
      @status = status
      @total = total
      @completed = completed
      @failed = failed
      @cost = cost
      @raw = raw
    end

    # True once the job has stopped: completed, failed or cancelled.
    def finished?
      FINISHED_STATUSES.include?(status)
    end
  end
end
