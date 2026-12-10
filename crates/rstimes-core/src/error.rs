//! Errors crossing the host-independent algorithm boundary.
use std::borrow::Cow;
use std::fmt;

/// A native failure with a diagnostic that can cross a worker boundary.
#[derive(Debug, PartialEq, Eq)]
pub enum CoreError {
    /// The input kind is incompatible with the operation.
    Type(Cow<'static, str>),
    /// An input value is invalid.
    Value(Cow<'static, str>),
    /// Arithmetic exceeded the supported integer size.
    Overflow(Cow<'static, str>),
    /// Input could not be recognized by the date grammar.
    Parse(Cow<'static, str>),
    /// The parser or timezone configuration is invalid.
    Config(Cow<'static, str>),
    /// The requested representation cannot hold the result.
    Capacity(Cow<'static, str>),
    /// An internal invariant or native service failed.
    Runtime(Cow<'static, str>),
}

impl CoreError {
    /// Report an invalid argument value.
    pub fn value(message: impl Into<Cow<'static, str>>) -> Self {
        Self::Value(message.into())
    }

    /// Report arithmetic overflow.
    pub fn overflow(message: impl Into<Cow<'static, str>>) -> Self {
        Self::Overflow(message.into())
    }

    /// Report a native runtime failure.
    pub fn runtime(message: impl Into<Cow<'static, str>>) -> Self {
        Self::Runtime(message.into())
    }
}

impl fmt::Display for CoreError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Type(message)
            | Self::Value(message)
            | Self::Overflow(message)
            | Self::Parse(message)
            | Self::Config(message)
            | Self::Capacity(message)
            | Self::Runtime(message) => formatter.write_str(message),
        }
    }
}

impl std::error::Error for CoreError {}
