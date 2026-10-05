---
name: snoopscan-map
description: |
  List the URLs on a site with SnoopScan without fetching the pages. Fast and cheap. Use for "what pages does this site have", "find the pricing page", "list the docs URLs", or to pick targets before scraping.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan map

```bash
snoopscan map https://example.com
snoopscan map https://example.com --json -o urls.json
```

Returns URLs only, for one flat charge however many come back. Use it to find
the right page before scraping, rather than crawling a site to find one URL.
