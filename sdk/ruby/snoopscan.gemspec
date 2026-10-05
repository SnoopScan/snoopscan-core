# frozen_string_literal: true

require_relative "lib/snoopscan/version"

Gem::Specification.new do |spec|
  spec.name = "snoopscan"
  spec.version = SnoopScan::VERSION
  spec.authors = ["SnoopScan"]
  spec.email = ["support@snoopscan.com"]

  spec.summary = "Ruby client for SnoopScan, the web scraping API for AI agents."
  spec.description = "Scrape, crawl, map, search and extract the web with the SnoopScan API. " \
                     "Clean markdown from any page, whole-site crawls, schema-based extraction, " \
                     "store catalogs, blog posts and page monitors. Standard library only."
  spec.homepage = "https://snoopscan.com"
  spec.license = "MIT"
  spec.required_ruby_version = ">= 3.0"

  spec.metadata = {
    "homepage_uri" => "https://snoopscan.com",
    "documentation_uri" => "https://snoopscan.com/docs",
    "changelog_uri" => "https://github.com/SnoopScan/snoopscan-core/blob/main/sdk/ruby/CHANGELOG.md",
    "rubygems_mfa_required" => "true"
  }

  spec.files = Dir["lib/**/*.rb"] + %w[README.md LICENSE CHANGELOG.md]
  spec.require_paths = ["lib"]
end
