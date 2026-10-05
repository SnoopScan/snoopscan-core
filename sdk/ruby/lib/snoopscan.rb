# frozen_string_literal: true

# Ruby client for SnoopScan, the web scraping API for AI agents.
#
#   require "snoopscan"
#
#   snoop = SnoopScan::Client.new # reads SNOOPSCAN_API_KEY
#   page = snoop.scrape("https://example.com")
#   puts page.markdown
#
# Method and option names are the API's own names. Only the method name
# casing follows Ruby convention (crawl_status, not crawlStatus); option keys
# stay camelCase so an existing request body works unchanged.

require_relative "snoopscan/version"
require_relative "snoopscan/error"
require_relative "snoopscan/types"
require_relative "snoopscan/client"
