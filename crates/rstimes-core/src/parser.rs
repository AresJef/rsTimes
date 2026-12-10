//! Shared grammar, vocabulary and native input readers.
pub mod completion;
pub mod core;
pub mod fields;
pub mod formatted;
pub mod iso_factory;
pub mod native;
pub mod numbers;
mod resolve;
pub mod rules;
mod scan;
pub mod text_utf8;
use text_utf8 as text;
