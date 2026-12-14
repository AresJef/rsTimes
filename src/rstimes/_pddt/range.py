"""Prepare complete static frequency metadata for the native range generator."""
from datetime import timedelta,timezone
from functools import cache
from zoneinfo import ZoneInfo
from typing import TYPE_CHECKING, Literal, cast
import sys
import numpy as np
from .compat import pd, _ARRAY_HAS_FREQ, _PREPARED_RANGE_ARRAY
from .._native import _pddt_frequency, _pldt_frequency
from ..errors import _own_error, _external_error


if TYPE_CHECKING:
    from typing import Protocol

    class _NativeOffset(Protocol):
        """Actual public offset fields omitted by some pandas stub releases."""

        normalize: bool
        kwds: dict[str, object]
        n: int

    _CalendarMetadata = tuple[str, int, list[tuple[str, int]]]

_INVALID_METADATA=(ValueError,)
_UNIT_QUANTUM = {"s": 10**9, "ms": 10**6, "us": 10**3, "ns": 1}
_UNIT_LIMIT = {unit: 8_000_000_000_000_000_000 // quantum
               for unit, quantum in _UNIT_QUANTUM.items()}
if pd is not None:
    # pandas2 already owns these actual optional backend exception types.
    # Do not import or require pytz in a pandas3 environment.
    _pytz_errors=sys.modules.get("pytz.exceptions")
    if _pytz_errors is not None:
        _INVALID_METADATA+=tuple(getattr(_pytz_errors,name) for name in
            ("AmbiguousTimeError","NonExistentTimeError"))
    _o = pd.offsets
    _FIXED_METADATA = (
        (3600_000_000_000, _o.Hour), (60_000_000_000, _o.Minute),
        (1_000_000_000, _o.Second), (1_000_000, _o.Milli),
        (1000, _o.Micro), (1, _o.Nano),
    )
    _FIXED_SCALES = {cls: scale for scale, cls in _FIXED_METADATA}
    # Keys are actual classes, never the operand's class/module display name.
    _NATIVE = {
        _o.Nano: ("fixed", 1), _o.Micro: ("fixed", 1000),
        _o.Milli: ("fixed", 1_000_000), _o.Second: ("fixed", 1_000_000_000),
        _o.Minute: ("fixed", 60_000_000_000), _o.Hour: ("fixed", 3600_000_000_000),
        _o.Day: ("days", None), _o.Week: ("week", None),
        _o.BusinessDay: ("business", None), _o.CustomBusinessDay: ("custom_business", None),
        _o.MonthBegin: ("boundary", (1, True, False)),
        _o.MonthEnd: ("boundary", (1, False, False)),
        _o.QuarterBegin: ("boundary", (3, True, False)),
        _o.QuarterEnd: ("boundary", (3, False, False)),
        _o.YearBegin: ("boundary", (12, True, False)),
        _o.YearEnd: ("boundary", (12, False, False)),
        _o.BusinessMonthBegin: ("boundary", (1, True, True)),
        _o.BusinessMonthEnd: ("boundary", (1, False, True)),
        _o.BQuarterBegin: ("boundary", (3, True, True)),
        _o.BQuarterEnd: ("boundary", (3, False, True)),
        _o.BYearBegin: ("boundary", (12, True, True)),
        _o.BYearEnd: ("boundary", (12, False, True)),
        _o.CustomBusinessMonthBegin: ("custom_business_month", True),
        _o.CustomBusinessMonthEnd: ("custom_business_month", False),
        _o.SemiMonthBegin: ("semi", True), _o.SemiMonthEnd: ("semi", False),
        _o.WeekOfMonth: ("wom", False), _o.LastWeekOfMonth: ("wom", True),
    }
    _METADATA = {*_NATIVE, _o.DateOffset, _o.BusinessHour, _o.CustomBusinessHour, _o.FY5253, _o.FY5253Quarter}


def _metadata_fixed(step, minimum=None):
    """Optional pandas frequency metadata must not narrow the native value range."""
    for scale, cls in _FIXED_METADATA:
        if minimum is not None and scale > minimum:
            continue
        if step % scale == 0:
            try:
                return cls(step // scale)
            except OverflowError:
                return None


def _string_frequency(value):
    try:
        plan = _pldt_frequency(value)
    except (ValueError, OverflowError) as error:
        raise _own_error(error, "freq", value)
    if plan is None:
        # A signed implicit multiplier is valid in the shared grammar.
        if value[0] in "+-" and value[1].isalpha():
            value = value[0] + "1" + value[1:]
        try:
            return None, pd.tseries.frequencies.to_offset(value), True
        except Exception as error:
            raise _external_error(error)
    tick = plan.tick
    if tick is not None:
        metadata = _metadata_fixed(tick, plan.fixed_metadata_scale)
        if metadata is None:
            # Without a pandas offset, infer the unit from the exact step.
            plan = plan.with_inferred_precision()
        return plan, metadata, False
    class_name, n, fields = cast("_CalendarMetadata", plan.calendar_metadata)
    return plan, getattr(_o, class_name)(n, **dict(fields)), False


def frequency(value):
    """Return a native plan, optional original metadata and a delegate flag."""
    if value is None:
        return None, None, False
    source_type = type(value)
    if issubclass(source_type, str):
        if source_type is not str:
            value = str.__str__(value)
        return _string_frequency(value)
    elif issubclass(source_type, timedelta):
        plan = _pddt_frequency("duration", 1, {"duration": value})
        return plan, _metadata_fixed(plan.tick), False
    elif issubclass(source_type, _o.DateOffset):
        offset = value
    else:
        raise _own_error(TypeError("must be a frequency string, timedelta or pandas DateOffset"), "freq", value)
    spec = _NATIVE.get(type(offset))
    if spec is None:
        # Genuine custom callbacks and extra general/fiscal/business-hour semantics
        # stay wholly with the mature executor, with their original parameters.
        return None, offset, True
    kind, detail = spec
    # A successful real-type table lookup proves this complete offset protocol.
    native_offset = cast("_NativeOffset", offset)
    props: dict[str, object] = {"normalize": native_offset.normalize}
    kwargs = native_offset.kwds
    if kind == "fixed":
        props["tick"] = native_offset.n * detail
        props["precision"] = {1:"ns",1000:"us",1_000_000:"ms"}.get(detail,"s")
    elif kind == "week":
        props["weekday"] = kwargs.get("weekday")
    elif kind == "boundary":
        stride, start, business = detail
        props.update(stride=stride, start=start, business=business,
            anchor=kwargs["startingMonth"] if stride == 3 else kwargs["month"] if stride == 12 else 1)
    elif kind == "custom_business_month":
        props["start"] = detail
    elif kind == "semi":
        props.update(start=detail, day=kwargs["day_of_month"])
    elif kind == "wom":
        props.update(last=detail, weekday=kwargs["weekday"], week=0 if detail else kwargs["week"])
    calendar = kwargs.get("calendar")
    if calendar is not None:
        if type(calendar) is not np.busdaycalendar:
            return None, offset, True
        props["mask"] = calendar.weekmask.astype("uint8").tobytes()
        props["holidays"] = calendar.holidays.view("int64").tobytes()
    if "offset" in kwargs:
        props["duration"] = kwargs["offset"]
    return _pddt_frequency(kind, native_offset.n, props), offset, False


@cache
def _pandas_caps_calendar_ranges():
    # Two applications land on Apr 5, but multiplying the offset lands on
    # Apr 3. A generator with a scaled terminal bound emits only two rows.
    offset = _o.DateOffset(months=1, days=3)
    try:
        return len(pd.date_range("2024-01-28", periods=3, freq=offset)) == 2
    except (ValueError, OverflowError, TypeError, NotImplementedError):
        return False


def _outside_frequency_range(array, metadata):
    """Prove a generated naive column cannot match pandas' calendar range."""
    kind, _ = _NATIVE.get(type(metadata), (None, None))
    if array.tz is not None or kind in ("fixed", "days") or len(array) < 3:
        return False
    # Discrete native steps without a clock offset compose directly.
    if kind is not None and not cast("_NativeOffset", metadata).kwds.get("offset"):
        return False
    # The calendar generator only yields rows inside its directional terminal
    # bound. Check the original start qualifies, since pandas may roll it.
    try:
        first, last = array[0], array[-1]
        if first is pd.NaT or last is pd.NaT:
            return False
        end = first + (len(array) - 1) * metadata
        n = cast("_NativeOffset", metadata).n
        outside = last > end if n >= 0 else last < end
        if not outside or not metadata.is_on_offset(first) or not _pandas_caps_calendar_ranges():
            return False
        # The validator also accepts a match to its separately inferred
        # frequency, even when the generated rows cannot match.
        # Inference is independent of where pandas stores validated freq.
        # A missing capability is inconclusive, unlike an explicit None.
        inferred = getattr(array, "inferred_freq", ...)
        if inferred is None:
            return True
        if isinstance(inferred, _o.BaseOffset):
            inferred = inferred.freqstr
        return isinstance(inferred, str) and inferred != metadata.freqstr
    except (OverflowError, ValueError, TypeError, NotImplementedError):
        # Speculation about the bound cannot replace the host's real result.
        return False


def attach_frequency(array, metadata, *, generated=False):
    """Retain a standard frequency only when public pandas validation agrees.

    Localization may make a regular wall sequence irregular. A failed metadata
    validation does not invalidate its correctly computed date values. Genuine
    custom callback rules are not executed again just to recover metadata.
    """
    if metadata is None or type(metadata) not in _METADATA:
        return None
    if array.tz is not None and type(array.tz) not in (timezone,ZoneInfo):
        # Do not run arbitrary timezone callbacks again just for optional freq.
        return None
    if generated and _outside_frequency_range(array, metadata):
        return None
    try:
        if _ARRAY_HAS_FREQ:
            array.freq = metadata
            return array.freq
        # pandas3.1 moved this metadata to the Index. Use its public validator;
        # the temporary standard Index is needed only for a proposed frequency.
        return pd.DatetimeIndex(array, freq=metadata, copy=False).freq
    except _INVALID_METADATA:
        # This path is limited to exact mature built-in frequency classes;
        # arbitrary subclass callback failures are never swallowed here.
        return None
    except Exception as error:
        raise _external_error(error)


def prepared_utc_array(values, unit: Literal["s", "ms", "us", "ns"]):
    if _PREPARED_RANGE_ARRAY is None:
        return None
    dtype = pd.DatetimeTZDtype(unit=unit, tz=timezone.utc)
    return _PREPARED_RANGE_ARRAY(values, freq=None, dtype=dtype)


def _matches_month_ends(values):
    """Check every native tick against an independent NumPy month lattice."""
    if type(values) is not np.ndarray or values.ndim != 1 or values.dtype != np.dtype("datetime64[us]"):
        return False
    first, last = values[0], values[-1]
    # Stay inside the probed calendar span, with room for the next month.
    if not (np.datetime64("1000-01-01", "us") <= first <= last < np.datetime64("10001-01-01", "us")):
        return False
    month = int(first.astype("datetime64[M]").astype("int64"))
    count = len(values)
    if int(last.astype("datetime64[M]").astype("int64")) != month + count - 1:
        return False
    # Midnight on the first of the following month minus one day, with
    # the original sub-day clock. Checking only the ends misses interior edits.
    following = np.arange(month + 1, month + count + 1, dtype="int64").view("datetime64[M]")
    expected = following.astype("datetime64[us]").view("int64")
    ticks = values.view("int64")
    day = 86_400_000_000
    expected += int(ticks[0]) % day - day
    return np.array_equal(ticks, expected)


def prepared_range_array(values, metadata, source, plan, unit, *, normalize=None, trimmed=False):
    """Attach verified metadata to the native, naive start/periods result."""
    count = len(values)
    if _PREPARED_RANGE_ARRAY is None or plan is None or not count:
        return None
    cls = type(metadata)
    if cls is _o.MonthEnd:
        # Only this pandas version and this exact offset have been checked
        # against public validation. Other plans retain attach_frequency.
        if (pd.__version__ != "3.0.6" or unit != "us" or trimmed or normalize is not False
                or metadata.normalize is not False or metadata.n != 1 or metadata.kwds
                or not (source is metadata or (type(source) is str and source == "ME"))
                or plan.calendar_metadata != ("MonthEnd", 1, [])
                or not _matches_month_ends(values)):
            return None
        return _PREPARED_RANGE_ARRAY(values, freq=metadata, dtype=values.dtype)
    scale = _FIXED_SCALES.get(cls)
    if scale is None and cls is not _o.Day:
        # Calendar anchors and rolling rules require pandas validation.
        return None
    if metadata.normalize:
        return None
    source_type = type(source)
    if source_type is not str and source_type is not timedelta and source is not metadata:
        return None
    multiple = metadata.n
    if scale is None:
        calendar = plan.calendar_metadata
        if calendar is None or calendar[0] != "Day" or calendar[1] != multiple or calendar[2]:
            return None
        nanos = multiple * 86_400_000_000_000
    else:
        nanos = multiple * scale
        if plan.tick != nanos:
            return None
        if source_type is str or source_type is timedelta:
            minimum = plan.fixed_metadata_scale if source_type is str else abs(nanos)
            # Preserve the exact class chosen by the literal's metadata
            # resolution, even if a replacement offset has the same stride.
            if minimum < scale:
                return None
            if minimum > scale:
                for factor, _ in _FIXED_METADATA:
                    if factor <= scale:
                        break
                    if factor <= minimum and nanos % factor == 0:
                        return None
    if not 0 < abs(nanos) < 2**63:
        return None
    stride, remainder = divmod(nanos, _UNIT_QUANTUM[unit])
    if remainder:
        return None
    ticks = values.view("int64")
    first = int(ticks[0])
    span = stride * count
    terminal = first + span
    # Native generation produces contiguous, non-missing ticks for these
    # naive plans. Check the retained lattice and pandas' exclusive stop.
    # pandas 2.3 uses np.arange, whose length calculation divides in double.
    limit = _UNIT_LIMIT[unit]
    if (abs(span) >= 2**53 or abs(first) >= limit or abs(terminal) >= limit
            or int(ticks[-1]) != terminal - stride):
        return None
    return _PREPARED_RANGE_ARRAY(values, freq=metadata, dtype=values.dtype)


_ROUNDING_STEPS = {
    "D": 86_400_000_000_000,
    "h": 3_600_000_000_000,
    "min": 60_000_000_000,
    "s": 1_000_000_000,
    "ms": 1_000_000,
    "us": 1_000,
    "ns": 1,
}


def rounding_step(value):
    """Read a positive fixed rounding grid, retaining the current vocabulary."""
    if type(value) is str and value in _ROUNDING_STEPS:
        return _ROUNDING_STEPS[value]
    plan, metadata, delegated = frequency(value)
    if type(metadata) is _o.Day:
        step=metadata.n * 86_400_000_000_000
    else:
        step=None if plan is None else plan.tick
    if delegated or step is None or step<=0:
        raise _own_error(ValueError("rounding requires a positive fixed frequency, such as '15min', 'h' or 'D'"),"freq",value)
    return step


def mature_units(metadata, source, carrier=None):
    """Separate the mature engine's exact local carrier from final resolution.

    source is the original output requirement; carrier is an optional exact
    local working unit. Omission uses source for both roles.
    """
    if type(metadata) not in _METADATA:
        return None, None
    units = ("s", "ms", "us", "ns")
    required = 0
    kwargs = metadata.kwds
    generic = type(metadata) is _o.DateOffset
    business = type(metadata) in (_o.BusinessHour, _o.CustomBusinessHour)
    if any(key in kwargs for key in ("nanosecond", "nanoseconds")):
        required = 3
    elif business or any(key in kwargs for key in ("microsecond", "microseconds")):
        required = 2
    offset = kwargs.get("offset")
    if isinstance(offset, pd.Timedelta):
        required = max(required, units.index(offset.unit))
    output = max(units.index(source), required)
    working = max(units.index(source if carrier is None else carrier), required,
                  2 if generic or business else 0)
    return units[working], units[output]
