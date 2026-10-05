---
name: snoopscan-search
description: |
  Search the web with SnoopScan and get results, optionally with each page's content. Use when there is no URL yet: "find pages about", "search for", "what does the web say about". Returns titles and URLs, or full content with --scrape.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan search

```bash
snoopscan search "best web scraping api" --limit 10
snoopscan search "competitor pricing" --scrape --limit 5 --json -o results.json
```

`--scrape` fetches each result too, so do not scrape the same URLs again
afterwards. Each result page fetched is charged like a scrape.
