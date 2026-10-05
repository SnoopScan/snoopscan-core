//! The one error type every call returns.

use std::fmt;
use std::time::Duration;

use serde_json::{Map, Value};

/// `Result` with [`Error`] as the error type.
pub type Result<T> = std::result::Result<T, Error>;

/// An error from the API, or from the client on its way there.
///
/// Carries the API's machine-readable code so callers can branch on it:
/// `BLOCKED` and `TARGET_ERROR` mean different things and deserve different
/// handling. Client-side failures use the same type with their own codes:
/// `NETWORK_ERROR` (the API could not be reached), `TIMEOUT` (the HTTP
/// deadline passed), `INTERNAL` (something that was not the API answered)
/// and `INVALID_REQUEST` (the arguments were wrong, and nothing was sent).
///
/// Displays as `"<CODE>: <message>"`.
#[derive(Debug, Clone, PartialEq)]
#[non_exhaustive]
pub struct Error {
    code: String,
    message: String,
    detail: Map<String, Value>,
    status: Option<u16>,
    retry_after: Option<Duration>,
    // True when the body was the API's own `{"success": false, ...}`
    // envelope. The retry policy needs it: a gateway's 502 is worth
    // repeating, the engine's `BLOCKED` 502 is an answer.
    pub(crate) from_envelope: bool,
}

impl Error {
    /// A new error with a code and a message, no detail and no status.
    pub fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Error {
            code: code.into(),
            message: message.into(),
            detail: Map::new(),
            status: None,
            retry_after: None,
            from_envelope: false,
        }
    }

    pub(crate) fn invalid(message: impl Into<String>) -> Self {
        Error::new("INVALID_REQUEST", message)
    }

    pub(crate) fn with_detail(mut self, detail: Map<String, Value>) -> Self {
        self.detail = detail;
        self
    }

    pub(crate) fn with_status(mut self, status: u16) -> Self {
        self.status = Some(status);
        self
    }

    pub(crate) fn with_retry_after(mut self, retry_after: Option<Duration>) -> Self {
        self.retry_after = retry_after;
        self
    }

    /// The machine-readable code, such as `BLOCKED` or `RATE_LIMITED`.
    pub fn code(&self) -> &str {
        &self.code
    }

    /// The human-readable message.
    pub fn message(&self) -> &str {
        &self.message
    }

    /// The API's `detail` object. Empty when the response had none.
    pub fn detail(&self) -> &Map<String, Value> {
        &self.detail
    }

    /// The HTTP status, or `None` when there was no response at all.
    pub fn status(&self) -> Option<u16> {
        self.status
    }

    /// The response's `Retry-After`, when it had one in seconds.
    pub fn retry_after(&self) -> Option<Duration> {
        self.retry_after
    }

    /// `BLOCKED`: the target refused us at every tier. Retrying as-is will
    /// not help.
    pub fn is_blocked(&self) -> bool {
        self.code == "BLOCKED"
    }

    /// `TARGET_ERROR`: the site responded, but not with the page. A genuine
    /// 404 or 5xx, not us being blocked. Retrying will not help.
    pub fn is_target_error(&self) -> bool {
        self.code == "TARGET_ERROR"
    }

    /// `RATE_LIMITED`: this key sent more than its limit allows.
    pub fn is_rate_limited(&self) -> bool {
        self.code == "RATE_LIMITED"
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for Error {}
