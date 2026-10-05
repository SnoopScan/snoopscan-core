---
name: snoopscan-monitor
description: |
  Watch pages for changes on a schedule with SnoopScan and get told what changed. Use for "track this page", "alert me when their pricing changes", "watch for new job postings", or any recurring check. Prefer this over repeated one-off scrapes.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan monitor

```bash
snoopscan monitor create --name "Competitor pricing" \
  --urls https://example.com/pricing --interval 60 \
  --goal "Alert when prices, plans or included features change"

snoopscan monitor list
snoopscan monitor run <id>          # check now
snoopscan monitor checks <id>       # what it has seen
snoopscan monitor delete <id>
```

The shortest interval is 5 minutes. Each check is charged like a scrape.

## The goal

`--goal` saves a note of what you are watching for with the monitor. Write it
as the user would say it:

> Alert when prices, plan names or included features change.

Ask the user before creating a monitor: it keeps running, and spending
credits, until it is deleted.
