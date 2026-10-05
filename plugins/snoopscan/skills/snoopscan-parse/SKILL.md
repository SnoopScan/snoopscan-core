---
name: snoopscan-parse
description: |
  Turn a document into markdown with SnoopScan: PDF, DOCX, XLSX or HTML, from a URL or a local file. Use for "read this PDF", "what's in this spreadsheet", "convert this document".
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan parse

```bash
snoopscan parse https://example.com/report.pdf
snoopscan parse ./local-file.docx -o report.md
```

Takes a URL or a path. A PDF costs a credit per page.
