# SnoopScan for Claude Code

Scrape, crawl, map, search and extract the web from Claude Code, as clean
markdown or JSON, including pages that need JavaScript or block ordinary
scrapers.

## Install

In Claude Code, add the marketplace and install the plugin:

```text
/plugin marketplace add SnoopScan/snoopscan-core
/plugin install snoopscan@snoopscan
```

Then ask Claude to read any page. The first time, Claude signs you in: your
browser opens, you sign in or create a free account (1,500 credits a month,
no card), and press Approve. That's it.

Not using Claude Code? Paste this into any AI agent instead:

```text
Read and follow https://snoopscan.com/agent-onboarding/SKILL.md
```

## What you get

- **Skills** that teach Claude when and how to use each SnoopScan command:
  scrape, crawl, map, search, extract, parse, products, posts, monitor, and
  building SnoopScan into your own app.
- **The SnoopScan MCP server**, which signs in with your SnoopScan account
  (OAuth, no key to copy). In the Claude app and Cowork, connect it from the
  plugin's Connectors tab. In Claude Code it is optional: the skills work on
  the command line after one browser sign-in, and `/mcp` connects the tools
  too.

## Links

- Setup for every client: https://snoopscan.com/agent-onboarding/SKILL.md
- Docs: https://snoopscan.com/docs
- Pricing: https://snoopscan.com/pricing

MIT licensed.
