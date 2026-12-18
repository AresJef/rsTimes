"""Stable native operation selectors, checked against rstimes-core."""

from typing import Final, Literal

# Pddt overloads require literal selectors across module boundaries.
QUERY_ISO_YEAR: Final[Literal[0]] = 0
QUERY_ISO_WEEK: Final[Literal[1]] = 1
QUERY_ISO_WEEKDAY: Final[Literal[2]] = 2
QUERY_DAYS_IN_YEAR: Final[Literal[3]] = 3
QUERY_DAYS_BEFORE_YEAR: Final[Literal[4]] = 4
QUERY_DAYS_IN_QUARTER: Final[Literal[5]] = 5
QUERY_DAYS_BEFORE_QUARTER: Final[Literal[6]] = 6
QUERY_DAY_OF_QUARTER: Final[Literal[7]] = 7
QUERY_DAYS_BEFORE_MONTH: Final[Literal[8]] = 8
QUERY_DAY_OF_MONTH: Final[Literal[9]] = 9
QUERY_MILLISECOND: Final[Literal[10]] = 10
QUERY_LEAP_BETWEEN: Final[Literal[11]] = 11
QUERY_UTC_OFFSET: Final[Literal[12]] = 12
QUERY_YEAR: Final[Literal[20]] = 20
QUERY_MONTH: Final[Literal[21]] = 21
QUERY_DAY: Final[Literal[22]] = 22
QUERY_HOUR: Final[Literal[23]] = 23
QUERY_MINUTE: Final[Literal[24]] = 24
QUERY_SECOND: Final[Literal[25]] = 25
QUERY_MICROSECOND: Final[Literal[26]] = 26
QUERY_NANOSECOND: Final[Literal[27]] = 27
QUERY_WEEKDAY: Final[Literal[28]] = 28
QUERY_DAY_OF_YEAR: Final[Literal[29]] = 29
QUERY_DAYS_IN_MONTH: Final[Literal[30]] = 30
QUERY_QUARTER: Final[Literal[31]] = 31
QUERY_IS_YEAR: Final[Literal[100]] = 100
QUERY_IS_QUARTER: Final[Literal[101]] = 101
QUERY_IS_MONTH: Final[Literal[102]] = 102
QUERY_IS_WEEKDAY: Final[Literal[103]] = 103
QUERY_IS_DAY: Final[Literal[104]] = 104
QUERY_IS_LONG_YEAR: Final[Literal[105]] = 105
QUERY_IS_DST: Final[Literal[106]] = 106
QUERY_IS_PAST: Final[Literal[107]] = 107
QUERY_IS_FUTURE: Final[Literal[108]] = 108
QUERY_IS_LEAP_YEAR: Final[Literal[109]] = 109
QUERY_INDEX_YEAR: Final[Literal[200]] = 200
QUERY_ISO_CALENDAR: Final[Literal[201]] = 201
QUERY_TIMEDF: Final[Literal[202]] = 202
QUERY_UTC_TIMEDF: Final[Literal[203]] = 203

OUTPUT_SECONDS: Final[int] = 0
OUTPUT_MICROSECONDS: Final[int] = 1
OUTPUT_ORDINAL: Final[int] = 2
OUTPUT_TIMESTAMP: Final[int] = 3
OUTPUT_NAIVE: Final[int] = 4
OUTPUT_DATE: Final[int] = 5
OUTPUT_TIME: Final[int] = 6
OUTPUT_ISOFORMAT: Final[int] = 10
OUTPUT_CTIME: Final[int] = 11
OUTPUT_MONTH_NAME: Final[int] = 12
OUTPUT_WEEKDAY_NAME: Final[int] = 13
OUTPUT_TZNAME: Final[int] = 14

BOUNDARY_FIRST: Final[int] = 0
BOUNDARY_LAST: Final[int] = 1
BOUNDARY_START: Final[int] = 2
BOUNDARY_END: Final[int] = 3

ROUNDING_NEAREST: Final[int] = 0
ROUNDING_CEIL: Final[int] = 1
ROUNDING_FLOOR: Final[int] = 2

OPERAND_UNKNOWN: Final[int] = 0
OPERAND_DELTA: Final[int] = 1
OPERAND_SPAN: Final[int] = 2
OPERAND_DATE: Final[int] = 3

STORAGE_NATIVE: Final[int] = 0
STORAGE_NUMPY: Final[int] = 1
STORAGE_BINARY: Final[int] = 2

BUCKET_YEAR: Final[int] = 0
BUCKET_QUARTER: Final[int] = 1
BUCKET_MONTH: Final[int] = 2
