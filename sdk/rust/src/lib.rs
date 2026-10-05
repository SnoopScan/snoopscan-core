//! Rust client for [SnoopScan](https://snoopscan.com), the web scraping API
//! for AI agents.
//!
//! Every method is async and returns [`Result`]. Options are `None` or a
//! JSON object whose keys are the API's own names (`formats`,
//! `onlyMainContent`, `limit`, `includeSubdomains` and so on), merged into
//! the request body as they are.
//!
//! ```no_run
//! use snoopscan::{json, Client, WaitOptions};
//!
//! #[tokio::main]
//! async fn main() -> snoopscan::Result<()> {
//!     // Reads SNOOPSCAN_API_KEY, and SNOOPSCAN_BASE_URL when set.
//!     let snoop = Client::new()?;
//!
//!     let page = snoop.scrape("https://example.com/", None).await?;
//!     println!("{}", page.markdown.as_deref().unwrap_or(""));
//!
//!     for link in snoop.map("https://example.com/", json!({"limit": 100})).await? {
//!         println!("{}", link.url);
//!     }
//!
//!     let pages = snoop
//!         .crawl_and_wait("https://example.com/", json!({"limit": 50}), WaitOptions::default())
//!         .await?;
//!     println!("{} pages", pages.len());
//!     Ok(())
//! }
//! ```
//!
//! Every failure is an [`Error`] carrying the API's machine-readable code,
//! such as `BLOCKED` or `RATE_LIMITED`, so callers can branch on what
//! happened.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

mod client;
mod error;
mod types;

#[doc(hidden)]
pub use client::http_timeout_for;
pub use client::{Client, ClientBuilder, DEFAULT_BASE_URL, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT};
pub use error::{Error, Result};
pub use types::{
    Cost, CrawlJob, CrawlPage, Document, ExtractRequest, MapLink, MonitorUrls, ParseInput,
    WaitOptions,
};

/// The `reqwest` this crate uses, for [`ClientBuilder::http_client`].
pub use reqwest;
/// The `serde_json` this crate uses, so option values always match.
pub use serde_json;
/// Builds an options object: `json!({"formats": ["markdown"]})`.
pub use serde_json::json;
/// A JSON value: every generic result, and every options object.
pub use serde_json::Value;

/// This crate's version.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
