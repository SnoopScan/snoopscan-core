---
name: snoopscan-extract
description: |
  Pull specific structured fields from pages with SnoopScan, using a JSON schema. Use for "get the price and title from these pages", "extract the contact details", or any task needing the same fields across several URLs rather than prose.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan extract

```bash
snoopscan extract https://example.com/a https://example.com/b \
  --schema '{"type":"object","properties":{"title":{"type":"string"},"price":{"type":"string"}}}'

snoopscan extract https://example.com --schema schema.json --prompt "the pricing tiers"
```

Output is checked against the schema before it returns. A row carrying an
`error` means the page did not have those fields. Retrying gives the same
answer.

Keep schemas small: six fields that exist beat twenty where half are guesses.
