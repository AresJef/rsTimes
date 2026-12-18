//! Stable operation selectors shared by the temporal adapters.

/// Query selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Query {
    /// iso year.
    IsoYear = 0,
    /// iso week.
    IsoWeek = 1,
    /// iso weekday.
    IsoWeekday = 2,
    /// days in year.
    DaysInYear = 3,
    /// days before year.
    DaysBeforeYear = 4,
    /// days in quarter.
    DaysInQuarter = 5,
    /// days before quarter.
    DaysBeforeQuarter = 6,
    /// day of quarter.
    DayOfQuarter = 7,
    /// days before month.
    DaysBeforeMonth = 8,
    /// day of month.
    DayOfMonth = 9,
    /// millisecond.
    Millisecond = 10,
    /// leap between.
    LeapBetween = 11,
    /// utc offset.
    UtcOffset = 12,
    /// year.
    Year = 20,
    /// month.
    Month = 21,
    /// day.
    Day = 22,
    /// hour.
    Hour = 23,
    /// minute.
    Minute = 24,
    /// second.
    Second = 25,
    /// microsecond.
    Microsecond = 26,
    /// nanosecond.
    Nanosecond = 27,
    /// weekday.
    Weekday = 28,
    /// day of year.
    DayOfYear = 29,
    /// days in month.
    DaysInMonth = 30,
    /// quarter.
    Quarter = 31,
    /// is year.
    IsYear = 100,
    /// is quarter.
    IsQuarter = 101,
    /// is month.
    IsMonth = 102,
    /// is weekday.
    IsWeekday = 103,
    /// is day.
    IsDay = 104,
    /// is long year.
    IsLongYear = 105,
    /// is dst.
    IsDst = 106,
    /// is past.
    IsPast = 107,
    /// is future.
    IsFuture = 108,
    /// is leap year.
    IsLeapYear = 109,
    /// index year.
    IndexYear = 200,
    /// iso calendar.
    IsoCalendar = 201,
    /// timedf.
    Timedf = 202,
    /// utc timedf.
    UtcTimedf = 203,
}
/// Byte selector for [Query::IsoYear].
pub const QUERY_ISO_YEAR: u8 = Query::IsoYear as u8;
/// Byte selector for [Query::IsoWeek].
pub const QUERY_ISO_WEEK: u8 = Query::IsoWeek as u8;
/// Byte selector for [Query::IsoWeekday].
pub const QUERY_ISO_WEEKDAY: u8 = Query::IsoWeekday as u8;
/// Byte selector for [Query::DaysInYear].
pub const QUERY_DAYS_IN_YEAR: u8 = Query::DaysInYear as u8;
/// Byte selector for [Query::DaysBeforeYear].
pub const QUERY_DAYS_BEFORE_YEAR: u8 = Query::DaysBeforeYear as u8;
/// Byte selector for [Query::DaysInQuarter].
pub const QUERY_DAYS_IN_QUARTER: u8 = Query::DaysInQuarter as u8;
/// Byte selector for [Query::DaysBeforeQuarter].
pub const QUERY_DAYS_BEFORE_QUARTER: u8 = Query::DaysBeforeQuarter as u8;
/// Byte selector for [Query::DayOfQuarter].
pub const QUERY_DAY_OF_QUARTER: u8 = Query::DayOfQuarter as u8;
/// Byte selector for [Query::DaysBeforeMonth].
pub const QUERY_DAYS_BEFORE_MONTH: u8 = Query::DaysBeforeMonth as u8;
/// Byte selector for [Query::DayOfMonth].
pub const QUERY_DAY_OF_MONTH: u8 = Query::DayOfMonth as u8;
/// Byte selector for [Query::Millisecond].
pub const QUERY_MILLISECOND: u8 = Query::Millisecond as u8;
/// Byte selector for [Query::LeapBetween].
pub const QUERY_LEAP_BETWEEN: u8 = Query::LeapBetween as u8;
/// Byte selector for [Query::UtcOffset].
pub const QUERY_UTC_OFFSET: u8 = Query::UtcOffset as u8;
/// Byte selector for [Query::Year].
pub const QUERY_YEAR: u8 = Query::Year as u8;
/// Byte selector for [Query::Month].
pub const QUERY_MONTH: u8 = Query::Month as u8;
/// Byte selector for [Query::Day].
pub const QUERY_DAY: u8 = Query::Day as u8;
/// Byte selector for [Query::Hour].
pub const QUERY_HOUR: u8 = Query::Hour as u8;
/// Byte selector for [Query::Minute].
pub const QUERY_MINUTE: u8 = Query::Minute as u8;
/// Byte selector for [Query::Second].
pub const QUERY_SECOND: u8 = Query::Second as u8;
/// Byte selector for [Query::Microsecond].
pub const QUERY_MICROSECOND: u8 = Query::Microsecond as u8;
/// Byte selector for [Query::Nanosecond].
pub const QUERY_NANOSECOND: u8 = Query::Nanosecond as u8;
/// Byte selector for [Query::Weekday].
pub const QUERY_WEEKDAY: u8 = Query::Weekday as u8;
/// Byte selector for [Query::DayOfYear].
pub const QUERY_DAY_OF_YEAR: u8 = Query::DayOfYear as u8;
/// Byte selector for [Query::DaysInMonth].
pub const QUERY_DAYS_IN_MONTH: u8 = Query::DaysInMonth as u8;
/// Byte selector for [Query::Quarter].
pub const QUERY_QUARTER: u8 = Query::Quarter as u8;
/// Byte selector for [Query::IsYear].
pub const QUERY_IS_YEAR: u8 = Query::IsYear as u8;
/// Byte selector for [Query::IsQuarter].
pub const QUERY_IS_QUARTER: u8 = Query::IsQuarter as u8;
/// Byte selector for [Query::IsMonth].
pub const QUERY_IS_MONTH: u8 = Query::IsMonth as u8;
/// Byte selector for [Query::IsWeekday].
pub const QUERY_IS_WEEKDAY: u8 = Query::IsWeekday as u8;
/// Byte selector for [Query::IsDay].
pub const QUERY_IS_DAY: u8 = Query::IsDay as u8;
/// Byte selector for [Query::IsLongYear].
pub const QUERY_IS_LONG_YEAR: u8 = Query::IsLongYear as u8;
/// Byte selector for [Query::IsDst].
pub const QUERY_IS_DST: u8 = Query::IsDst as u8;
/// Byte selector for [Query::IsPast].
pub const QUERY_IS_PAST: u8 = Query::IsPast as u8;
/// Byte selector for [Query::IsFuture].
pub const QUERY_IS_FUTURE: u8 = Query::IsFuture as u8;
/// Byte selector for [Query::IsLeapYear].
pub const QUERY_IS_LEAP_YEAR: u8 = Query::IsLeapYear as u8;
/// Byte selector for [Query::IndexYear].
pub const QUERY_INDEX_YEAR: u8 = Query::IndexYear as u8;
/// Byte selector for [Query::IsoCalendar].
pub const QUERY_ISO_CALENDAR: u8 = Query::IsoCalendar as u8;
/// Byte selector for [Query::Timedf].
pub const QUERY_TIMEDF: u8 = Query::Timedf as u8;
/// Byte selector for [Query::UtcTimedf].
pub const QUERY_UTC_TIMEDF: u8 = Query::UtcTimedf as u8;

/// Output selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Output {
    /// seconds.
    Seconds = 0,
    /// microseconds.
    Microseconds = 1,
    /// ordinal.
    Ordinal = 2,
    /// timestamp.
    Timestamp = 3,
    /// naive.
    Naive = 4,
    /// date.
    Date = 5,
    /// time.
    Time = 6,
    /// isoformat.
    Isoformat = 10,
    /// ctime.
    Ctime = 11,
    /// month name.
    MonthName = 12,
    /// weekday name.
    WeekdayName = 13,
    /// tzname.
    Tzname = 14,
}
/// Byte selector for [Output::Seconds].
pub const OUTPUT_SECONDS: u8 = Output::Seconds as u8;
/// Byte selector for [Output::Microseconds].
pub const OUTPUT_MICROSECONDS: u8 = Output::Microseconds as u8;
/// Byte selector for [Output::Ordinal].
pub const OUTPUT_ORDINAL: u8 = Output::Ordinal as u8;
/// Byte selector for [Output::Timestamp].
pub const OUTPUT_TIMESTAMP: u8 = Output::Timestamp as u8;
/// Byte selector for [Output::Naive].
pub const OUTPUT_NAIVE: u8 = Output::Naive as u8;
/// Byte selector for [Output::Date].
pub const OUTPUT_DATE: u8 = Output::Date as u8;
/// Byte selector for [Output::Time].
pub const OUTPUT_TIME: u8 = Output::Time as u8;
/// Byte selector for [Output::Isoformat].
pub const OUTPUT_ISOFORMAT: u8 = Output::Isoformat as u8;
/// Byte selector for [Output::Ctime].
pub const OUTPUT_CTIME: u8 = Output::Ctime as u8;
/// Byte selector for [Output::MonthName].
pub const OUTPUT_MONTH_NAME: u8 = Output::MonthName as u8;
/// Byte selector for [Output::WeekdayName].
pub const OUTPUT_WEEKDAY_NAME: u8 = Output::WeekdayName as u8;
/// Byte selector for [Output::Tzname].
pub const OUTPUT_TZNAME: u8 = Output::Tzname as u8;

/// Boundary selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Boundary {
    /// first.
    First = 0,
    /// last.
    Last = 1,
    /// start.
    Start = 2,
    /// end.
    End = 3,
}
/// Byte selector for [Boundary::First].
pub const BOUNDARY_FIRST: u8 = Boundary::First as u8;
/// Byte selector for [Boundary::Last].
pub const BOUNDARY_LAST: u8 = Boundary::Last as u8;
/// Byte selector for [Boundary::Start].
pub const BOUNDARY_START: u8 = Boundary::Start as u8;
/// Byte selector for [Boundary::End].
pub const BOUNDARY_END: u8 = Boundary::End as u8;

/// Rounding selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Rounding {
    /// nearest.
    Nearest = 0,
    /// ceil.
    Ceil = 1,
    /// floor.
    Floor = 2,
}
/// Byte selector for [Rounding::Nearest].
pub const ROUNDING_NEAREST: u8 = Rounding::Nearest as u8;
/// Byte selector for [Rounding::Ceil].
pub const ROUNDING_CEIL: u8 = Rounding::Ceil as u8;
/// Byte selector for [Rounding::Floor].
pub const ROUNDING_FLOOR: u8 = Rounding::Floor as u8;

/// Operand selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Operand {
    /// unknown.
    Unknown = 0,
    /// delta.
    Delta = 1,
    /// span.
    Span = 2,
    /// date.
    Date = 3,
}
/// Byte selector for [Operand::Unknown].
pub const OPERAND_UNKNOWN: u8 = Operand::Unknown as u8;
/// Byte selector for [Operand::Delta].
pub const OPERAND_DELTA: u8 = Operand::Delta as u8;
/// Byte selector for [Operand::Span].
pub const OPERAND_SPAN: u8 = Operand::Span as u8;
/// Byte selector for [Operand::Date].
pub const OPERAND_DATE: u8 = Operand::Date as u8;

/// Storage selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Storage {
    /// native.
    Native = 0,
    /// numpy.
    Numpy = 1,
    /// binary.
    Binary = 2,
}
/// Byte selector for [Storage::Native].
pub const STORAGE_NATIVE: u8 = Storage::Native as u8;
/// Byte selector for [Storage::Numpy].
pub const STORAGE_NUMPY: u8 = Storage::Numpy as u8;
/// Byte selector for [Storage::Binary].
pub const STORAGE_BINARY: u8 = Storage::Binary as u8;

/// Bucket selectors.
#[derive(Clone, Copy)]
#[repr(u8)]
pub enum Bucket {
    /// year.
    Year = 0,
    /// quarter.
    Quarter = 1,
    /// month.
    Month = 2,
}
/// Byte selector for [Bucket::Year].
pub const BUCKET_YEAR: u8 = Bucket::Year as u8;
/// Byte selector for [Bucket::Quarter].
pub const BUCKET_QUARTER: u8 = Bucket::Quarter as u8;
/// Byte selector for [Bucket::Month].
pub const BUCKET_MONTH: u8 = Bucket::Month as u8;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wire_ranges() {
        assert_eq!((QUERY_ISO_YEAR, QUERY_UTC_OFFSET), (0, 12));
        assert_eq!((QUERY_YEAR, QUERY_QUARTER), (20, 31));
        assert_eq!((QUERY_IS_YEAR, QUERY_IS_LEAP_YEAR), (100, 109));
        assert_eq!((QUERY_INDEX_YEAR, QUERY_UTC_TIMEDF), (200, 203));
        assert_eq!((OUTPUT_SECONDS, OUTPUT_TZNAME), (0, 14));
        assert_eq!((BOUNDARY_FIRST, BOUNDARY_END), (0, 3));
        assert_eq!((ROUNDING_NEAREST, ROUNDING_FLOOR), (0, 2));
        assert_eq!((OPERAND_UNKNOWN, OPERAND_DATE), (0, 3));
        assert_eq!((STORAGE_NATIVE, STORAGE_BINARY), (0, 2));
        assert_eq!((BUCKET_YEAR, BUCKET_MONTH), (0, 2));
    }
}
