"""Build and adjust a date index for pandas with explicit time units and shared calendar rules."""

from __future__ import annotations

from ._core import opcodes as _op
from collections.abc import Hashable, Iterable
import datetime as _dt
from datetime import timezone
from types import NotImplementedType
from typing import (
    TYPE_CHECKING, Generic, Literal, Self, SupportsFloat, SupportsIndex, TypeVar,
    cast, overload,
)

from zoneinfo import ZoneInfo, available_timezones

import numpy as np
from ._core.optional import require_pandas, loaded_polars, configure_pandas, warn_pandas_version
from .errors import _own_error, _external_error, _raise_argument_context

if TYPE_CHECKING:
    import pandas as pd
else:
    pd = require_pandas()
warn_pandas_version(pd)
configure_pandas(pd)

from ._native import (
    _pddt_result_type,
    _pddt_rescale,
    _pddt_register,
    _pddt_timezone,
    _integer_arg,
    _pddt_combine,
    _pddt_combine_inputs,
    _pddt_strptime,
    _pddt_fsp,
    _pddt_snap,
    _pddt_range,
    _pddt_range_endpoints,
    _pddt_range_external,
)
from ._core.types import boolean as _boolean, is_text, known_length as _size
from ._core.formatting import prepare_format as _prepare_format
from ._pddt.range import (
    frequency as _range_frequency,
    fixed_metadata_matches as _fixed_metadata_matches,
    attach_frequency as _range_attach_frequency,
    mature_units as _range_mature_units,
)
from ._pddt.buffer import (
    snapshot_ticks as _snapshot_ticks,
    restore_ticks as _restore_ticks,
    date_ticks as _date_ticks,
)
from ._pddt.compat import (
    _ARRAY_HAS_FREQ,
    _PREPARED_RANGE_ARRAY,
    index_array as _index_array,
    array_storage as _array_storage,
    register_index as _register_index,
)
from ._pddt.range import prepared_range_array as _range_prepared_array
from .parser import Configs
from ._pddt.state import capture as _capture_state, apply as _apply_state, recipe as _pickle_recipe, copy_value as _copy_value, reduce as _state_reduce, register as _register_state
from ._core.localization import resolve_timezone as _timezone, local_timezone as _local_timezone

from ._pddt.buffer import _wall_values
from ._pddt.compat import _convert_aware_index, _date_array, _finish, _finish_ticks, _wrap
from ._pddt.input import (
    _NAIVE_DATETIME_UNITS, _UNITS, _calendar_factory, _check_policies,
    _combine_part, _outer, _plain_part, _policies, _prepare, _unit,
    _timezone_snapshot, _timezone_values as _utc_values,
)
from ._pddt.ops import (
    _strftime,
    _UNSET,
    _binary,
    _NUMERIC_SECONDS,
    _NUMERIC_MICROSECONDS,
    _NUMERIC_ORDINAL,
    _NUMERIC_TIMESTAMP,
    _NUMERIC_TIMEDF,
    _NUMERIC_UTC_TIMEDF,
    _OBJECT_DATETIME,
    _OBJECT_DATE,
    _OBJECT_TIME,
    _OBJECT_TIMETZ,
    _OBJECT_TZNAME,
    _OBJECT_ISOFORMAT,
    _OBJECT_CTIME,
    _OBJECT_MONTH_NAME,
    _OBJECT_WEEKDAY_NAME,
    _calendar_query,
    _difference,
    _fields,
    _finish_period_values,
    _from_dates,
    _from_numeric,
    _incremented,
    _moved,
    _new_factory_index,
    _now,
    _numeric_export,
    _object_export,
    _period,
    _rounded,
)

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from pandas._libs.missing import NAType as _NAType
    from pandas._libs.tslibs.nattype import NaTType as _NaTType
    from .delta import Delta

type _DateValue = (
    str | _dt.date | _dt.datetime | np.datetime64 | SupportsIndex | float
    | np.float16 | np.float32 | np.float64 | None
)
type _DateCollection = Iterable[_DateValue] | np.ndarray | pd.Series | pd.Index | pd.api.extensions.ExtensionArray
type _Boolean = bool | np.bool_
type _BoolCollection = Iterable[_Boolean] | np.ndarray | pd.Series | pd.Index | pd.api.extensions.ExtensionArray
type _Ambiguous = Literal["raise", "NaT", "infer"] | _Boolean | _BoolCollection
type _Nonexistent = Literal["raise", "NaT", "shift_forward", "shift_backward"] | _dt.timedelta
type _Missing = None | _NAType | _NaTType
type _Column = np.ndarray | pd.Series | pd.Index | pd.api.extensions.ExtensionArray
type _IntegerInput = SupportsIndex | _Missing | Iterable[SupportsIndex | _Missing] | _Column
type _NumericInput = SupportsIndex | SupportsFloat | _Missing | Iterable[SupportsIndex | SupportsFloat | _Missing] | _Column
type _ActualDateInput = _dt.date | _Missing | Iterable[_dt.date | _Missing] | _Column
type _DatetimeInput = _dt.datetime | _Missing | Iterable[_dt.datetime | _Missing] | _Column
type _NumpyInput = np.datetime64 | _Missing | Iterable[np.datetime64 | _Missing] | _Column
type _IsoInput = str | _Missing | Iterable[str | _Missing] | _Column
type _CombineDate = (
    str | _dt.date | np.datetime64 | int | float | _Missing
    | Iterable[str | _dt.date | np.datetime64 | int | float | _Missing] | _Column
)
type _CombineTime = (
    str | _dt.time | _dt.datetime | np.datetime64 | int | float | _Missing
    | Iterable[str | _dt.time | _dt.datetime | np.datetime64 | int | float | _Missing] | _Column
)
type _IntegerArgument = SupportsIndex | Iterable[SupportsIndex] | _Column
type _OptionalField = SupportsIndex | None | Iterable[SupportsIndex | None] | _Column
type _StoredSelection = SupportsIndex | str | None | Iterable[SupportsIndex | str | None] | _Column


_STORAGE_FRACTION_DIGITS = {"s": 0, "ms": 3, "us": 6, "ns": 9}

if TYPE_CHECKING:
    from ._backend_types import _PandasDateTicks


_pddt_register(pd.NA, pd.NaT, _timezone)


def _restore_pddt_copy(cls,array,name,freq):
    if not isinstance(cls,type) or not issubclass(cls,Pddt):
        raise _own_error(TypeError("class must be Pddt or its subclass"),"state.class",cls)
    if not isinstance(array,pd.arrays.DatetimeArray):
        raise _own_error(TypeError("must be a DatetimeArray"),"state.data",array)
    # Base construction deliberately bypasses business __new__/__init__ during restore.
    if _ARRAY_HAS_FREQ:
        # Retain the original direct restore on pandas2/3.0. The array already
        # has the correct dtype/tz; no conversion or extra wrapper is needed.
        try:
            return pd.DatetimeIndex.__new__(cls,array,name=name,freq=freq,copy=False)
        except Exception as error:
            raise _external_error(error)
    return _wrap(cls,array,name=name,freq=freq)


def _restore_pddt(cls,marker,version,data,unit,tz,name,freq):
    entry="Pddt restore"
    try:
        if type(marker) is not str or marker!="rstimes.pddt":
            raise _own_error(ValueError("unsupported state marker; only the new Pddt format is accepted"),"state.marker",marker)
        if type(version) is not int:
            raise _own_error(TypeError("must be an exact int"),"state.version",version)
        if version!=1:
            raise _own_error(ValueError("unsupported Pddt state version"),"state.version",version)
        if not isinstance(cls,type) or not issubclass(cls,Pddt):
            raise _own_error(TypeError("class must be Pddt or its subclass"),"state.class",cls)
        if type(data) is not bytes:
            raise _own_error(TypeError("must be immutable date bytes"),"state.data",data)
        if len(data)%8:
            raise _own_error(ValueError("date bytes must contain complete int64 ticks"),"state.data",data)
        unit=_unit(unit)
        zone=None if tz is None else _timezone(tz,"state.tz")
        values=_restore_ticks(data, unit)
        return _wrap(cls,values,zone=zone,name=name,freq=freq)
    except Exception as error:
        _raise_argument_context(error,entry,"state",None)


class Pddt(pd.DatetimeIndex):
    """A pandas DatetimeIndex with calendar operations and an explicit time resolution.

    Examples
    --------
    >>> from rstimes import Pddt
    >>> end = Pddt(["2024-01-31"], unit="us").to_next_month()
    >>> end.strftime("%Y-%m-%d").tolist()
    ['2024-02-29']

    >>> Pddt([1], unit="ms").asi8.tolist()
    [1]
    >>> Pddt(["0000-01-01"], unit="us").year.tolist()
    [0]

    Parameters
    ----------
    data : one-dimensional collection
        Text, date, datetime, integer ticks or supported native temporal columns.
        Collections may mix supported date values. A scalar belongs in [value].
    unit : {'s', 'ms', 'us', 'ns'}, optional
        Storage resolution. Without a unit, text uses us for up to six fractional digits
        and ns for seven through nine, even if the additional digits are zero.
        Python datetime starts at us. Native dates retain their unit.
        Bare numbers mean ticks in unit, or nanoseconds when unit is omitted.
        Explicit construction must preserve all source precision.
    tz : tzinfo or str, optional
        Target timezone. Naive date fields are localized; aware dates and numeric
        ticks retain their actual instants. No target means no local-zone guess.
    default : date-like scalar, optional
        A complete independent date used only to fill missing text YMD fields.
        It is prepared once when first needed, not for native or empty inputs.
    yearfirst, dayfirst : bool or None, optional
        Explicit preferences override Configs; None uses Configs, then True/False.
    isoformat : bool, default True
        Try ISO first; ordinary shared parsing may still follow.
    strict : bool, default False
        Reject invalid/conflicting explicit fields when True. This is unrelated
        to the regional daylight-saving policies.
    cfg : Configs, optional
        Shared word and registered-region rules used by the Rust text parser.
    copy : bool, default False
        Isolate source data when True. False allows safe ownership sharing.
    name : hashable, optional
        Index name. By default a source Index or Series name is retained.
    freq : frequency, optional
        Frequency metadata validated by the final pandas index constructor.
    ambiguous, nonexistent : policy, default 'raise'
        Policies for interpreting regional local dates. Already-known instants
        do not need another ambiguity decision.

    Notes
    -----
    Numeric date data, integer fields, and counts reject booleans. Bare numeric
    ticks accept whole integers and whole-number floats; integer-only fields
    reject floats, including 1.0.

    Returns
    -------
    Pddt
        A real DatetimeIndex subclass with original order and missing positions.
    """

    if TYPE_CHECKING:
        # Actual inherited pandas storage, intentionally omitted by pandas-stubs.
        # These declarations create no runtime descriptors or replacement data.
        _data: _PandasDateTicks

        @property
        def asi8(self) -> NDArray[np.int64]:
            """Read integer ticks in the index's current unit.

            Timezone-aware dates use UTC coordinates. Missing dates are the pandas
            NaT sentinel, -(2**63). The property comes from pandas and keeps its
            native storage and ownership rules.

            Examples
            --------
            >>> from rstimes import Pddt
            >>> Pddt([1, None], unit="ms").asi8.tolist()
            [1, -9223372036854775808]
            """
            ...

    def __new__(
        cls,
        data: _DateCollection,
        *,
        unit: str | None=None,
        name: Hashable | None=None,
        copy: _Boolean=False,
        freq: object=None,
        tz: _dt.tzinfo | str | None=None,
        default: str | _dt.date | _dt.datetime | int | float | np.datetime64 | None=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """A date index with explicit resolution and shared Rust calendar rules.

        Parameters
        ----------
        data : one-dimensional collection
            Text, date, datetime, integer ticks or supported native temporal columns.
            Collections may mix supported date values. A scalar belongs in [value].
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Storage resolution. Without a unit, text uses us for up to six fractional digits
            and ns for seven through nine, even if the additional digits are zero.
            Python datetime starts at us. Native dates retain their unit.
            Bare numbers mean ticks in unit, or nanoseconds when unit is omitted.
            Explicit construction must preserve all source precision.
        tz : tzinfo or str, optional
            Target timezone. Naive date fields are localized; aware dates and numeric
            ticks retain their actual instants. No target means no local-zone guess.
        default : date-like scalar, optional
            A complete independent date used only to fill missing text YMD fields.
            It is prepared once when first needed, not for native or empty inputs.
        yearfirst, dayfirst : bool or None, optional
            Explicit preferences override Configs; None uses Configs, then True/False.
        isoformat : bool, default True
            Try ISO first; ordinary shared parsing may still follow.
        strict : bool, default False
            Reject invalid/conflicting explicit fields when True. This is unrelated
            to the regional daylight-saving policies.
        cfg : Configs, optional
            Shared word and registered-region rules used by the Rust text parser.
        copy : bool, default False
            Isolate source data when True. False allows safe ownership sharing.
        name : hashable, optional
            Index name. By default a source Index or Series name is retained.
        freq : frequency, optional
            Frequency metadata validated by the final pandas index constructor.
        ambiguous, nonexistent : policy, default 'raise'
            Policies for interpreting regional local dates. Already-known instants
            do not need another ambiguity decision. In Europe/Dublin's repeated hour,
            ambiguous=True selects summer standard time and False selects winter time
            with negative DST.

        Notes
        -----
        Numeric date data, integer fields, and counts reject booleans. Bare numeric
        ticks accept whole integers and whole-number floats; integer-only fields
        reject floats, including 1.0.

        Returns
        -------
        Pddt
            A real DatetimeIndex subclass with original order and missing positions.

        Raises
        ------
        TypeError
            An input collection, element, option, or timezone has an unsupported type.
        ParseError
            Text input cannot be interpreted under the requested parsing rules.
        ValueError
            A unit, precision conversion, timezone, or DST policy is invalid.
        OverflowError
            A value exceeds the target unit's capacity or supported timezone range.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt([1], unit="ms").asi8.tolist()
        [1]
        >>> Pddt(["0000-01-01"], unit="us").year.tolist()
        [0]
        """
        try:
            unit = _unit(unit, optional=True)
            copy = _boolean(copy, "Pddt", "copy")
            strict = _boolean(strict, "Pddt", "strict")
            isoformat = _boolean(isoformat, "Pddt", "isoformat")
            if yearfirst is not None:
                yearfirst = _boolean(yearfirst, "Pddt", "yearfirst")
            if dayfirst is not None:
                dayfirst = _boolean(dayfirst, "Pddt", "dayfirst")
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be a Configs instance or None"), "cfg", cfg)
            policy = _policies(ambiguous, nonexistent)
            target = None if tz is None else _timezone(tz, "tz")
            input_type = type(data)
            if (input_type is np.ndarray and _PREPARED_RANGE_ARRAY is not None
                    and cls is Pddt and target is None and freq is None):
                native = cast(np.ndarray, data)
                dtype = native.dtype
                source_unit = _NAIVE_DATETIME_UNITS.get(dtype) if native.ndim == 1 else None
                if (source_unit is not None and dtype.metadata is None
                        and (unit is None or unit == source_unit)):
                    _check_policies(policy, len(native))
                    # The source is already in its final unit. Keep a separate
                    # ndarray header, with private ticks only for copy=True.
                    values = native.copy() if copy else native.view()
                    return _finish_ticks(cls, values, name=name)
            if input_type is pd.DatetimeIndex and cls is Pddt and target is None and freq is None and not copy:
                index = cast(pd.DatetimeIndex, data)
                array = _index_array(index)
                if (
                    type(array) is pd.arrays.DatetimeArray
                    and (
                        type(array_zone := array.tz) is ZoneInfo
                        or (array_zone is None and type(_array_storage(array)) is np.ndarray
                            and array.dtype in _NAIVE_DATETIME_UNITS)
                    )
                    and index.freq is None
                    and (unit is None or unit == array.unit)
                ):
                    source_name = index.name
                    selected_name = source_name if name is None else name
                    if ((source_name is None or type(source_name) is str)
                            and (selected_name is None or type(selected_name) is str)):
                        _check_policies(policy, len(array))
                        # Match the no-frequency ndarray exit's omitted freq.
                        # Passing None explicitly mutates the fresh array metadata.
                        try:
                            return cast("Self", pd.DatetimeIndex.__new__(cls, array.view(), name=selected_name, copy=False))
                        except Exception as error:
                            raise _external_error(error)
            values, zone, source_name = _prepare(data, unit, target, copy, default,
                yearfirst, dayfirst, isoformat, strict, cfg, policy, "Pddt")
            if name is None:
                name = source_name
            if cls is Pddt:
                if freq is None:
                    return _finish_ticks(cls, values, zone=zone, name=name)
                return _finish_ticks(cls, values, zone=zone, name=name, freq=freq)
            # Already inside subclass construction. Do not call cls a second time.
            return _wrap(cls, values, zone=zone, name=name, freq=freq)
        except Exception as error:
            _raise_argument_context(error, "Pddt", "arguments", None)

    @classmethod
    def parse(
        cls,
        data: _DateCollection,
        *,
        unit: str | None=None,
        name: Hashable | None=None,
        copy: _Boolean=False,
        freq: object=None,
        tz: _dt.tzinfo | str | None=None,
        default: str | _dt.date | _dt.datetime | int | float | np.datetime64 | None=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Parse a collection using the same date, unit and timezone rules as Pddt.

        Parameters
        ----------
        data : one-dimensional collection
            Text, date, datetime, integer ticks or supported native temporal columns.
            Collections may mix supported date values. A scalar belongs in [value].
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Storage resolution. Without a unit, text uses us for up to six fractional digits
            and ns for seven through nine, even if the additional digits are zero.
            Python datetime starts at us. Native dates retain their unit.
            Bare numbers mean ticks in unit, or nanoseconds when unit is omitted.
            Explicit construction must preserve all source precision.
        tz : tzinfo or str, optional
            Target timezone. Naive date fields are localized; aware dates and numeric
            ticks retain their actual instants. No target means no local-zone guess.
        default : date-like scalar, optional
            A complete independent date used only to fill missing text YMD fields.
            It is prepared once when first needed, not for native or empty inputs.
        yearfirst, dayfirst : bool or None, optional
            Explicit preferences override Configs; None uses Configs, then True/False.
        isoformat : bool, default True
            Try ISO first; ordinary shared parsing may still follow.
        strict : bool, default False
            Reject invalid/conflicting explicit fields when True. This is unrelated
            to the regional daylight-saving policies.
        cfg : Configs, optional
            Shared word and registered-region rules used by the Rust text parser.
        copy : bool, default False
            Isolate source data when True. False allows safe ownership sharing.
        name : hashable, optional
            Index name. By default a source Index or Series name is retained.
        freq : frequency, optional
            Frequency metadata validated by the final pandas index constructor.
        ambiguous, nonexistent : policy, default 'raise'
            Policies for interpreting regional local dates. Already-known instants
            do not need another ambiguity decision. In Europe/Dublin's repeated hour,
            ambiguous=True selects summer standard time and False selects winter time
            with negative DST.

        Notes
        -----
        Numeric date data, integer fields, and counts reject booleans. Bare numeric
        ticks accept whole integers and whole-number floats; integer-only fields
        reject floats, including 1.0.

        Returns
        -------
        Pddt
            A real DatetimeIndex subclass with original order and missing positions.

        Raises
        ------
        TypeError
            An input collection, element, option, or timezone has an unsupported type.
        ParseError
            Text input cannot be interpreted under the requested parsing rules.
        ValueError
            A unit, precision conversion, timezone, or DST policy is invalid.
        OverflowError
            A value exceeds the target unit's capacity or supported timezone range.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.parse([1], unit="ms").asi8.tolist()
        [1]
        >>> Pddt.parse(["0000-01-01"], unit="us").year.tolist()
        [0]
        """
        try:
            try:
                result = cls(data, unit=unit, name=name, copy=copy, freq=freq, tz=tz,
                    default=default, yearfirst=yearfirst, dayfirst=dayfirst,
                    isoformat=isoformat, strict=strict, cfg=cfg,
                    ambiguous=ambiguous, nonexistent=nonexistent)
            except Exception as error:
                if cls is not Pddt:
                    raise _external_error(error)
                raise
            if not _pddt_result_type(result, cls, Pddt):
                raise _own_error(TypeError("subclass construction must return the corresponding Pddt subclass"))
            return result
        except Exception as error:
            _raise_argument_context(error, "Pddt.parse", "arguments", None)


    def as_unit(self, unit: str, round_ok: _Boolean=True) -> Self:
        """Return dates at another storage resolution.

        Parameters
        ----------
        unit : {'s', 'ms', 'us', 'ns'}
            Requested resolution. Capacity errors never silently change the unit.
        round_ok : bool, default True
            Permit discarding finer digits toward the earlier tick. False
            requires an exact conversion.

        Returns
        -------
        Pddt
            Converted dates preserving the name, timezone and missing positions.

        Raises
        ------
        TypeError
            The unit or round_ok argument has an unsupported type.
        ValueError
            The unit is unsupported, or round_ok=False would lose precision.
        OverflowError
            A value exceeds the target unit's capacity.

        Examples
        --------
        >>> import numpy as np
        >>> from rstimes import Pddt
        >>> Pddt(np.array([-1500], dtype='datetime64[ns]')).as_unit('us').asi8.tolist()
        [-2]
        """
        try:
            if type(unit) is not str or unit not in _UNITS:
                unit = _unit(unit)
            if type(round_ok) is not bool:
                round_ok = _boolean(round_ok, "Pddt.as_unit", "round_ok")
            array = _index_array(self)
            source_unit = array.unit
            if unit == source_unit:
                return self
            packed = _pddt_rescale(_snapshot_ticks(array.asi8, native_fallback=True), source_unit, unit,
                                  round_ok, "Pddt.as_unit")
            values = _date_ticks(packed, unit)
            return _finish(type(self), values, zone=array.tz, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.as_unit", "unit", unit)


    @property
    def tzinfo(self) -> _dt.tzinfo | None:
        """The timezone shared by this column, or None for naive dates.

        Returns
        -------
        datetime.tzinfo or None
            Actual timezone metadata, independent of any single row's offset.
        """
        return _index_array(self).tz

    @property
    def tz_available(self) -> set[str]:
        """The region names available to ZoneInfo on this system.

        Returns
        -------
        set[str]
            Available IANA timezone keys. This does not read the local clock.
        """
        try:
            return available_timezones()
        except Exception as error:
            _raise_argument_context(_external_error(error), "Pddt.tz_available", "arguments", None)

    def is_utc(self) -> bool:
        """Return whether this column uses datetime.timezone.utc.

        Returns
        -------
        bool
            One metadata result for the whole column, including an empty one.
        """
        return _index_array(self).tz is timezone.utc

    def is_local(self) -> bool:
        """Return whether the column uses the cached process-local timezone.

        Returns
        -------
        bool
            False for a naive column. The local timezone is loaded only when
            a timezone-bearing column actually needs this query.
        """
        zone = _index_array(self).tz
        if zone is None:
            return False
        try:
            return zone is _local_timezone()
        except Exception as error:
            _raise_argument_context(_external_error(error), "Pddt.is_local", "arguments", None)

    def tz_convert(self, tz: _dt.tzinfo | str | None) -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY011; see tests/typing/pyright_exceptions.json.
        """Convert aware dates to another timezone, preserving actual instants.

        Parameters
        ----------
        tz : datetime.tzinfo, str or None
            Target timezone. None converts to UTC and removes timezone metadata.
            A naive source is an error; use tz_localize to interpret its clocks.

        Returns
        -------
        Pddt
            Same instants, unit, name and missing positions in this date class.

        Raises
        ------
        TypeError
            The source is naive or the timezone type is unsupported.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt([0], unit="s", tz="UTC").tz_convert("Asia/Shanghai").hour.tolist()
        [8]
        """
        try:
            array = _index_array(self)
            snapshot = _timezone_snapshot(array)
            source = array.tz
            if source is None:
                raise _own_error(TypeError("source is naive; attach its timezone with tz_localize first"))
            target = None if tz is None else _timezone(tz, "tz")
            if target is source:
                return self
            converted = _convert_aware_index(self, array, target)
            if converted is not None:
                return cast("Self", converted)
            return _finish_ticks(type(self), _utc_values(array, snapshot), zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_convert", "arguments", None)

    def tz_localize(  # pyright: ignore[reportIncompatibleMethodOverride] -- TY012; see tests/typing/pyright_exceptions.json.
        self,
        tz: _dt.tzinfo | str | None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Interpret naive clocks in a region, or remove a zone without moving them.

        Parameters
        ----------
        tz : datetime.tzinfo, str or None
            Region or offset to attach to naive local dates. None removes a zone
            and keeps local clock fields. Aware dates cannot receive a new zone.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            'raise', 'NaT' or 'infer', or actual candidate choices. A collection
            matches every input position, including ordinary and missing rows.
            In Europe/Dublin, True selects summer standard time and False
            selects winter time with negative DST.
        nonexistent : str or timedelta, default 'raise'
            'raise', 'NaT', 'shift_forward', 'shift_backward', or one clock shift.
            Boundary shifts select the nearest existing boundary at this unit.

        Returns
        -------
        Pddt
            Localized dates preserving unit, name and original missing positions.

        Raises
        ------
        TypeError
            A policy has an unsupported type, or an aware source is relocalized.
        ValueError
            A local time cannot be resolved or a result loses unit precision.
        OverflowError
            A result exceeds the current unit or dynamic timezone range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-timezones-interop.html#reader-pddt-timezone-choices
        """
        try:
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            snapshot = _timezone_snapshot(array)
            target = None if tz is None else _timezone(tz, "tz")
            source = array.tz
            if source is not None and target is not None:
                raise _own_error(TypeError("source already has a timezone; use tz_convert to preserve its instants"))
            if source is None and target is None:
                return self
            values = _utc_values(array, snapshot)
            unit = np.datetime_data(values.dtype)[0]
            if target is timezone.utc:
                if snapshot is None:
                    from ._native import _PddtTicks

                    # Only a native TickSpan proves the original slice is safe.
                    captured = _snapshot_ticks(values)
                    if type(captured) is not _PddtTicks:
                        values = _date_ticks(captured, unit)
            else:
                packed = _pddt_timezone(values, unit, policy, target, source, "Pddt.tz_localize")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_localize", "arguments", None)

    def astimezone(
        self,
        tz: _dt.tzinfo | str | None=None,
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Convert to a zone; a naive source is first interpreted in local time.

        Parameters
        ----------
        tz : datetime.tzinfo, str or None, default None
            Target timezone. None means the process-local timezone.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Policy used only if the naive source needs regional interpretation.
        nonexistent : str or timedelta, default 'raise'
            Missing-local-time policy used only for that source interpretation.

        Returns
        -------
        Pddt
            The same actual instants displayed in the target zone.

        Raises
        ------
        ValueError
            A required local time cannot be resolved.
        TypeError
            A timezone or policy has an unsupported type.
        OverflowError
            A result exceeds the current unit or supported timezone range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-timezones-interop.html#reader-pddt-timezone-choices
        """
        try:
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            snapshot = _timezone_snapshot(array)
            target = _local_timezone() if tz is None else _timezone(tz, "tz")
            source = array.tz
            if source is target:
                return self
            converted = _convert_aware_index(self, array, target)
            if converted is not None:
                return cast("Self", converted)
            values = _utc_values(array, snapshot)
            if source is None:
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, _local_timezone(), None, "Pddt.astimezone")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.astimezone", "arguments", None)

    def tz_switch(
        self,
        targ_tz: _dt.tzinfo | str | None,
        base_tz: _dt.tzinfo | str | None=None,
        naive: _Boolean=False,
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Convert between zones, optionally keeping the final clock without a zone.

        Parameters
        ----------
        targ_tz : datetime.tzinfo, str or None
            Target zone. None only removes the current zone, preserving its clock.
        base_tz : datetime.tzinfo, str or None, default None
            Required source interpretation for naive dates and a non-None target.
            An aware source already defines its actual instants and ignores it.
        naive : bool, default False
            Remove the target zone after conversion, keeping the target clock.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Policy for a required naive source interpretation.
        nonexistent : str or timedelta, default 'raise'
            Policy for missing local times in that source interpretation.

        Returns
        -------
        Pddt
            Converted dates of this class, with the same unit and name.

        Raises
        ------
        ValueError
            A naive source has no base_tz or cannot be resolved by the policies.
        TypeError
            A flag, timezone or policy has an unsupported type.
        OverflowError
            A result exceeds the current unit or supported timezone range.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-timezones-interop.html#reader-pddt-timezone-choices
        """
        try:
            naive = _boolean(naive, "Pddt.tz_switch", "naive")
            policy = _policies(ambiguous, nonexistent)
            array = _index_array(self)
            _check_policies(policy, len(array))
            snapshot = _timezone_snapshot(array)
            if targ_tz is None:
                source = array.tz
                if source is None:
                    return self
                values = _utc_values(array, snapshot)
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, None, source, "Pddt.tz_switch")
                values = _date_ticks(packed, unit)
                return _finish_ticks(type(self), values, name=self.name)
            target = _timezone(targ_tz, "targ_tz")
            if not naive:
                converted = _convert_aware_index(self, array, target)
                if converted is not None:
                    return cast("Self", converted)
            values = _utc_values(array, snapshot)
            base = None
            if array.tz is None:
                if base_tz is None:
                    raise _own_error(ValueError("naive dates need base_tz, for example tz_switch('UTC', base_tz='Asia/Shanghai')"), "base_tz", base_tz)
                base = _timezone(base_tz, "base_tz")
            if base is not None or naive:
                unit = np.datetime_data(values.dtype)[0]
                packed = _pddt_timezone(values, unit, policy, base,
                    target if naive else None, "Pddt.tz_switch")
                values = _date_ticks(packed, unit)
            return _finish_ticks(type(self), values, zone=None if naive else target, name=self.name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.tz_switch", "arguments", None)


    @classmethod
    def now(
        cls,
        size: SupportsIndex,
        *,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Repeat one current system time in this column's chosen resolution.

        Parameters
        ----------
        size : int
            Nonnegative number of identical dates. Booleans and floats are
            rejected. Zero does not read the clock.
        tz : datetime.tzinfo, str or None, default None
            Target zone. None returns the complete local naive clock.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Default us. Coarser units take the earlier boundary. Nanoseconds
            retain actual system precision, without inventing finer digits.
        name : hashable, optional
            Name of the index.

        Returns
        -------
        Pddt
            size copies of one current value, constructed once as this class.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.now(0, unit="ns").unit
        'ns'
        """
        try:
            return _now(cls, size, tz, unit, name, "now")
        except Exception as error:
            _raise_argument_context(error, "Pddt.now", "arguments", None)

    @classmethod
    def today(cls, size: SupportsIndex, *, unit: str | None=None, name: Hashable | None=None) -> Self:
        """Repeat the complete current local time, as datetime.today does.

        Parameters
        ----------
        size : integer
            Nonnegative number of repeated dates; zero does not read the clock.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Default us. Coarser units take the earlier boundary.
        name : hashable, optional
            Name of the index.

        Returns
        -------
        Pddt
            Local naive dates retaining the clock, microseconds and any supported
            system nanoseconds. This method does not normalize to midnight.
        """
        try:
            return _now(cls, size, None, unit, name, "today")
        except Exception as error:
            _raise_argument_context(error, "Pddt.today", "arguments", None)

    @classmethod
    def utcnow(cls, size: SupportsIndex, *, unit: str | None=None, name: Hashable | None=None) -> Self:
        """Repeat one current actual time with datetime.timezone.utc.

        Parameters
        ----------
        size : integer
            Nonnegative number of repeated dates; zero does not read the clock.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Default us. Nanoseconds retain the actual system clock's digits.
        name : hashable, optional
            Name of the index.

        Returns
        -------
        Pddt
            An aware UTC column. All valid rows contain exactly the same value.
        """
        try:
            return _now(cls, size, timezone.utc, unit, name, "utcnow")
        except Exception as error:
            _raise_argument_context(error, "Pddt.utcnow", "arguments", None)


    @classmethod
    def fromseconds(
        cls,
        seconds: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build dates from seconds on the naive epoch clock, optionally attaching tz.

        Parameters
        ----------
        seconds : numeric scalar or one-dimensional collection
            Seconds from 1970-01-01 00:00 without a host-local conversion.
            Integers remain exact; fractional seconds retain up to nanoseconds.
            Textual numbers and booleans are rejected. Date missing values stay NaT.
        size : integer, optional
            Required for a scalar; omitted for a collection. Scalars are prepared
            once and repeated. A length-one collection is still a collection.
        tz : datetime.tzinfo, str or None, default None
            Attach this zone to the computed clock fields. None keeps them naive.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, independent of the seconds input unit. Defaults
            to us, or ns for a real nonzero nanosecond tail; no automatic fallback.
        name : hashable, optional
            Name of the result; a source Series or Index name is retained by default.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Repeated-local-time strategy, if attaching a region needs it.
        nonexistent : str or timedelta, default 'raise'
            Missing-local-time strategy for that region.

        Returns
        -------
        Pddt
            Dates on the requested clock, unit and timezone.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.fromseconds(0, size=1, tz="Asia/Shanghai").hour.tolist()
        [0]
        >>> Pddt.fromseconds([1.5], unit="ms").asi8.tolist()
        [1500]
        """
        try:
            return _from_numeric(cls, seconds, size, tz, unit, name, ambiguous,
                nonexistent, "seconds", "Pddt.fromseconds", "seconds")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromseconds", "arguments", None)

    @classmethod
    def frommicroseconds(
        cls,
        us: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build dates from integer microseconds on the naive epoch clock.

        Parameters
        ----------
        us : int or one-dimensional int collection
            Microseconds from naive 1970-01-01. All finite floats, booleans,
            and textual numbers are rejected.
        size : integer, optional
            Required for a scalar and omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Zone to attach to the calculated clock fields, without an instant conversion.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us. Explicit conversion must be lossless.
        name : hashable, optional
            Name of the result, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Strategy when the attached region repeats a local time.
        nonexistent : str or timedelta, default 'raise'
            Strategy when that local time does not exist.

        Returns
        -------
        Pddt
            Dates of this class, preserving missing input positions.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.frommicroseconds(0, size=1, tz="Asia/Shanghai").hour.tolist()
        [0]
        """
        try:
            return _from_numeric(cls, us, size, tz, unit, name, ambiguous,
                nonexistent, "us", "Pddt.frommicroseconds", "us")
        except Exception as error:
            _raise_argument_context(error, "Pddt.frommicroseconds", "arguments", None)

    @classmethod
    def fromtimestamp(
        cls,
        ts: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Build from real UTC epoch seconds, converting to a zone or local naive time.

        Parameters
        ----------
        ts : numeric scalar or one-dimensional collection
            Actual seconds elapsed since 1970-01-01T00:00:00Z. No textual numbers
            or booleans. Missing date values propagate to NaT.
        size : integer, optional
            Required for a scalar; omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Display zone. None uses local time and removes its zone metadata.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution. Defaults to us, or ns for a real nanosecond tail.
        name : hashable, optional
            Name of the result, otherwise inherited from a source column.

        Returns
        -------
        Pddt
            Same actual instants in the requested display coordinates.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.fromtimestamp(0, size=1, tz="Asia/Shanghai").hour.tolist()
        [8]
        """
        try:
            return _from_numeric(cls, ts, size, tz, unit, name, "raise",
                "raise", "timestamp", "Pddt.fromtimestamp", "ts")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromtimestamp", "arguments", None)

    @classmethod
    def utcfromtimestamp(
        cls,
        ts: _NumericInput,
        *,
        size: SupportsIndex | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
    ) -> Self:
        """Build aware UTC dates from real POSIX seconds.

        Parameters
        ----------
        ts : numeric scalar or one-dimensional collection
            Actual seconds since the UTC epoch; missing date positions stay NaT.
        size : integer, optional
            Required for a scalar and omitted for a collection.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us or ns for an actual finer tail.
        name : hashable, optional
            Name of the result, otherwise inherited from a source column.

        Returns
        -------
        Pddt
            Dates of this class with datetime.timezone.utc metadata.
        """
        try:
            return _from_numeric(cls, ts, size, timezone.utc, unit, name, "raise",
                "raise", "timestamp", "Pddt.utcfromtimestamp", "ts")
        except Exception as error:
            _raise_argument_context(error, "Pddt.utcfromtimestamp", "arguments", None)

    @classmethod
    def fromdate(
        cls,
        dt: _ActualDateInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Take the year, month and day from real date values.

        Parameters
        ----------
        dt : date, datetime or corresponding native pandas/Polars column
            Clock digits and source timezone are discarded. An explicit tz describes midnight in that zone. Missing positions remain NaT.
        size : integer, optional
            Required for a scalar; omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone, with the field interpretation described above.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution. Native precision is retained by default;
            explicitly selected units must preserve the source exactly.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy when interpreting a regional local clock.
        nonexistent : str or timedelta, default 'raise'
            Policy for a regional local clock that does not exist.

        Returns
        -------
        Pddt
            Dates of this class, in original order and with missing positions.
        """
        try:
            return _from_dates(cls, dt, size, tz, unit, name, ambiguous,
                nonexistent, "date", "Pddt.fromdate")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdate", "arguments", None)

    @classmethod
    def fromdatetime(
        cls,
        dt: _DatetimeInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Keep local fields from real datetime values.

        Parameters
        ----------
        dt : datetime, Pydt, pandas Timestamp or native Datetime column
            Without tz, retain source zones and known instants. An explicit tz replaces the zone while keeping clock fields, including nanoseconds. Missing positions remain NaT.
        size : integer, optional
            Required for a scalar; omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone, with the field interpretation described above.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution. Native precision is retained by default;
            explicitly selected units must preserve the source exactly.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy when interpreting a regional local clock.
        nonexistent : str or timedelta, default 'raise'
            Policy for a regional local clock that does not exist.

        Returns
        -------
        Pddt
            Dates of this class, in original order and with missing positions.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt.html#reader-pddt-datetime-source-zone
        """
        try:
            return _from_dates(cls, dt, size, tz, unit, name, ambiguous,
                nonexistent, "datetime", "Pddt.fromdatetime")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdatetime", "arguments", None)

    @classmethod
    def fromdatetime64(
        cls,
        dt64: _NumpyInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Decode real NumPy datetime64 values and their native units.

        Parameters
        ----------
        dt64 : NumPy datetime64 scalar or one-dimensional collection
            An explicit tz is attached to decoded local fields; it does not reinterpret the source as UTC. Missing positions remain NaT.
        size : integer, optional
            Required for a scalar; omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone, with the field interpretation described above.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution. Native precision is retained by default;
            explicitly selected units must preserve the source exactly.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy when interpreting a regional local clock.
        nonexistent : str or timedelta, default 'raise'
            Policy for a regional local clock that does not exist.

        Returns
        -------
        Pddt
            Dates of this class, in original order and with missing positions.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt.html#reader-pddt-numpy-date-input
        """
        try:
            return _from_dates(cls, dt64, size, tz, unit, name, ambiguous,
                nonexistent, "numpy", "Pddt.fromdatetime64")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdatetime64", "arguments", None)

    @classmethod
    def fromordinal(
        cls,
        ordinal: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from continuous Gregorian day numbers.

        Day 1 is 0001-01-01; zero and negative days are real earlier dates.

        Parameters
        ----------
        ordinal : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        size : integer, optional
            Required when all components are scalars. With any collection,
            scalars broadcast and all collections must have the same length.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone attached to the resulting local midnights.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us. Capacity errors never change the unit.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy for a repeated regional midnight.
        nonexistent : str or timedelta, default 'raise'
            Policy for a missing regional midnight.

        Returns
        -------
        Pddt
            Native calendar results, including representable zero or negative years.
        """
        try:
            return _calendar_factory(cls, (ordinal,), "ordinal", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromordinal")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromordinal", "arguments", None)

    @classmethod
    def fromisocalendar(
        cls,
        year: _IntegerInput,
        week: _IntegerInput,
        weekday: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from ISO year, week and weekday.

        Week and weekday must be positive. High week values select the year's last actual ISO week; high weekdays select Sunday.

        Parameters
        ----------
        year : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        week : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        weekday : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        size : integer, optional
            Required when all components are scalars. With any collection,
            scalars broadcast and all collections must have the same length.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone attached to the resulting local midnights.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us. Capacity errors never change the unit.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy for a repeated regional midnight.
        nonexistent : str or timedelta, default 'raise'
            Policy for a missing regional midnight.

        Returns
        -------
        Pddt
            Native calendar results, including representable zero or negative years.
        """
        try:
            return _calendar_factory(cls, (year, week, weekday), "iso", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromisocalendar")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromisocalendar", "arguments", None)

    @classmethod
    def fromdayofyear(
        cls,
        year: _IntegerInput,
        doy: _IntegerInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build midnights from year and day of year.

        Day of year must be positive; high values select that year's final day.

        Parameters
        ----------
        year : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        doy : integer or one-dimensional integer collection
            Calendar component. Missing column elements propagate to NaT.
        size : integer, optional
            Required when all components are scalars. With any collection,
            scalars broadcast and all collections must have the same length.
        tz : datetime.tzinfo, str or None, default None
            Optional timezone attached to the resulting local midnights.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us. Capacity errors never change the unit.
        name : hashable, optional
            Result name, otherwise inherited from a source column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy for a repeated regional midnight.
        nonexistent : str or timedelta, default 'raise'
            Policy for a missing regional midnight.

        Returns
        -------
        Pddt
            Native calendar results, including representable zero or negative years.
        """
        try:
            return _calendar_factory(cls, (year, doy), "doy", size, tz, unit,
                name, ambiguous, nonexistent, "Pddt.fromdayofyear")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromdayofyear", "arguments", None)

    @classmethod
    def fromisoformat(
        cls,
        dtstr: _IsoInput,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Build from complete ISO text, without ordinary-text fallback.

        Parameters
        ----------
        dtstr : str or one-dimensional text collection
            Strict ISO calendar, compact, week or day-of-year dates. A single
            date/time separator character is accepted. Real nanoseconds and
            numeric timezone offsets are preserved. Explicit dates must be valid.
        size : integer, optional
            Required for a scalar and omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Optional common target. Naive fields are localized in this zone;
            aware values retain their instant and convert to it. None preserves
            a common source zone and rejects incompatible mixed sources.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution. Without a unit, text uses us for up to six fractional digits
            and ns for seven through nine, even if the additional digits are zero.
            An explicit unit must preserve all source precision.
        name : hashable, optional
            Name of the resulting date column.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy when naive fields fall in a repeated local time.
        nonexistent : str or timedelta, default 'raise'
            Missing-local-time policy when naive fields are attached to tz.

        Returns
        -------
        Pddt
            ISO dates of this class, retaining order and date-missing positions.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.fromisoformat("2024-002", size=1).day.tolist()
        [2]
        >>> Pddt.fromisoformat("2024-01-02x12:30.5", size=1).microsecond.tolist()
        [500000]
        >>> Pddt.fromisoformat(["2024-01-02T12:30+08:00", "2024-01-02T04:30Z"], tz="UTC").hour.tolist()
        [4, 4]
        """
        try:
            return _from_dates(cls, dtstr, size, tz, unit, name, ambiguous,
                nonexistent, "iso", "Pddt.fromisoformat")
        except Exception as error:
            _raise_argument_context(error, "Pddt.fromisoformat", "arguments", None)

    @classmethod
    def combine(
        cls,
        date: _CombineDate=None,
        time: _CombineTime=None,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Combine date fields with clocks, preserving real clock precision.

        Parameters
        ----------
        date : date-like scalar or one-dimensional collection, optional
            Source of year, month and day. A scalar None uses local today;
            missing collection elements remain NaT. Source timezone is ignored.
        time : time-like scalar or one-dimensional collection, optional
            Source of clock fields and timezone. None means midnight. Datetime
            and Timestamp supply their clocks, including nanoseconds. Native
            Polars Time columns are supported here; source fold is not a policy.
        size : integer, optional
            Required if both components are scalars. Otherwise scalar components
            broadcast, collections must be equal length, and size is omitted.
        tz : datetime.tzinfo, str or None, default None
            Replace the time source zone while preserving clock fields. None
            keeps that source zone. The date source zone is never inherited.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us or ns for actual submicrosecond data.
            Explicit units must preserve the complete combined result.
        name : hashable, optional
            Result name, otherwise inherited from the first named source.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate selection for repeated local clocks, independent of fold.
        nonexistent : str or timedelta, default 'raise'
            Missing-local-time policy for the newly combined date and clock.

        Returns
        -------
        Pddt
            One combined date column with original row order and missing values.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.combine(["2024-01-02", "2024-01-03"], "12:30").hour.tolist()
        [12, 12]
        """
        try:
            selected = _unit(unit, optional=True)
            count = None if size is None else _size(size, "Pddt.combine")
            policy = _policies(ambiguous, nonexistent)
            target = None if tz is None else _timezone(tz, "tz")
            if _plain_part(date) and _plain_part(time):
                packed, selected, zone = _pddt_combine_inputs(
                    date, time, policy, _timezone, _local_timezone, count, selected, target
                )
                return _new_factory_index(cls, packed, selected, zone, name)
            dates, date_name = _combine_part(date, False)
            clocks, time_name = _combine_part(time, True)
            packed, selected, zone = _pddt_combine(dates, clocks, policy,
                _local_timezone, count, selected, target)
            if name is None:
                name = date_name if date_name is not None else time_name
            return _new_factory_index(cls, packed, selected, zone, name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.combine", "arguments", None)

    @classmethod
    def strptime(
        cls,
        dtstr: _IsoInput,
        fmt: str,
        *,
        size: SupportsIndex | None=None,
        tz: _dt.tzinfo | str | None=None,
        unit: str | None=None,
        name: Hashable | None=None,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Read dates from a format using current Configs words and native fields.

        Parameters
        ----------
        dtstr : str or one-dimensional text collection
            Text to match completely. Missing date values propagate to NaT.
        fmt : str
            Date/time directives, literals and whitespace. Numeric dates and
            week calendars are read directly. Missing fields use 1900-01-01
            and zero clock fields. Names use the effective Configs word rules.
        size : integer, optional
            Required for a scalar; omitted for a collection.
        tz : datetime.tzinfo, str or None, default None
            Optional common target. Naive fields are localized in this zone;
            aware values retain their instant and convert to it. None preserves
            a common source zone and rejects incompatible mixed sources.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Output resolution, default us or ns for an actual nanosecond tail.
            Fractional digits are read fully and truncated to this resolution
            only after the timezone and complete date have been interpreted.
        name : hashable, optional
            Name of the result, otherwise inherited from a source column.
        cfg : Configs or None, default None
            Current month, weekday, AM/PM and explicitly registered timezone
            names. None uses the library's default words. No local-zone guess.
        ambiguous : bool, str, or one-dimensional bool sequence, default 'raise'
            Candidate policy for a repeated local regional time.
        nonexistent : str or timedelta, default 'raise'
            Missing-local-time policy for the parsed regional fields.

        Returns
        -------
        Pddt
            Formatted dates with original order, precision and missing positions.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.strptime("2024-05-07", "%Y-%m-%d", size=1).day.tolist()
        [7]
        >>> Pddt.strptime("1970-01-01 00:00:00.123456789", "%Y-%m-%d %H:%M:%S.%f", size=1, unit="us").asi8.tolist()
        [123456]
        >>> Pddt.strptime(["2024-01-02 12:00+0800", "2024-01-02 12:00+0900"], "%Y-%m-%d %H:%M%z", tz="UTC").hour.tolist()
        [4, 3]
        """
        try:
            selected = _unit(unit, optional=True)
            count = None if size is None else _size(size, "Pddt.strptime")
            policy = _policies(ambiguous, nonexistent)
            target = None if tz is None else _timezone(tz, "tz")
            compiled = _prepare_format(fmt)
            known = issubclass(type(dtstr), (list, tuple, dict, set, frozenset, np.ndarray,
                pd.Series, pd.Index, pd.api.extensions.ExtensionArray))
            pl = loaded_polars()
            if pl is not None:
                known = known or issubclass(type(dtstr), (pl.Series, pl.DataFrame, pl.LazyFrame))
            source_name = None
            if known:
                values, _, source_name, _, _ = _outer(dtstr, "dtstr")
                if issubclass(type(values), (np.ndarray, pd.api.extensions.ExtensionArray)) and values.dtype.kind not in ("O", "U"):
                    raise _own_error(TypeError("requires text values for the supplied format"), "dtstr", dtstr)
            else:
                values = dtstr
            packed, selected, zone = _pddt_strptime(values, compiled, policy, cfg,
                count, known, selected, target=target)
            return _finish_ticks(cls, _date_ticks(packed, selected),
                zone=zone, name=source_name if name is None else name)
        except Exception as error:
            _raise_argument_context(error, "Pddt.strptime", "arguments", None)


    @classmethod
    def date_range(
        cls,
        start: _DateValue=None,
        *,
        end: _DateValue=None,
        periods: SupportsIndex | None=None,
        freq: object=None,
        tz: _dt.tzinfo | str | None=None,
        normalize: _Boolean=False,
        inclusive: Literal['both', 'left', 'right', 'neither']='both',
        unit: str | None=None,
        name: Hashable | None=None,
        default: _DateValue=None,
        yearfirst: _Boolean | None=None,
        dayfirst: _Boolean | None=None,
        isoformat: _Boolean=True,
        strict: _Boolean=False,
        cfg: Configs | None=None,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> Self:
        """Generate dates at a fixed duration or calendar frequency.

        Parameters
        ----------
        start, end : date-like scalar, optional
            Range endpoints. Text uses Configs and the shared parser. Bare
            numbers are ticks at unit, or nanoseconds when unit is omitted.
        periods : integer, optional
            Nonnegative requested number of dates. Omit when both endpoints
            and a frequency are given.
        freq : str, timedelta or pandas DateOffset, optional
            Calendar or elapsed-time step. Defaults to one calendar day unless
            start, end and periods are all supplied; that form is evenly spaced.
        tz : tzinfo or str, optional
            Target timezone; naive endpoints are interpreted in that timezone.
        normalize : bool, default False
            Set local endpoint clock fields to midnight before generation.
        inclusive : {'both', 'left', 'right', 'neither'}, default 'both'
            Keep both endpoints, only start (left), only end (right), or neither.
        unit : {'s', 'ms', 'us', 'ns'}, optional
            Storage resolution. Endpoints and frequency must fit without loss.
        name : hashable, optional
            Name of the resulting index.
        default, yearfirst, dayfirst, isoformat, strict, cfg : optional
            The same text parsing settings as Pddt construction.
        ambiguous, nonexistent : policy, default 'raise'
            Regional local-time policies. A boolean collection corresponds to
            the full generated sequence before inclusive endpoints are removed.

        Returns
        -------
        Pddt
            The generated date index at the requested resolution.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt.date_range("2024-01-01", periods=3).day.tolist()
        [1, 2, 3]
        """
        try:
            entry = "Pddt.date_range"
            unit = _unit(unit, optional=True)
            if periods is not None:
                if type(periods) is not int or not 0 <= periods < 2**63:
                    periods = _integer_arg(periods, entry, "periods")
                if periods < 0:
                    raise _own_error(ValueError("must be nonnegative"), "periods", periods)
            normalize = _boolean(normalize, entry, "normalize")
            isoformat = _boolean(isoformat, entry, "isoformat")
            strict = _boolean(strict, entry, "strict")
            yearfirst = None if yearfirst is None else _boolean(yearfirst, entry, "yearfirst")
            dayfirst = None if dayfirst is None else _boolean(dayfirst, entry, "dayfirst")
            if cfg is not None and not issubclass(type(cfg), Configs):
                raise _own_error(TypeError("must be Configs or None"), "cfg", cfg)
            policy = _policies(ambiguous, nonexistent)
            target = None if tz is None else _timezone(tz, "tz")
            if freq is None and (start is None or end is None or periods is None):
                freq = "D"
            plan, metadata, delegate = _range_frequency(freq)
            month_end_proved = False
            if delegate:
                if sum(x is not None for x in (start, end, periods)) != 2:
                    raise _own_error(ValueError("exactly two of start, end and periods are required with a frequency"))
                inputs = _pddt_range_endpoints(start, end, policy, unit, target,
                    normalize, default, yearfirst, dayfirst, isoformat, strict, cfg)
                # The mature executor receives already-decoded local coordinates.
                # Regional candidate choice remains in the shared Rust finalizer.
                start_tick, end_tick, carrier_unit = inputs.carrier()
                start_value = None if start_tick is None else pd.Timestamp(np.datetime64(start_tick, carrier_unit))
                end_value = None if end_tick is None else pd.Timestamp(np.datetime64(end_tick, carrier_unit))
                generation_unit,minimum_unit=_range_mature_units(metadata,inputs.unit,carrier_unit)
                try:
                    external = pd.date_range(start=start_value, end=end_value,  # pyright: ignore[reportCallIssue] -- TY004; see tests/typing/pyright_exceptions.json.
                        periods=periods, freq=metadata, unit=generation_unit, inclusive="both")
                except Exception as error:
                    raise _external_error(error)
                packed, selected, zone, left, right = _pddt_range_external(inputs,
                    _snapshot_ticks(external.asi8), external.unit, policy, inclusive,
                    unit or minimum_unit, unit is None and minimum_unit is not None)
            else:
                packed, selected, zone, left, right, month_end_proved = _pddt_range(start, end, periods,
                    plan, policy, unit, target, inclusive, normalize, default,
                    yearfirst, dayfirst, isoformat, strict, cfg)
            values = _date_ticks(packed, selected)
            if left or right:
                values = values[left:len(values)-right]
            if (cls is Pddt and type(zone) is timezone and not delegate
                    and start is not None and end is None and periods is not None
                    and _fixed_metadata_matches(values, metadata, freq, plan, selected)):
                return _finish_ticks(cls, values, zone=zone, name=name, freq=metadata, frequency="generated")
            if cls is Pddt and zone is None:
                if metadata is None:
                    return _finish_ticks(cls, values, name=name)
                if not delegate and start is not None and end is None and periods is not None:
                    prepared = _range_prepared_array(
                        values, metadata, freq, plan, selected,
                        normalize=normalize, trimmed=bool(left or right),
                        month_end_buffer=packed if month_end_proved else None,
                    )
                    if prepared is not None:
                        try:
                            return cast("Self", pd.DatetimeIndex.__new__(cls, prepared, name=name, copy=False))
                        except Exception as error:
                            raise _external_error(error)
            array = _date_array(values, zone)
            validated_freq = _range_attach_frequency(array, metadata, generated=True)
            if cls is Pddt and _ARRAY_HAS_FREQ and validated_freq is not None:
                # The same DatetimeArray holds the frequency validated above.
                try:
                    return cast("Self", pd.DatetimeIndex.__new__(cls, array, name=name, copy=False))
                except Exception as error:
                    raise _external_error(error)
            return cast("Self", _finish(cls, array, name=name, freq=validated_freq))
        except Exception as error:
            _raise_argument_context(error, "Pddt.date_range", "arguments", None)


    @property
    def pddt(self) -> _PddtNamespace[Self]:
        """Access date-field operations on this Pddt.

        Use index.pddt.replace to set date and clock fields. Direct
        index.replace, when pandas provides it, uses pandas' whole-value
        replacement rules.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> dates = Pddt(["2024-02-29"])
        >>> dates.pddt.replace(day=15).day.tolist()
        [15]
        """
        return _PddtNamespace(self)

    def to_datetime(
        self,
        year: _OptionalField=None,
        month: _OptionalField=None,
        day: _OptionalField=None,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
    ) -> Self:
        """Select date and clock fields, fitting a legal day intent to month end.

        Parameters
        ----------
        year, month, day, hour, minute, second, microsecond, nanosecond : integer or equal-length integer collection, optional
            None preserves that field. Field ranges match replace. Only a legal
            day intent is adjusted to its target month's last day; invalid
            numbers such as month=13 or hour=25 are rejected. Regional dates
            use the automatic calendar rule and must remain in the target day.

        Returns
        -------
        Pddt
            Selected dates with original unit, name and missing positions.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-31"]).to_datetime(month=2).day.tolist()
        [29]
        """
        try:
            return _fields(self, (year,month,day,hour,minute,second,microsecond,nanosecond), "Pddt.to_datetime")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_datetime", "arguments", None)

    def to_date(self, year: _OptionalField=None, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select calendar fields while keeping the clock and subsecond tail when that local time exists.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Parameters
        ----------
        year, month, day : integer or equal-length integer collection, optional
            None retains the original field. Month is 1–12 and day is 1–31;
            a legal day intent is fitted to the destination month's last day.

        Returns
        -------
        Pddt
            New dates, or the original object if no value changes.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-31 12:00"]).to_date(month=2).day.tolist()
        [29]
        """
        try:
            return _fields(self, (year,month,day,None,None,None,None,None), "Pddt.to_date")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_date", "arguments", None)

    def to_time(
        self,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
    ) -> Self:
        """Select clock fields while retaining each calendar date.

        Parameters
        ----------
        hour, minute, second, microsecond, nanosecond : integer or equal-length integer collection, optional
            None retains the field. Ranges are 0–23, 0–59, 0–59, 0–999999
            and 0–999. Replacing microsecond clears an omitted nanosecond tail.

        Returns
        -------
        Pddt
            Dates with selected clocks at the existing storage resolution.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-01"]).to_time(hour=9).hour.tolist()
        [9]
        """
        try:
            return _fields(self, (None,None,None,hour,minute,second,microsecond,nanosecond), "Pddt.to_time")
        except Exception as error:
            _raise_argument_context(error, "Pddt.to_time", "arguments", None)

    def add(
        self,
        years: _IntegerArgument=0,
        quarters: _IntegerArgument=0,
        months: _IntegerArgument=0,
        weeks: _IntegerArgument=0,
        days: _IntegerArgument=0,
        hours: _IntegerArgument=0,
        minutes: _IntegerArgument=0,
        seconds: _IntegerArgument=0,
        milliseconds: _IntegerArgument=0,
        microseconds: _IntegerArgument=0,
        nanoseconds: _IntegerArgument=0,
    ) -> Self:
        """Add calendar and clock increments in one operation.

        Parameters
        ----------
        years, quarters, months, weeks, days, hours, minutes, seconds, milliseconds, microseconds, nanoseconds : integer or equal-length integer collection, default 0
            Calendar months are combined before selecting the destination month;
            the original day is fitted once, then days and clocks are applied.
            Negative increments are supported. Floats, booleans and missing
            increments are rejected. A day is a calendar move, not UTC 24 hours.

        Returns
        -------
        Pddt
            Dates with the same unit, name and NaT positions. A finer result
            requires an explicit as_unit conversion before this operation.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-31"]).add(months=1).day.tolist()
        [29]
        """
        try:
            return _incremented(self, (years,quarters,months,weeks,days,hours,minutes,seconds,milliseconds,microseconds,nanoseconds), "Pddt.add", False)
        except Exception as error:
            _raise_argument_context(error, "Pddt.add", "arguments", None)

    def sub(
        self,
        years: _IntegerArgument=0,
        quarters: _IntegerArgument=0,
        months: _IntegerArgument=0,
        weeks: _IntegerArgument=0,
        days: _IntegerArgument=0,
        hours: _IntegerArgument=0,
        minutes: _IntegerArgument=0,
        seconds: _IntegerArgument=0,
        milliseconds: _IntegerArgument=0,
        microseconds: _IntegerArgument=0,
        nanoseconds: _IntegerArgument=0,
    ) -> Self:
        """Subtract calendar and clock increments in one operation.

        Parameters
        ----------
        years, quarters, months, weeks, days, hours, minutes, seconds, milliseconds, microseconds, nanoseconds : integer or equal-length integer collection, default 0
            Calendar months are combined before selecting the destination month;
            the original day is fitted once, then days and clocks are applied.
            Negative increments are supported. Floats, booleans and missing
            increments are rejected. A day is a calendar move, not UTC 24 hours.

        Returns
        -------
        Pddt
            Dates with the same unit, name and NaT positions. A finer result
            requires an explicit as_unit conversion before this operation.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-31"]).sub(months=1).day.tolist()
        [31]
        """
        try:
            return _incremented(self, (years,quarters,months,weeks,days,hours,minutes,seconds,milliseconds,microseconds,nanoseconds), "Pddt.sub", True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.sub", "arguments", None)

    def to_year(self, offset: _IntegerArgument, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Move by calendar year periods and apply the optional field choice.

        Parameters
        ----------
        offset : integer or equal-length integer collection
            Positive moves forward, negative backward; zero selects this period.
        month : integer or equal-length collection or stored month name, optional
            Month 1–12; None preserves the month.
        day : integer or equal-length integer collection, optional
            Day intent 1–31, fitted to the destination month's last day.

        Returns
        -------
        Pddt
            Dates at the original unit, name, and missing positions; the local
            clock is kept when it exists on the target day, and adjusts across a
            regional DST gap in the direction of the move (forward when moving
            later, backward when moving earlier).
        """
        return _moved(self, 'year', offset, month, day, 'Pddt.to_year')

    def to_quarter(self, offset: _IntegerArgument, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Move by calendar quarter periods and apply the optional field choice.

        Parameters
        ----------
        offset : integer or equal-length integer collection
            Positive moves forward, negative backward; zero selects this period.
        month : integer or equal-length collection, optional
            Position 1–3 within a quarter; None preserves the position.
        day : integer or equal-length integer collection, optional
            Day intent 1–31, fitted to the destination month's last day.

        Returns
        -------
        Pddt
            Dates at the original unit, name, and missing positions; the local
            clock is kept when it exists on the target day, and adjusts across a
            regional DST gap in the direction of the move (forward when moving
            later, backward when moving earlier).
        """
        return _moved(self, 'quarter', offset, month, day, 'Pddt.to_quarter')

    def to_month(self, offset: _IntegerArgument, day: _OptionalField=None) -> Self:
        """Move by calendar month periods and apply the optional field choice.

        Parameters
        ----------
        offset : integer or equal-length integer collection
            Positive moves forward, negative backward; zero selects this period.
        day : integer or equal-length integer collection, optional
            Day intent 1–31, fitted to the destination month's last day.

        Returns
        -------
        Pddt
            Dates at the original unit, name, and missing positions; the local
            clock is kept when it exists on the target day, and adjusts across a
            regional DST gap in the direction of the move (forward when moving
            later, backward when moving earlier).
        """
        return _moved(self, 'month', offset, None, day, 'Pddt.to_month')

    def to_weekday(self, offset: _IntegerArgument, weekday: _StoredSelection=None) -> Self:
        """Move by whole calendar weeks and optionally choose a weekday, keeping the time of day when it exists.

        Parameters
        ----------
        offset : integer or equal-length integer collection
            Positive moves forward, negative backward; zero selects the current week.
        weekday : integer, stored weekday name or equal-length collection, optional
            Monday is 0 and Sunday is 6. None preserves each original weekday.

        Returns
        -------
        Pddt
            Dates at the original unit, name, and missing positions; the local
            clock is kept when it exists on the target day, and adjusts across a
            regional DST gap in the direction of the move (forward when moving
            later, backward when moving earlier).
        """
        return _moved(self, 'weekday', offset, weekday, None, 'Pddt.to_weekday')

    def to_day(self, offset: _IntegerArgument) -> Self:
        """Move by whole calendar days, keeping the time of day when it exists.

        Parameters
        ----------
        offset : integer or equal-length integer collection
            Positive moves forward, negative backward; zero keeps the same day.

        Returns
        -------
        Pddt
            Dates at the original unit, name, and missing positions; the local
            clock is kept when it exists on the target day, and adjusts across a
            regional DST gap in the direction of the move (forward when moving
            later, backward when moving earlier).
        """
        return _moved(self, 'day', offset, None, None, 'Pddt.to_day')

    def to_curr_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar year.

        Parameters
        ----------
        month : integer or equal-length collection or stored name, optional
            Month 1–12, or None to keep the month.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'year', 0, month, day, 'Pddt.to_curr_year')

    def to_prev_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar year.

        Parameters
        ----------
        month : integer or equal-length collection or stored name, optional
            Month 1–12, or None to keep the month.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'year', -1, month, day, 'Pddt.to_prev_year')

    def to_next_year(self, month: _StoredSelection=None, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar year.

        Parameters
        ----------
        month : integer or equal-length collection or stored name, optional
            Month 1–12, or None to keep the month.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'year', 1, month, day, 'Pddt.to_next_year')

    def to_curr_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar quarter.

        Parameters
        ----------
        month : integer or equal-length collection, optional
            Quarter position 1–3, or None to keep the position.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'quarter', 0, month, day, 'Pddt.to_curr_quarter')

    def to_prev_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar quarter.

        Parameters
        ----------
        month : integer or equal-length collection, optional
            Quarter position 1–3, or None to keep the position.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'quarter', -1, month, day, 'Pddt.to_prev_quarter')

    def to_next_quarter(self, month: _OptionalField=None, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar quarter.

        Parameters
        ----------
        month : integer or equal-length collection, optional
            Quarter position 1–3, or None to keep the position.
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'quarter', 1, month, day, 'Pddt.to_next_quarter')

    def to_curr_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the current calendar month.

        Parameters
        ----------
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'month', 0, None, day, 'Pddt.to_curr_month')

    def to_prev_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the previous calendar month.

        Parameters
        ----------
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'month', -1, None, day, 'Pddt.to_prev_month')

    def to_next_month(self, day: _OptionalField=None) -> Self:
        """Select fields in the next calendar month.

        Parameters
        ----------
        day : integer or equal-length integer collection, optional
            Legal day intent 1–31, fitted to the destination month end.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-and-fields
        """
        return _moved(self, 'month', 1, None, day, 'Pddt.to_next_month')

    def to_curr_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the current calendar week and keep the time of day when it exists.

        Parameters
        ----------
        weekday : integer, stored name or equal-length collection, optional
            Monday is 0; Sunday is 6. None retains the original weekday.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'weekday', 0, weekday, None, 'Pddt.to_curr_weekday')

    def to_prev_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the previous calendar week and keep the time of day when it exists.

        Parameters
        ----------
        weekday : integer, stored name or equal-length collection, optional
            Monday is 0; Sunday is 6. None retains the original weekday.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'weekday', -1, weekday, None, 'Pddt.to_prev_weekday')

    def to_next_weekday(self, weekday: _StoredSelection=None) -> Self:
        """Select a weekday in the next calendar week and keep the time of day when it exists.

        Parameters
        ----------
        weekday : integer, stored name or equal-length collection, optional
            Monday is 0; Sunday is 6. None retains the original weekday.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, name, and NaT positions;
            the local clock is kept when it exists on the target day, and
            adjusts across a regional DST gap in the direction of the move
            (forward when moving later, backward when moving earlier).
        """
        return _moved(self, 'weekday', 1, weekday, None, 'Pddt.to_next_weekday')

    def to_monday(self) -> Self:
        """Move to Monday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 0, None, 'Pddt.to_monday')

    def to_tuesday(self) -> Self:
        """Move to Tuesday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 1, None, 'Pddt.to_tuesday')

    def to_wednesday(self) -> Self:
        """Move to Wednesday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 2, None, 'Pddt.to_wednesday')

    def to_thursday(self) -> Self:
        """Move to Thursday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 3, None, 'Pddt.to_thursday')

    def to_friday(self) -> Self:
        """Move to Friday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 4, None, 'Pddt.to_friday')

    def to_saturday(self) -> Self:
        """Move to Saturday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 5, None, 'Pddt.to_saturday')

    def to_sunday(self) -> Self:
        """Move to Sunday of the current calendar week, keeping the time of day when it exists on the target day.

        When a regional DST gap skips the source time of day on the target day,
        the clock adjusts across the gap in the direction of the move (forward
        when moving later, backward when moving earlier).

        Returns
        -------
        Pddt
            Selected weekday dates with original resolution and missing values.
        """
        return _moved(self, 'weekday', 0, 6, None, 'Pddt.to_sunday')

    def to_yesterday(self) -> Self:
        """Move one calendar day backward, keeping the clock when it exists on the target day.

        When a regional DST gap skips the source time of day on the previous
        day, the clock adjusts backward across the gap.

        Returns
        -------
        Pddt
            New dates with original resolution, name and missing positions.
        """
        return _moved(self, 'day', -1, None, None, 'Pddt.to_yesterday')

    def to_tomorrow(self) -> Self:
        """Move one calendar day forward, keeping the clock when it exists on the target day.

        When a regional DST gap skips the source time of day on the next day,
        the clock adjusts forward across the gap.

        Returns
        -------
        Pddt
            New dates with original resolution, name and missing positions.
        """
        return _moved(self, 'day', 1, None, None, 'Pddt.to_tomorrow')


    @overload
    def __add__(self, other: _dt.timedelta | np.timedelta64 | Delta) -> Self:
        """Add a fixed elapsed duration or a calendar Delta, returning a Pddt.

        Parameters
        ----------
        other : datetime.timedelta, numpy.timedelta64, or Delta
            Fixed durations shift actual instants; Delta applies calendar and
            clock adjustments.

        Returns
        -------
        Pddt
            Adjusted dates at this index's resolution, preserving name and NaT
            positions.
        """
        ...

    @overload
    def __add__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a duration collection, pandas DateOffset, or other operand.

        Parameters
        ----------
        other : object
            Supported pandas Timedelta or equal-length duration collection, or
            an operand handled by pandas.DatetimeIndex (such as pandas
            DateOffset). pandas Series and DataFrame return NotImplemented
            directly for pandas dispatch; other unsupported operands delegate to
            pandas.DatetimeIndex and raise pandas' TypeError.

        Returns
        -------
        Pddt, pandas.DatetimeIndex, or NotImplemented
            Pddt at this index's fixed unit for rsTimes-handled adjustments,
            pandas' actual result type and unit (such as a plain
            pandas.DatetimeIndex at a different unit for DateOffset) when
            delegated to pandas.DatetimeIndex, or NotImplemented for pandas
            Series/DataFrame dispatch.
        """
        ...

    def __add__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a fixed elapsed duration, calendar Delta, or pandas-delegated operand.

        Parameters
        ----------
        other : timedelta, pandas Timedelta, numpy.timedelta64, Delta, DateOffset, or equal-length temporal collection
            Fixed durations move actual instants and require exact precision at
            this index's fixed unit (raising ValueError for finer durations).
            Delta applies calendar fields; Delta collections contain one Delta
            per date, without missing increments. pandas Series and DataFrame
            return NotImplemented directly for host dispatch. Other operands
            (including pandas DateOffset) delegate to pandas.DatetimeIndex,
            returning pandas' own result type and unit or raising pandas'
            TypeError for unsupported types.

        Returns
        -------
        Pddt, pandas.DatetimeIndex, or NotImplemented
            Pddt at this index's fixed unit (preserving name and NaT positions)
            for rsTimes-handled adjustments, pandas' actual result type and unit
            when delegated to pandas.DatetimeIndex (for example, DateOffset may
            return a plain pandas.DatetimeIndex at a different resolution), or
            NotImplemented for pandas Series/DataFrame dispatch.
        """
        try:
            return _binary(self, other)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__add__", "other", other)

    @overload
    def __radd__(self, other: _dt.timedelta | np.timedelta64 | Delta) -> Self:
        """Add a duration or Delta on the left, returning a Pddt.

        Parameters
        ----------
        other : datetime.timedelta, numpy.timedelta64, or Delta
            The elapsed duration or calendar increment to apply.

        Returns
        -------
        Pddt
            Adjusted dates at the original storage resolution.
        """
        ...

    @overload
    def __radd__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a left-hand duration collection, DateOffset, or other operand.

        Parameters
        ----------
        other : object
            Supported duration collection or pandas-delegated operand such as
            DateOffset. pandas Series and DataFrame return NotImplemented
            directly; other unsupported operands delegate to
            pandas.DatetimeIndex and raise pandas' TypeError.

        Returns
        -------
        Pddt, pandas.DatetimeIndex, or NotImplemented
            Pddt at this index's fixed unit for rsTimes-handled adjustments,
            pandas' actual result type and unit when delegated to
            pandas.DatetimeIndex, or NotImplemented for pandas Series/DataFrame.
        """
        ...

    def __radd__(self, other: object) -> Self | pd.DatetimeIndex | NotImplementedType:
        """Add a duration, Delta, or pandas-delegated operand on the left.

        Parameters
        ----------
        other : timedelta, pandas Timedelta, numpy.timedelta64, Delta, DateOffset, or equal-length temporal collection
            Fixed durations and Delta follow rsTimes' fixed-unit semantics
            (rejecting finer durations with ValueError). pandas Series and
            DataFrame return NotImplemented directly. Other operands (including
            pandas DateOffset) delegate to pandas.DatetimeIndex, returning
            pandas' actual result type and unit or raising pandas' TypeError.

        Returns
        -------
        Pddt, pandas.DatetimeIndex, or NotImplemented
            Pddt at this index's fixed unit for rsTimes-handled adjustments,
            pandas' actual result type and unit when delegated to
            pandas.DatetimeIndex, or NotImplemented for pandas Series/DataFrame.
        """
        try:
            return _binary(self, other, reflected=True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__radd__", "other", other)

    @overload
    def __sub__(self, other: _dt.timedelta | np.timedelta64 | Delta) -> Self:
        """Subtract a fixed elapsed duration or calendar Delta, returning a Pddt.

        Parameters
        ----------
        other : datetime.timedelta, numpy.timedelta64, or Delta
            Durations shift actual instants backward; Delta reverses its
            relative calendar and clock increments.

        Returns
        -------
        Pddt
            Adjusted dates retaining this index's resolution, name, and NaT
            positions.
        """
        ...

    @overload
    def __sub__(self, other: _dt.date | np.datetime64 | pd.DatetimeIndex) -> pd.TimedeltaIndex:
        """Subtract matching date values, returning a pandas TimedeltaIndex.

        Parameters
        ----------
        other : datetime.date, numpy.datetime64, or pandas.DatetimeIndex
            Date scalar or equal-length index. Aware and naive valid dates
            cannot be mixed.

        Returns
        -------
        pandas.TimedeltaIndex
            Elapsed differences at the finer source date resolution, without
            discarding a nonzero tail.
        """
        ...

    @overload
    def __sub__(self, other: object) -> Self | pd.DatetimeIndex | pd.TimedeltaIndex | NotImplementedType:
        """Subtract a temporal collection, DateOffset, or other operand.

        Parameters
        ----------
        other : object
            Supported duration/date collection or pandas-delegated operand such
            as DateOffset. Date strings are not parsed here. pandas Series and
            DataFrame return NotImplemented directly; other unsupported
            operands delegate to pandas.DatetimeIndex and raise pandas'
            TypeError.

        Returns
        -------
        Pddt, pandas.DatetimeIndex, pandas.TimedeltaIndex, or NotImplemented
            Pddt at this index's fixed unit for rsTimes duration/Delta
            adjustments, pandas.TimedeltaIndex for date differences, pandas'
            actual result type and unit when delegated to pandas.DatetimeIndex
            (such as DateOffset), or NotImplemented for pandas Series/DataFrame.
        """
        ...

    def __sub__(self, other: object) -> Self | pd.TimedeltaIndex | pd.DatetimeIndex | NotImplementedType:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY013; see tests/typing/pyright_exceptions.json.
        """Subtract a duration, calendar Delta, matching date values, or pandas-delegated operand.

        Parameters
        ----------
        other : timedelta, pandas Timedelta, numpy.timedelta64, Delta, DateOffset, date-like scalar, or equal-length temporal collection
            Durations move actual instants and require exact precision at this
            index's fixed unit (raising ValueError for finer durations); Delta
            reverses relative increments. Date values produce elapsed
            differences; aware and naive valid dates cannot be mixed, and date
            strings are not parsed here. pandas Series and DataFrame return
            NotImplemented directly. Other operands (including pandas
            DateOffset) delegate to pandas.DatetimeIndex, returning pandas'
            actual result type and unit or raising pandas' TypeError.

        Returns
        -------
        Pddt, pandas.TimedeltaIndex, pandas.DatetimeIndex, or NotImplemented
            rsTimes duration/Delta adjustments return Pddt at this index's
            fixed unit. Date differences return a pandas.TimedeltaIndex at the
            finer source date resolution without discarding a nonzero tail.
            pandas-delegated operands (such as DateOffset) return pandas'
            actual result type and unit, and pandas Series/DataFrame return
            NotImplemented.
        """
        try:
            return _binary(self, other, subtract=True)
        except Exception as error:
            _raise_argument_context(error, "Pddt.__sub__", "other", other)

    def to_first_of(self, unit: str) -> Self:
        """Select a period's first day.

        Parameters
        ----------
        unit : str
            Y, Q, M, W or a saved month name. The clock is kept when it exists
            on the target day (adjusting across a regional DST gap if needed).
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, timezone and name.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_FIRST, False, 'Pddt.to_first_of')

    def is_first_of(self, unit: str) -> pd.Index:
        """Test for a period's first day.

        Parameters
        ----------
        unit : str
            Y, Q, M, W or a saved month name. Tests the calendar date only;
            the clock is ignored. Unknown or empty names raise ValueError.

        Returns
        -------
        pandas.Index
            Boolean results; original NaT positions are False.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_FIRST, True, 'Pddt.is_first_of')

    def to_last_of(self, unit: str) -> Self:
        """Select a period's last day.

        Parameters
        ----------
        unit : str
            Y, Q, M, W or a saved month name. The clock is kept when it exists
            on the target day (adjusting across a regional DST gap if needed).
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, timezone and name.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_LAST, False, 'Pddt.to_last_of')

    def is_last_of(self, unit: str) -> pd.Index:
        """Test for a period's last day.

        Parameters
        ----------
        unit : str
            Y, Q, M, W or a saved month name. Tests the calendar date only;
            the clock is ignored. Unknown or empty names raise ValueError.

        Returns
        -------
        pandas.Index
            Boolean results; original NaT positions are False.
        """
        return _period(self, unit, _op.BOUNDARY_LAST, True, 'Pddt.is_last_of')

    def to_start_of(self, unit: str) -> Self:
        """Select a period's start representable instant.

        Parameters
        ----------
        unit : str
            Y, Q, M, W, D, h, m/min, s, ms, us, ns or a saved month/weekday name.
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, timezone and name.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_START, False, 'Pddt.to_start_of')

    def is_start_of(self, unit: str) -> pd.Index:
        """Test for a period's start representable instant.

        Parameters
        ----------
        unit : str
            Y, Q, M, W, D, h, m/min, s, ms, us, ns or a saved month/weekday name.
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        pandas.Index
            Boolean results; original NaT positions are False.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_START, True, 'Pddt.is_start_of')

    def to_end_of(self, unit: str) -> Self:
        """Select a period's end representable instant.

        Parameters
        ----------
        unit : str
            Y, Q, M, W, D, h, m/min, s, ms, us, ns or a saved month/weekday name.
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        Pddt
            Selected dates at the original resolution, timezone and name.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-month-boundaries
        """
        return _period(self, unit, _op.BOUNDARY_END, False, 'Pddt.to_end_of')

    def is_end_of(self, unit: str) -> pd.Index:
        """Test for a period's end representable instant.

        Parameters
        ----------
        unit : str
            Y, Q, M, W, D, h, m/min, s, ms, us, ns or a saved month/weekday name.
            Unknown or empty names raise ValueError. Regional boundaries stay
            inside the selected period; a wholly missing period is invalid.

        Returns
        -------
        pandas.Index
            Boolean results; original NaT positions are False.
        """
        return _period(self, unit, _op.BOUNDARY_END, True, 'Pddt.is_end_of')


    def normalize(self) -> Self:
        """Select the first valid representable local instant of each day.

        Returns
        -------
        Pddt
            Normalized dates in the same day, unit and timezone; NaT remains NaT.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-02 12:30"]).normalize().hour.tolist()
        [0]
        """
        return _period(self, 'D', _op.BOUNDARY_START, False, 'Pddt.normalize', error_parameter="arguments")

    def fsp(self, precision: SupportsIndex) -> Self:
        """Truncate fractional second digits without rounding or changing unit.

        Parameters
        ----------
        precision : integer
            Nonnegative number of decimal places, up to nine. Larger values
            retain existing precision. Booleans, floats and collections fail.

        Returns
        -------
        Pddt
            Dates with trimmed fractional digits, or the unchanged original.
            Exact standard ZoneInfo time zones stay whole-second invariant and
            support wide years beyond 1..9999.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-01 00:00:00.123456789"]).fsp(3)[0].microsecond
        123000
        """
        try:
            precision=_integer_arg(precision,"Pddt.fsp","precision")
            if precision<0:
                raise _own_error(ValueError("must be nonnegative"),"precision",precision)
            if precision>=9:
                return self
            if type(self) is Pddt and self.tz is None and precision>=_STORAGE_FRACTION_DIGITS[self.unit]:
                return self
            packed,changed=_pddt_fsp(_snapshot_ticks(self.asi8),self.unit,self.tz,precision,"Pddt.fsp")
            return _finish_period_values(self, packed) if changed else self
        except Exception as error:
            _raise_argument_context(error,"Pddt.fsp","precision",precision)

    def round(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY005; see tests/typing/pyright_exceptions.json.
        """Round to the nearest grid, with ties to even.

        Parameters
        ----------
        freq : str, timedelta or fixed pandas DateOffset, default 's'
            Positive fixed frequency, such as '15min', 'h', 'D' or '500ns'.
            Calendar offsets are not rounding grids. Regional times use the
            automatic valid-boundary rule while retaining the rounding meaning.

        Returns
        -------
        Pddt
            Rounded dates at the existing unit, timezone and name, with NaT
            positions retained.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-second-grid
        """
        try:
            return _rounded(self,freq,_op.ROUNDING_NEAREST,"Pddt.round")
        except Exception as error:
            _raise_argument_context(error,"Pddt.round","freq",freq)

    def ceil(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY006; see tests/typing/pyright_exceptions.json.
        """Round upward without moving earlier.

        Parameters
        ----------
        freq : str, timedelta or fixed pandas DateOffset, default 's'
            Positive fixed frequency, such as '15min', 'h', 'D' or '500ns'.
            Calendar offsets are not rounding grids. Regional times use the
            automatic valid-boundary rule while retaining the rounding meaning.

        Returns
        -------
        Pddt
            Rounded dates at the existing unit, timezone and name, with NaT
            positions retained.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-second-grid
        """
        try:
            return _rounded(self,freq,_op.ROUNDING_CEIL,"Pddt.ceil")
        except Exception as error:
            _raise_argument_context(error,"Pddt.ceil","freq",freq)

    def floor(self, freq: str | _dt.timedelta | pd.DateOffset='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY007; see tests/typing/pyright_exceptions.json.
        """Round downward without moving later.

        Parameters
        ----------
        freq : str, timedelta or fixed pandas DateOffset, default 's'
            Positive fixed frequency, such as '15min', 'h', 'D' or '500ns'.
            Calendar offsets are not rounding grids. Regional times use the
            automatic valid-boundary rule while retaining the rounding meaning.

        Returns
        -------
        Pddt
            Rounded dates at the existing unit, timezone and name, with NaT
            positions retained.

        Examples
        --------
        See the complete example at
        https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#reader-pddt-second-grid
        """
        try:
            return _rounded(self,freq,_op.ROUNDING_FLOOR,"Pddt.floor")
        except Exception as error:
            _raise_argument_context(error,"Pddt.floor","freq",freq)


    def snap(self, unit: str='s') -> Self:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY008; see tests/typing/pyright_exceptions.json.
        """Select the nearest valid period start; an equal distance goes later.

        Parameters
        ----------
        unit : str, default 's'
            One Y, Q, M, W, D, h, m/min, s, ms, us or ns period, or a stored
            month/weekday name. Weeks start Monday. A weekday repeats weekly;
            a month name repeats annually. Arbitrary multiple frequencies and
            DateOffset objects are not accepted. Names use the unchanged
            default words and are independent of an edited Configs instance.

        Returns
        -------
        Pddt
            Nearest starts measured in actual elapsed time for aware dates,
            or wall-clock distance for naive dates. Missing periods are skipped;
            a partly missing period uses its first valid representable start.
            Repeated calendar starts (D, W, M, Q, Y) use their first
            occurrence (fold=0), including midnight in America/Havana.
            Clock periods (h, min, s and finer) preserve both occurrences.
            Original unit, name, timezone and NaT positions are preserved.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-02 12:00"]).snap("D").day.tolist()
        [3]
        """
        try:
            if not is_text(unit):
                raise _own_error(TypeError("must be a unit or stored month/weekday name"),"unit",unit)
            packed,changed=_pddt_snap(_snapshot_ticks(self.asi8),self.unit,self.tz,unit,"Pddt.snap")
            if not changed:
                return self
            return _finish_period_values(self, packed)
        except Exception as error:
            _raise_argument_context(error,"Pddt.snap","unit",unit)

    def isoyear(self) -> pd.Index:
        """Return the signed ISO week year.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_ISO_YEAR, 'Pddt.isoyear')

    def isoweek(self) -> pd.Index:
        """Return the ISO week number, starting at one.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_ISO_WEEK, 'Pddt.isoweek')

    def isoweekday(self) -> pd.Index:
        """Return the ISO weekday, Monday one through Sunday seven.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_ISO_WEEKDAY, 'Pddt.isoweekday')

    def days_in_year(self) -> pd.Index:
        """Return the number of days in the calendar year.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAYS_IN_YEAR, 'Pddt.days_in_year')

    def days_bf_year(self) -> pd.Index:
        """Count days before this year, relative to 0001-01-01.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_YEAR, 'Pddt.days_bf_year')

    def days_in_quarter(self) -> pd.Index:
        """Return the number of days in the calendar quarter.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAYS_IN_QUARTER, 'Pddt.days_in_quarter')

    def days_bf_quarter(self) -> pd.Index:
        """Count calendar-year days preceding this quarter.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_QUARTER, 'Pddt.days_bf_quarter')

    def day_of_quarter(self) -> pd.Index:
        """Return the one-based day position within the quarter.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAY_OF_QUARTER, 'Pddt.day_of_quarter')

    def days_bf_month(self) -> pd.Index:
        """Count calendar-year days preceding this month.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAYS_BEFORE_MONTH, 'Pddt.days_bf_month')

    def day_of_month(self) -> pd.Index:
        """Return the one-based day position within the month.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_DAY_OF_MONTH, 'Pddt.day_of_month')

    @property
    def millisecond(self) -> pd.Index:
        """Return the 0–999 millisecond part within each second.

        Returns
        -------
        pandas.Index
            Nullable Int64 values, with pd.NA at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
            Exact standard ZoneInfo time zones stay whole-second invariant and
            support wide years beyond 1..9999.
        """
        return _calendar_query(self, _op.QUERY_MILLISECOND, 'Pddt.millisecond')

    def is_long_year(self) -> pd.Index:
        """Test whether the calendar year has 53 ISO weeks.

        Returns
        -------
        pandas.Index
            Boolean values, with False at original NaT positions.
            Uses actual local calendar fields; no Pydt objects are constructed.
        """
        return _calendar_query(self, _op.QUERY_IS_LONG_YEAR, 'Pddt.is_long_year')

    def is_year(self, year: _IntegerArgument) -> pd.Index:
        """Test whether each local year equals the supplied year.

        Parameters
        ----------
        year : integer or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats, and missing targets raise
            TypeError. A legal integer that does not match returns False.

        Returns
        -------
        pandas.Index
            Boolean matches, with False for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_IS_YEAR, 'Pddt.is_year', year, 'year')

    def is_quarter(self, quarter: _IntegerArgument) -> pd.Index:
        """Test whether each date lies in the supplied quarter of its year.

        Parameters
        ----------
        quarter : integer or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats, and missing targets raise
            TypeError. A legal integer that does not match returns False.

        Returns
        -------
        pandas.Index
            Boolean matches, with False for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_IS_QUARTER, 'Pddt.is_quarter', quarter, 'quarter')

    def is_month(self, month: SupportsIndex | str | Iterable[SupportsIndex | str] | _Column) -> pd.Index:
        """Test whether each local month equals the supplied number or registered month name.

        Parameters
        ----------
        month : integer or stored name or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats and missing targets fail.
            Unknown or empty names raise ValueError.
            A legal integer that does not match returns False.

        Returns
        -------
        pandas.Index
            Boolean matches, with False for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_IS_MONTH, 'Pddt.is_month', month, 'month')

    def is_weekday(self, weekday: SupportsIndex | str | Iterable[SupportsIndex | str] | _Column) -> pd.Index:
        """Test for a local weekday by name or by number, with Monday as 0.

        Parameters
        ----------
        weekday : integer or stored name or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats and missing targets fail.
            Unknown or empty names raise ValueError.
            A legal integer that does not match returns False.

        Returns
        -------
        pandas.Index
            Boolean matches, with False for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_IS_WEEKDAY, 'Pddt.is_weekday', weekday, 'weekday')

    def is_day(self, day: _IntegerArgument) -> pd.Index:
        """Test whether each local day of the month equals the supplied day.

        Parameters
        ----------
        day : integer or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats, and missing targets raise
            TypeError. A legal integer that does not match returns False.

        Returns
        -------
        pandas.Index
            Boolean matches, with False for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_IS_DAY, 'Pddt.is_day', day, 'day')

    def leap_bt_year(self, year: _IntegerArgument) -> pd.Index:
        """Count leap years between two years, including the smaller only.

        Parameters
        ----------
        year : integer or equal-length collection
            A scalar applies to all rows; collections match by position, without
            pandas label alignment. Booleans, floats, and missing targets raise
            TypeError. Both directions return the same nonnegative count.

        Returns
        -------
        pandas.Index
            Nullable Int64 leap counts, with pd.NA for original NaT dates.
        """
        return _calendar_query(self, _op.QUERY_LEAP_BETWEEN, 'Pddt.leap_bt_year', year, 'year')


    @property
    def year(self) -> pd.Index:
        """Calendar years, preserving signed wide years and pandas missing values.

        Returns
        -------
        pandas.Index
            Standard int32 years when representable, int64 for wider years,
            or float64 with NaN at missing positions. The source name is retained.
        """
        return _calendar_query(self, _op.QUERY_INDEX_YEAR, 'Pddt.year')

    def isocalendar(self) -> pd.DataFrame:
        """Get the ISO week year, week number, and weekday for each date.

        Returns
        -------
        pandas.DataFrame
            The table keeps your date index and its name. The year column uses
            nullable Int64 and can be negative. The week and day columns use
            nullable UInt32. A missing date leaves all three cells missing.
            Weekdays run from Monday (1) to Sunday (7).

        Notes
        -----
        Read the same-version example at https://aresjef.github.io/rsTimes/1.2.0/guides/pddt-operations.html#pddt-iso-week-year

        Examples
        --------
        >>> from rstimes import Pddt
        >>> dates = Pddt(["0000-01-01", None], unit="us", name="event")
        >>> print(dates.isocalendar()["year"].tolist())
        [-1, <NA>]
        """
        return _calendar_query(self, _op.QUERY_ISO_CALENDAR, 'Pddt.isocalendar', error_parameter="data")

    def is_dst(self) -> pd.Index:
        """Test whether each local date has a nonzero daylight-saving offset.

        Returns
        -------
        pandas.Index
            A bool index of the same length. Naive and missing dates return False; negative DST also counts as DST.
        """
        return _calendar_query(self, _op.QUERY_IS_DST, 'Pddt.is_dst', error_parameter="data")

    def utcoffset_seconds(self) -> pd.Index:
        """Return each actual UTC offset, rounded down to whole seconds.

        Returns
        -------
        pandas.Index
            An Int64 index of the same length. Naive and missing dates return pd.NA. Fractional negative offsets round toward the earlier second.
        """
        return _calendar_query(self, _op.QUERY_UTC_OFFSET, 'Pddt.utcoffset_seconds', error_parameter="data")

    def is_past(self) -> pd.Index:
        """Test whether dates precede one current clock reading.

        Returns
        -------
        pandas.Index
            A bool index of the same length. Aware dates compare actual instants; naive dates compare local wall clocks. Equal and missing dates return False.
        """
        return _calendar_query(self, _op.QUERY_IS_PAST, 'Pddt.is_past', error_parameter="data")

    def is_future(self) -> pd.Index:
        """Test whether dates follow one current clock reading.

        Returns
        -------
        pandas.Index
            A bool index of the same length. Aware dates compare actual instants; naive dates compare local wall clocks. Equal and missing dates return False.
        """
        return _calendar_query(self, _op.QUERY_IS_FUTURE, 'Pddt.is_future', error_parameter="data")

    def diff(self, dtobj: _DateValue | _DateCollection, unit: str, absolute: _Boolean=False, inclusive: Literal['one', 'both', 'neither']='one') -> pd.Index:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY009; see tests/typing/pyright_exceptions.json.
        """Count unit boundaries between dates and scalar or positional targets.

        Parameters
        ----------
        dtobj : date-like scalar or equal-length one-dimensional collection
            Text, dates, datetimes, native dates or numeric epoch seconds.
            Numeric inputs always mean seconds, including a numeric collection.
            Aware and naive values cannot be mixed. Missing dates propagate.
        unit : {'Y', 'Q', 'M', 'W', 'D', 'h', 'm', 'min', 's', 'ms', 'us', 'ns'}
            Count crossed boundaries, rather than dividing elapsed duration.
            Weeks start on Monday. Aware dates use UTC boundaries.
        absolute : bool, default False
            Take the absolute boundary difference before inclusive adjustment.
        inclusive : {'one', 'both', 'neither'}, default 'one'
            Use 'one' for the signed difference in unit boundaries. 'both' increases
            its magnitude, and 'neither' decreases it (a zero difference yields -1).
            Use date_range's separate inclusive option when generating dates.

        Returns
        -------
        pandas.Index
            An int64 index named 'diff'; nullable Int64 when any date is missing.
            The entire signed int64 range is valid, including -2**63.
            Results outside that range raise OverflowError.

        Examples
        --------
        >>> import numpy as np
        >>> from rstimes import Pddt
        >>> Pddt([np.datetime64(2, "s")]).diff(1, "s").tolist()
        [1]
        >>> Pddt([np.datetime64(1, "ns")]).diff(1e-9, "ns").tolist()
        [0]
        """
        try:
            return _difference(self,dtobj,unit,absolute,inclusive)
        except Exception as error:
            _raise_argument_context(error,"Pddt.diff","arguments",None)

    @property
    def values_naive(self) -> np.ndarray:
        """Return a datetime64 array containing local wall-clock values.

        Returns
        -------
        numpy.ndarray
            The current unit and missing positions are retained. Removing a
            timezone preserves the local clock, rather than exposing UTC ticks.
            An unrepresentable local clock requires an explicit as_unit().
        """
        try:
            array = _index_array(self)
            if (
                type(self) is Pddt and type(array) is pd.arrays.DatetimeArray
                and array.tz is None and type(data := _array_storage(array)) is np.ndarray
                and data.dtype in _NAIVE_DATETIME_UNITS
            ):
                # Return a separate NumPy header over the same native ticks.
                return data.view()
            return _wall_values(array,"Pddt.values_naive")
        except Exception as error:
            _raise_argument_context(error,"Pddt.values_naive","data",self)


    def toseconds(self, utc: _Boolean=False) -> pd.Index:
        """Return floating seconds from the epoch in wall-clock or UTC coordinates.

        Parameters
        ----------
        utc : bool, default False
            False measures the local wall clock from naive 1970-01-01.
            True uses actual UTC instants for aware dates; naive dates stay naive.

        Returns
        -------
        pandas.Index
            Correctly rounded float64 seconds; missing dates give NaN.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> x=Pddt(["1970-01-01 08:00"],tz="Asia/Shanghai")
        >>> x.toseconds().tolist(), x.toseconds(utc=True).tolist()
        ([28800.0], [0.0])
        """
        return _numeric_export(self, _NUMERIC_SECONDS, 'Pddt.toseconds', utc)

    def tomicroseconds(self, utc: _Boolean=False) -> pd.Index:
        """Return integer epoch microseconds from local or UTC coordinates.

        Parameters
        ----------
        utc : bool, default False
            False uses local wall clocks; True uses UTC for aware dates.
            A naive date never gains an assumed local timezone here.

        Returns
        -------
        pandas.Index
            Nullable Int64 microseconds. Nanoseconds are floored only at this
            explicit export, and missing dates remain pd.NA.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> x=Pddt(["1970-01-01 08:00"],tz="Asia/Shanghai")
        >>> x.tomicroseconds().tolist(), x.tomicroseconds(utc=True).tolist()
        ([28800000000], [0])
        """
        return _numeric_export(self, _NUMERIC_MICROSECONDS, 'Pddt.tomicroseconds', utc)

    def toordinal(self) -> pd.Index:
        """Return local Gregorian day numbers, with 0001-01-01 as day one.

        Returns
        -------
        pandas.Index
            Nullable Int64 ordinals, retaining missing dates and wide years.
        """
        return _numeric_export(self, _NUMERIC_ORDINAL, 'Pddt.toordinal')

    def timestamp(self) -> pd.Index:
        """Return actual UTC epoch seconds, interpreting naive dates locally.

        Returns
        -------
        pandas.Index
            Float64 seconds with NaN for missing dates. Naive repeated or
            nonexistent local times require tz_localize() with explicit policies
            before this conversion. Already-aware dates keep their instants.
        """
        return _numeric_export(self, _NUMERIC_TIMESTAMP, 'Pddt.timestamp')

    def timedf(self) -> pd.DataFrame:
        """Return nine local calendar/clock fields in struct_time order.

        Returns
        -------
        pandas.DataFrame
            A positional table with nullable Int64 year, Int16 day-of-year and
            seven Int8 columns. tm_isdst is -1 when DST is unspecified, otherwise
            zero or one. A missing date fills all nine cells with pd.NA.
        """
        return _numeric_export(self, _NUMERIC_TIMEDF, 'Pddt.timedf')

    def utctimedf(self) -> pd.DataFrame:
        """Return nine UTC calendar/clock fields, with tm_isdst equal to zero.

        Returns
        -------
        pandas.DataFrame
            The same nullable columns and positional index as timedf(). Aware
            dates use UTC; naive dates retain their clock without guessing local
            timezone. Missing dates fill all nine cells with pd.NA.
        """
        return _numeric_export(self, _NUMERIC_UTC_TIMEDF, 'Pddt.utctimedf')

    def isoformat(self, sep: str='T', timespec: str='auto') -> pd.Index:
        """Return ISO date strings with chosen display precision.

        Parameters
        ----------
        sep : str, default 'T'
            Exactly one Unicode character between the date and clock.
        timespec : str, default 'auto'
            auto, hours, minutes, seconds, milliseconds, microseconds or
            nanoseconds; exact aliases h, m/min, s, ms, us and ns also work.
            Coarser display precision truncates text without changing the dates.

        Returns
        -------
        pandas.Index
            Date strings retaining nanoseconds and complete colon-separated
            timezone offsets. Years are zero-padded to at least four digits,
            including negative years (for example, '-0001-01-01T00:00:00').
            Missing dates give missing strings.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-01 12:30:45.123456789"]).isoformat(timespec="ns").tolist()
        ['2024-01-01T12:30:45.123456789']
        """
        try:
            for name,value in (("sep",sep),("timespec",timespec)):
                if not is_text(value):
                    raise _own_error(TypeError("must be a string"),name,value)
            return _object_export(self,_OBJECT_ISOFORMAT,"Pddt.isoformat",sep,timespec)
        except Exception as error:
            _raise_argument_context(error,"Pddt.isoformat","options",(sep,timespec))

    def strftime(self, format: str) -> pd.Index:  # pyright: ignore[reportIncompatibleMethodOverride] -- TY010; see tests/typing/pyright_exceptions.json.
        """Format with shared native directives, exact fractional seconds, and platform locale rules.

        Parameters
        ----------
        format : str
            An empty string is valid. Bare %Y and %G are zero-padded to at
            least four digits on every platform, including negative years (for
            example, '-0001'). %f uses nine digits for ns and six for s/ms/us.
            %.0f emits nothing; %.1f through %.9f include a dot and truncate or
            right-pad without changing dates. Native numeric, ISO, and timezone
            directives work across wide years; locale or platform-modifier
            directives require years 1 through 9999.

        Returns
        -------
        pandas.Index
            Strings with the source name and NaN at missing positions. The
            output dtype matches pandas' current DatetimeIndex.strftime dtype
            (StringDtype on pandas 3.x, object on pandas 2.x), falling back to
            object only when formatted text contains lone Unicode surrogates.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-01T12:34:56.123456789"]).strftime("%f %.3f").tolist()
        ['123456789 .123']

        Additional examples
        -------------------
        >>> from rstimes import Pddt
        >>> Pddt([123456789], unit="ns").strftime("%f|%.3f|%.0f").tolist()
        ['123456789|.123|']
        """
        return _strftime(self, format)

    def datetime(self) -> np.ndarray:
        """Return an object array of Pydt dates.

        Returns
        -------
        numpy.ndarray
            Each valid date becomes a Pydt with actual timezone and fold; missing dates are pd.NaT. Nanoseconds are floored to microseconds only at this output. Dates outside years 1 through 9999 raise the target error.
        """
        return _object_export(self, _OBJECT_DATETIME, 'Pddt.datetime')

    @property

    def date(self) -> np.ndarray:
        """Return an object array of Python dates.

        Returns
        -------
        numpy.ndarray
            Local calendar dates are exported; missing dates are pd.NaT. Python date capacity is checked at this output.
        """
        return _object_export(self, _OBJECT_DATE, 'Pddt.date')

    @property

    def time(self) -> np.ndarray:
        """Return local Python times without attached timezone.

        Returns
        -------
        numpy.ndarray
            Clock fields and fold are retained, with microsecond precision. Missing dates are pd.NaT.
        """
        return _object_export(self, _OBJECT_TIME, 'Pddt.time')

    @property

    def timetz(self) -> np.ndarray:
        """Return local Python times retaining timezone and fold.

        Returns
        -------
        numpy.ndarray
            The actual clock, timezone and fold are retained at microsecond precision. Missing dates are pd.NaT.
        """
        return _object_export(self, _OBJECT_TIMETZ, 'Pddt.timetz')

    def tzname(self) -> pd.Index:
        """Return actual timezone names for each represented date.

        Returns
        -------
        pandas.Index
            Winter and summer names may differ. Naive or missing dates return None.
        """
        return _object_export(self, _OBJECT_TZNAME, 'Pddt.tzname')

    def ctime(self) -> pd.Index:
        """Return standard English ctime strings.

        Returns
        -------
        pandas.Index
            Day numbers are space-padded and years are zero-padded to at least
            four digits, including negative years (for example, Tue Oct  1
            08:19:05 2024 or '-0001'). Fractions and timezone text are omitted;
            dates are unchanged.
        """
        return _object_export(self, _OBJECT_CTIME, 'Pddt.ctime')

    def month_name(self, locale: str | None=None) -> pd.Index:
        """Return localized full month names from the shared CLDR rules.

        Parameters
        ----------
        locale : str or None, default None
            A supported CLDR locale such as en_US or zh_CN. None uses English.

        Returns
        -------
        pandas.Index
            Local calendar names, retaining missing dates and the index name.
            Parsing Configs do not change these language names.
        """
        return _object_export(self, _OBJECT_MONTH_NAME, 'Pddt.month_name', locale)

    def weekday_name(self, locale: str | None=None) -> pd.Index:
        """Return localized full weekday names from the shared CLDR rules.

        Parameters
        ----------
        locale : str or None, default None
            A supported CLDR locale such as en_US or zh_CN. None uses English.

        Returns
        -------
        pandas.Index
            Local calendar names, retaining missing dates and the index name.
            Parsing Configs do not change these language names.
        """
        return _object_export(self, _OBJECT_WEEKDAY_NAME, 'Pddt.weekday_name', locale)

    def copy(self, name: Hashable | None=None, deep: _Boolean=False) -> Self:
        """Copy dates and subclass attributes without rerunning subclass initialization.

        Parameters
        ----------
        name : hashable or None, default None
            A replacement index name. None retains the current name.
        deep : bool, default False
            False shares safe date storage and subclass attribute references. True
            copies date storage and subclass attribute values together with one
            shared memo.

        Returns
        -------
        Pddt
            A new shell of the same class under the default protocol. Custom
            reduction hooks keep their normal Python choices and exceptions.

        Notes
        -----
        Custom shallow-copy hooks are looked up on the class and receive the source;
        custom deep-copy hooks are looked up on the instance and receive the memo,
        as in Python's copy module. Real descriptors, return choices and exceptions
        are preserved. Actual reducers follow copyreg and __reduce_ex__/__reduce__ fallback, including
        absent/None descriptors and dynamic lookup. Default date copying keeps
        its native buffer path; genuine state hooks retain their own behavior."""
        try:
            deep=_boolean(deep,"Pddt.copy","deep")
            return _copy_value(self,_restore_pddt_copy,deep,{} if deep else None,name,True)
        except Exception as error:
            _raise_argument_context(error,"Pddt.copy","deep",deep)

    def __copy__(self) -> Self:
        """Make a shallow copy using Python's state and reduction hooks.

        Returns
        -------
        Pddt
            A fresh shell with shared subclass attribute references under the
            default protocol; subclass constructors are not rerun.
        """
        return _copy_value(self,_restore_pddt_copy,False)

    def __deepcopy__(self, memo: dict[int, object]) -> Self:
        """Deep-copy dates and subclass attributes with Python's existing memo.

        Parameters
        ----------
        memo : dict
            The memo supplied by copy.deepcopy, preserving aliases and cycles.

        Returns
        -------
        Pddt
            An independent date buffer and deeply copied subclass attributes
            under the default protocol, without rerunning subclass initialization.
        """
        return _copy_value(self,_restore_pddt_copy,True,memo)

    def __getstate__(self) -> object:
        """Return an independent snapshot of subclass attributes and slots.

        Returns
        -------
        object
            Ordinary subclass attributes only; the date core is saved separately.
            User-defined state hooks retain their normal Python meaning.
        """
        return _capture_state(self)

    def __setstate__(self, state: object) -> None:
        """Restore ordinary subclass attributes without replacing date internals.

        Parameters
        ----------
        state : object
            Attribute dictionary, dictionary/slots pair, or None from the state
            protocol. Internal date/cache fields cannot be overwritten here.

        Returns
        -------
        None
            State is applied to the already-restored object. Custom setters and
            state hooks preserve their original exceptions.
        """
        _apply_state(self,state)

    def __reduce__(self) -> tuple[object, ...]:
        """Return the versioned Pddt pickle recipe and subclass state.

        Returns
        -------
        tuple
            A trusted-data reconstruction recipe. Legacy Pddt pickle formats
            are not imported or automatically migrated.
        """
        return _pickle_recipe(self,_restore_pddt)

    def __reduce_ex__(self, protocol: SupportsIndex) -> str | tuple[object, ...]:
        """Return the pickle recipe, respecting a live custom reduce hook.

        Parameters
        ----------
        protocol : int
            The protocol requested by Python's copy or pickle machinery.

        Returns
        -------
        str or tuple
            A valid pickle recipe, including the result of a real user hook.
        """
        return _state_reduce(self, protocol)




_register_index(Pddt)
_register_state(Pddt)


_PddtT = TypeVar("_PddtT", bound=Pddt)


class _PddtNamespace(Generic[_PddtT]):
    """Pddt-only date-field operations, separate from pandas value replacement.

    Parameters
    ----------
    index : Pddt
        The owning immutable date index. Only Pddt.pddt creates this namespace;
        no accessor is registered on ordinary pandas DatetimeIndex objects.
    """
    __slots__ = ("_index",)

    def __init__(self, index: _PddtT) -> None:
        """Retain the owning Pddt without constructing another date index.

        Parameters
        ----------
        index : Pddt
            Immutable source date index.

        Returns
        -------
        None
            The namespace is ready for field operations.
        """
        self._index = index

    def replace(
        self,
        year: _OptionalField=None,
        month: _OptionalField=None,
        day: _OptionalField=None,
        hour: _OptionalField=None,
        minute: _OptionalField=None,
        second: _OptionalField=None,
        microsecond: _OptionalField=None,
        nanosecond: _OptionalField=None,
        tzinfo: _dt.tzinfo | str | None = cast("_dt.tzinfo | str | None", _UNSET),
        *,
        ambiguous: _Ambiguous='raise',
        nonexistent: _Nonexistent='raise',
    ) -> _PddtT:
        """Replace selected fields exactly; every resulting date must be valid.

        Parameters
        ----------
        year, month, day, hour, minute, second, microsecond, nanosecond : integer or equal-length integer collection, optional
            None retains each original field. Months are 1–12, days 1–31,
            hours 0–23, minutes/seconds 0–59, microseconds 0–999999 and
            nanosecond tails 0–999. Years may include zero and negative years.
            Each combination must be a real date. Replacing microsecond clears
            the old nanosecond tail unless nanosecond is also supplied.
        tzinfo : tzinfo or str, optional
            Omit to retain the zone; None removes it while keeping local fields.
            A new zone reinterprets the local fields in that zone.
        ambiguous, nonexistent : policy, default 'raise'
            Policies for repeated or missing regional local times.

        Returns
        -------
        Pddt
            Updated dates with the same storage unit and name. Unchanged values
            retain the original object. The source is never modified.

        Examples
        --------
        >>> from rstimes import Pddt
        >>> Pddt(["2024-01-02"]).pddt.replace(day=3).day.tolist()
        [3]
        """
        try:
            return _fields(self._index, (year,month,day,hour,minute,second,microsecond,nanosecond),
                "Pddt.pddt.replace", True, tzinfo, ambiguous, nonexistent)
        except Exception as error:
            _raise_argument_context(error, "Pddt.pddt.replace", "arguments", None)

