---
name: snoopscan-crawl
description: |
  Crawl a whole site or section with SnoopScan and get every page as markdown. Use for "crawl this site", "get all the docs pages", "every page under /blog". Starts a background job and reports progress.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan crawl

```bash
snoopscan crawl https://example.com --limit 50              # starts a job, prints its id
snoopscan crawl-status <job-id>                              # progress
snoopscan crawl https://example.com --limit 20 --wait -o site.jsonl   # wait for it
```

For anything large, start the job and check on it rather than waiting.

## Check for a cheaper way first

- A blog or news site? `snoopscan posts` reads its API or feed directly.
- A shop? `snoopscan products` reads the catalog.
- Only need the URLs? `snoopscan map` lists them without fetching pages.

Crawling costs a fetch per page. Ask what the site already publishes first.
