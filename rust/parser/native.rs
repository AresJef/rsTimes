//! Immediate host-region parsing adapter.
use super::{
    config::NativeView,
    fields::{ParseResult, Policy},
    zones::RegisteredZone,
};
pub(crate) use rstimes_core::parser::native::{Options, Scratch, parse};
use rstimes_core::parser::native::{Parsed, parse_inner};
use std::sync::Arc;

/// Immediate collection adapters retain their existing host region owners.
/// Detached workers continue to use parse/NativeRules, without Python owners.
pub(crate) fn parse_view<P: Policy>(
    input: &str,
    scratch: &mut Scratch,
    rules: &mut NativeView<'_>,
    options: Options,
) -> ParseResult<Parsed<P, Arc<RegisteredZone>>> {
    parse_inner::<P, _>(input, scratch, rules, options)
}
