//! C ABI adapters for the official Polars expression plugin SDK.
use ::pyo3_polars::derive::polars_expr;
use kernels::arithmetic::output_field as arithmetic_field;
use kernels::calendar::output_field as calendar_field;
use kernels::combine::output_field as combine_field;
use kernels::dates::output_field as dates_field;
use kernels::difference::output_field as difference_field;
use kernels::factory::output_field as factory_field;
use kernels::format::output_field as format_field;
use kernels::input::output_field as input_field;
use kernels::iso::output_field as iso_field;
use kernels::operations::output_field as operations_field;
use kernels::output::output_field;
use kernels::periods::output_field as periods_field;
use kernels::queries::output_field as queries_field;
use kernels::timezone::output_field as timezone_field;
use polars::prelude::*;
use rstimes_polars as kernels;
use sdk as pyo3_polars;

// The locked SDK macro uses the local path for publishing errors, including
// failed kwargs decoding. Its ABI exports and panic handler still use the SDK.
mod sdk {
    pub(super) mod derive {
        pub(in crate::pldt::plugins) use ::pyo3_polars::derive::_set_panic;
        use polars::prelude::PolarsResult;
        use rstimes_polars as kernels;

        // Even a completely undecodable payload has a known SDK function.
        pub(in crate::pldt::plugins) trait Plugin {
            const METHOD: &'static str;
        }
        macro_rules! plugins {
            ($($options:ty => $method:literal),+ $(,)?) => {$(
                impl Plugin for $options {
                    const METHOD: &'static str = $method;
                }
            )+};
        }
        plugins! {
            kernels::arithmetic::Options => "delta",
            kernels::calendar::Options => "calendar",
            kernels::combine::Options => "combine",
            kernels::dates::Options => "dates",
            kernels::difference::Options => "diff",
            kernels::factory::Options => "numbers",
            kernels::format::Kwargs => "strftime",
            kernels::input::ConvertOptions => "as_unit",
            kernels::iso::Options => "fromisoformat",
            kernels::operations::Options => "transform",
            kernels::output::Kwargs => "output",
            kernels::periods::Options => "period",
            kernels::queries::Options => "query",
            kernels::text::Options => "parse",
            kernels::timezone::Options => "timezone",
        }

        pub(in crate::pldt::plugins) fn _parse_kwargs<'a, T: Plugin + serde::Deserialize<'a>>(
            bytes: &'a [u8],
        ) -> PolarsResult<T> {
            ::pyo3_polars::derive::_parse_kwargs(bytes).map_err(|error| {
                kernels::wire::plan_error(
                    T::METHOD,
                    format_args!("invalid plugin arguments: {error}"),
                )
            })
        }

        pub(in crate::pldt::plugins) fn _update_last_error(error: polars::prelude::PolarsError) {
            ::pyo3_polars::derive::_update_last_error(rstimes_polars::wire::sdk_error(error));
        }
    }
}

#[polars_expr(output_type_func_with_kwargs=arithmetic_field)]
fn pldt_delta(inputs: &[Series], kwargs: kernels::arithmetic::Options) -> PolarsResult<Series> {
    kernels::arithmetic::pldt_delta(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=calendar_field)]
fn pldt_calendar(inputs: &[Series], kwargs: kernels::calendar::Options) -> PolarsResult<Series> {
    kernels::calendar::pldt_calendar(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=combine_field)]
fn pldt_combine(inputs: &[Series], kwargs: kernels::combine::Options) -> PolarsResult<Series> {
    kernels::combine::pldt_combine(inputs, kwargs, crate::parser::text::UNICODE)
}

#[polars_expr(output_type_func_with_kwargs=dates_field)]
fn pldt_dates(inputs: &[Series], kwargs: kernels::dates::Options) -> PolarsResult<Series> {
    kernels::dates::pldt_dates(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=difference_field)]
fn pldt_diff(inputs: &[Series], kwargs: kernels::difference::Options) -> PolarsResult<Series> {
    kernels::difference::pldt_diff(inputs, kwargs, crate::parser::text::UNICODE)
}

#[polars_expr(output_type_func_with_kwargs=factory_field)]
fn pldt_numbers(inputs: &[Series], kwargs: kernels::factory::Options) -> PolarsResult<Series> {
    kernels::factory::pldt_numbers(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=format_field)]
fn pldt_strftime(inputs: &[Series], kwargs: kernels::format::Kwargs) -> PolarsResult<Series> {
    kernels::format::pldt_strftime(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=input_field)]
fn pldt_as_unit(inputs: &[Series], kwargs: kernels::input::ConvertOptions) -> PolarsResult<Series> {
    kernels::input::pldt_as_unit(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=iso_field)]
fn pldt_iso(inputs: &[Series], kwargs: kernels::iso::Options) -> PolarsResult<Series> {
    kernels::iso::pldt_iso(inputs, kwargs, crate::parser::text::UNICODE)
}

#[polars_expr(output_type_func_with_kwargs=operations_field)]
fn pldt_transform(inputs: &[Series], kwargs: kernels::operations::Options) -> PolarsResult<Series> {
    kernels::operations::pldt_transform(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=output_field)]
fn pldt_output(inputs: &[Series], kwargs: kernels::output::Kwargs) -> PolarsResult<Series> {
    kernels::output::pldt_output(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=periods_field)]
fn pldt_period(inputs: &[Series], kwargs: kernels::periods::Options) -> PolarsResult<Series> {
    kernels::periods::pldt_period(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=queries_field)]
fn pldt_query(inputs: &[Series], kwargs: kernels::queries::Options) -> PolarsResult<Series> {
    kernels::queries::pldt_query(inputs, kwargs)
}

#[polars_expr(output_type_func_with_kwargs=text_field)]
fn pldt_parse(inputs: &[Series], kwargs: kernels::text::Options) -> PolarsResult<Series> {
    kernels::text::pldt_parse(inputs, kwargs, crate::parser::text::UNICODE)
}

#[polars_expr(output_type_func_with_kwargs=timezone_field)]
fn pldt_timezone(inputs: &[Series], kwargs: kernels::timezone::Options) -> PolarsResult<Series> {
    kernels::timezone::pldt_timezone(inputs, kwargs)
}

fn text_field(fields: &[Field], kwargs: kernels::text::Options) -> PolarsResult<Field> {
    kernels::text::output_field(fields, kwargs, crate::parser::text::UNICODE)
}
