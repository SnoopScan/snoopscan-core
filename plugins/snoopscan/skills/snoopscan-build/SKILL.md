---
name: snoopscan-build
description: |
  Build SnoopScan into an application with the Python or JavaScript SDK or the REST API: client setup, the API key, error handling and cost control. Use when writing code that scrapes, adding SNOOPSCAN_API_KEY to a project, or choosing which endpoint a feature should call. For reading pages in this chat, use the other snoopscan skills.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# Building on SnoopScan

## The key

Put it in the project's environment as `SNOOPSCAN_API_KEY`, in a git-ignored
`.env`. If the user has signed in (see the snoopscan skill's rules/install.md),
write it there yourself without printing it:

```bash
printf 'SNOOPSCAN_API_KEY=%s\n' "$(npx -y snoopscan@0.5.2 config get api_key)" >> .env
```

## Python

```python
import os
from snoopscan import SnoopScan, SnoopScanError

snoop = SnoopScan(api_key=os.environ["SNOOPSCAN_API_KEY"])
page = snoop.scrape("https://example.com")
print(page.markdown)
```

## JavaScript or TypeScript

```ts
import { SnoopScan } from 'snoopscan';

const snoop = new SnoopScan({ apiKey: process.env.SNOOPSCAN_API_KEY! });
console.log((await snoop.scrape('https://example.com')).markdown);
```

REST: `POST https://api.snoopscan.com/v1/scrape` with
`Authorization: Bearer <key>`. Every endpoint: https://snoopscan.com/docs

## Handle the failure kinds separately

```python
try:
    page = snoop.scrape(url)
except SnoopScanError as exc:
    if exc.code == "BLOCKED":
        ...     # often temporary: one retry may pass
    elif exc.code in {"TARGET_ERROR", "ROBOTS_DENIED"}:
        ...     # an answer, not a failure: do not retry
    else:
        raise
```

Retrying every failure the same way is the most common and most expensive
mistake.

## Cost

- `maxAge` serves a page you already fetched from cache, free. Set it as high
  as the feature allows.
- Every response carries a `cost` object saying what the call was charged.
- Failed requests are never charged.
- Before writing a crawler, check whether `products` or `posts` covers it.
