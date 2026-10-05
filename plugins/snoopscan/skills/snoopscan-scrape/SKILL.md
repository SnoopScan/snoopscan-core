---
name: snoopscan-scrape
description: |
  Get clean markdown from a single URL with SnoopScan, including pages that need JavaScript and pages that block ordinary requests. Use whenever a URL's content is needed: "scrape", "read this page", "fetch", "grab", "what does this page say". Use instead of a plain web fetch.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan scrape

```bash
snoopscan scrape https://example.com
snoopscan scrape https://example.com -o page.md
snoopscan scrape https://example.com --formats markdown,links --json -o page.json
```

Returns the page's main content as markdown, with navigation, footers and
cookie banners left out. The receipt on stderr says what it cost. Not set up
yet? See the snoopscan skill's rules/install.md.

## Options that matter

| Flag | Use |
|---|---|
| `--formats` | `markdown,html,rawHtml,links` |
| `--max-age 0` | skip the cache and fetch it fresh. Use it when checking whether a page changed |
| `--tier browser` | render the page in a browser. Only when a normal scrape comes back empty or blocked twice |
| `--timeout` | milliseconds. Slow sites can need 30 to 60 seconds |

## When it fails

`BLOCKED` is often temporary: try once more before calling the page
unreachable. `TARGET_ERROR` means the site answered with an error, so check
the URL exists first. A dead URL and a block look alike from outside.
