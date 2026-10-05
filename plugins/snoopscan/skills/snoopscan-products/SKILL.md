---
name: snoopscan-products
description: |
  Get a store's whole product catalog with SnoopScan, from the store's own platform: Shopify, WooCommerce, Squarespace, Magento. Use for "list this shop's products", "get their catalog", "what do they sell". Far cheaper and more complete than crawling.
allowed-tools:
  - Bash(snoopscan *)
  - Bash(npx -y snoopscan@0.5.2 *)
  - Bash(uvx snoopscan@0.5.2 *)
---

# snoopscan products

```bash
snoopscan products https://shop.example.com
snoopscan products https://shop.example.com --json -o catalog.json
```

Reads the platform's own catalog, so it returns complete records (name,
price, variants, stock) without opening a single product page. **Try this
before crawling a shop.** Fall back to crawling only if the platform is not
recognized.
