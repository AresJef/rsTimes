from datetime import date, datetime, tzinfo
import pandas as pd
from rstimes import Pldt
Pldt([1], unit='s')  # expect-error reportArgumentType
Pldt([1], as_unit='ns')  # expect-error reportCallIssue
Pldt.fromdatetime('2024-01-01', size=1)  # expect-error reportArgumentType
Pldt.fromdatetime64(datetime(2024, 1, 1), size=1)  # expect-error reportArgumentType
Pldt([1]).pldt.replace(day=1.5)  # expect-error reportArgumentType
Pldt([1]).pldt.round(unit='s')  # expect-error reportCallIssue
Pldt([1]).pldt.diff('2024-01-01', 'D', absolute='yes')  # expect-error reportArgumentType
Pldt([1]).fsp([3])  # expect-error reportArgumentType
Pldt([1]).copy(name=1)  # expect-error reportArgumentType
Pldt([1]).snap(freq='D')  # expect-error reportCallIssue
Pldt.utcnow(None)  # expect-error reportArgumentType
Pldt([1]).is_month(None)  # expect-error reportArgumentType
Pldt([1]).to_next_quarter(month='February')  # expect-error reportArgumentType


def rejected_zone(zone: tzinfo) -> None:
    Pldt([1], tz=zone)  # expect-error reportArgumentType

Pldt.date_range(start=pd.NA, periods=2)  # expect-error reportArgumentType
Pldt.date_range(end=pd.NaT, periods=2)  # expect-error reportArgumentType
Pldt([1]).is_year(pd.NA)  # expect-error reportArgumentType
Pldt([1]).is_month(pd.NaT)  # expect-error reportArgumentType
Pldt([1]).is_day(pd.NA)  # expect-error reportArgumentType
