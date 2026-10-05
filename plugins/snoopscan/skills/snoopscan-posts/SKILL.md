---
name: snoopscan-posts
description: |
  Get a site's posts with SnoopScan, from its API or feed: WordPress, Substack, Squarespace, Discourse, RSS and Atom. Use for "get their blog posts", "what have they published", "list the articles". Cheaper and more complete than crawling a blog.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan posts

```bash
snoopscan posts https://blog.example.com
snoopscan posts https://blog.example.com --json -o posts.json
```

Reads the site's own API where it has one, and its RSS or Atom feed otherwise.
Returns titles, URLs, dates, authors and bodies. **Try this before crawling a
blog.** A busy blog returns hundreds of posts, so write them to a file.
