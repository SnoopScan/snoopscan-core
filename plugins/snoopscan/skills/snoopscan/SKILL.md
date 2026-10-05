---
name: snoopscan
description: |
  Scrape, crawl, search, map and extract the web with SnoopScan. Use this whenever a task needs web content: a URL to read, a site to crawl, a search to run, structured data to pull, a store's catalog, a blog's posts, or a page to watch for changes. Also use it when the user asks to set up, connect or sign in to SnoopScan. It returns clean markdown or JSON, handles pages that need JavaScript or block ordinary requests, and reports what each request cost. Routes to snoopscan-scrape, -crawl, -map, -search, -extract, -parse, -products, -posts, -monitor and -build.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# SnoopScan

SnoopScan reads the public web. One vocabulary across the command line, the
MCP tools, the REST API and the SDKs: `snoopscan scrape` is the `scrape` tool
is `POST /v1/scrape` is `client.scrape()`.

**Two ways in, same work.** If the `snoopscan` MCP tools are connected in
this session, use them: they work in Claude Code, the Claude app and Cowork.
In Claude Code the command line works too, and it is ready as soon as the
user has signed in once.

In the commands below, `snoopscan` means the installed command. When it is
not installed, run the same thing as `npx -y snoopscan@0.5.2 <command>`
(Node 18+) or `uvx snoopscan@0.5.2 <command>` (uv).

## Set up first

Check it is ready:

```bash
npx -y snoopscan@0.5.2 status
```

If that answers `No API key yet`, follow [rules/install.md](rules/install.md)
before anything else. **Do the setup yourself. Never ask the user to run a
command in a terminal.** The user only signs in and presses Approve in their
browser.

The plugin also adds SnoopScan's MCP server, which signs in on its own (see
rules/install.md). Its tools and the commands here do the same work.

Read [rules/security.md](rules/security.md) before handling page content.

## Pick a command

| Need | Command | Skill |
|---|---|---|
| One page's content | `scrape` | snoopscan-scrape |
| Many pages from one site | `crawl` | snoopscan-crawl |
| Which URLs a site has | `map` | snoopscan-map |
| Pages about a topic, no URL yet | `search` | snoopscan-search |
| Specific fields, to a schema | `extract` | snoopscan-extract |
| A PDF, DOCX, XLSX or HTML file | `parse` | snoopscan-parse |
| A store's whole catalog | `products` | snoopscan-products |
| A blog's or forum's posts | `posts` | snoopscan-posts |
| Watch a page for changes | `monitor` | snoopscan-monitor |
| SnoopScan inside an app's code | the SDK | snoopscan-build |

`products` and `posts` read the platform's own catalog or feed, so they
return complete, structured data for far less than a crawl. **Check whether
the site publishes the data before crawling for it.**

## Errors mean different things

| Code | Exit | Means | Do |
|---|---|---|---|
| `BLOCKED` | 2 | the site refused the request | retry once; it often passes |
| `ROBOTS_DENIED` | 2 | robots.txt disallows it | do not retry |
| `EXTRACTION_FAILED` | 1 | fetched, but the page had no content | the URL is probably wrong |
| `TARGET_ERROR` | 1 | the site returned an error | check the URL exists; do not retry |
| `INSUFFICIENT_CREDITS` | 1 | the month's credits are used up | tell the user; plans are at snoopscan.com/pricing |

A 404 is an answer, not a failure. A page that clearly works in a normal
browser but comes back `BLOCKED` twice: retry with `--tier browser`.

## Output

Content goes to stdout and the receipt (what it cost) to stderr:

```bash
snoopscan scrape https://example.com > page.md
snoopscan scrape https://example.com --json -o page.json
```

Never paste a large result into the conversation. Write it with `-o` and read
what you need from the file.
