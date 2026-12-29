"""Public dtype normalization and subclass metadata order on derived dates."""

from datetime import timedelta
import pickle

import numpy as np
import pandas as pd
import pytest

from rstimes import Delta, Pddt

pytestmark = pytest.mark.pandas


class Book(Pddt):
    active = False
    fail = False
    constructions = 0

    def __new__(cls, data, **kwargs):
        cls.constructions += 1
        return super().__new__(cls, data, **kwargs)

    @property
    def freq(self):
        if self.active:
            self.events.append("freq")
            if self.fail:
                raise LookupError("frequency unavailable")
            self.name = "refreshed"
        return super().freq

    @Pddt.name.getter
    def name(self):
        if self.active:
            self.events.append("name")
            if self.fail:
                raise ValueError("name unavailable")
        return super().name


@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
@pytest.mark.parametrize("values", [[], [0, 123], [0, "NaT"]])
@pytest.mark.parametrize("name", [None, "stamp", 123])
@pytest.mark.parametrize("byteorder", ["=", "S"])
def test_numpy_metadata_normalized_before_finishing(unit, values, name, byteorder):
    dtype = np.dtype(f"datetime64[{unit}]", metadata={"parser": lambda x: x})
    source = np.array(values, dtype=dtype.newbyteorder(byteorder))
    original = source.copy()
    expected = pd.DatetimeIndex(source, name=name)
    assert expected.dtype.metadata is None
    for cls in (Pddt, Book):
        for construct in (cls, cls.fromdatetime64):
            result = construct(source, name=name)
            assert type(result) is cls and result.name == name
            assert result.dtype == expected.dtype and result.dtype.metadata is None
            assert pickle.loads(pickle.dumps(result.dtype)) == expected.dtype
            np.testing.assert_array_equal(result.asi8, expected.asi8)
        assert not np.shares_memory(result.asi8, source)
    np.testing.assert_array_equal(source, original)
    assert source.dtype.metadata == dtype.metadata


OPERATIONS = [
    pytest.param(lambda x: x.add(days=1), True, id="add"),
    pytest.param(lambda x: x.pddt.replace(hour=2), True, id="replace"),
    pytest.param(lambda x: x.to_date(month=2), True, id="adjust"),
    pytest.param(lambda x: x.to_next_month(), True, id="next"),
    pytest.param(lambda x: x + timedelta(seconds=1), True, id="plus-duration"),
    pytest.param(lambda x: x - timedelta(seconds=1), True, id="minus-duration"),
    pytest.param(lambda x: x + Delta(days=1), True, id="plus-delta"),
    pytest.param(lambda x: x - Delta(days=1), True, id="minus-delta"),
    pytest.param(lambda x: x.to_start_of("Y"), False, id="start"),
    pytest.param(lambda x: x.to_end_of("Y"), False, id="end"),
    pytest.param(lambda x: x.round("h"), True, id="round"),
]


@pytest.mark.parametrize("operation, regular", OPERATIONS)
@pytest.mark.parametrize("freq", [None, "D"])
@pytest.mark.parametrize("fail", [False, True])
def test_derived_metadata_order(operation, regular, freq, fail):
    source = Book([1, 86401, 172801], unit="s", name="old", freq=freq)
    source.events = []
    source.fail = fail
    source.active = True
    before = Book.constructions
    if fail:
        with pytest.raises(LookupError, match="frequency unavailable"):
            operation(source)
        assert source.events == ["freq"]
        assert Book.constructions == before
    else:
        result = operation(source)
        assert source.events == ["freq", "name"]
        assert Book.constructions == before + 1
        source.active = False
        assert type(result) is Book and result.name == source.name == "refreshed"
        assert result.freq == (pd.offsets.Day() if freq and regular else None)


def test_unchanged_derived_dates_skip_metadata_and_construction():
    source = Book([0, 86400], unit="s")
    source.events = []
    source.active = source.fail = True
    before = Book.constructions
    assert source.add(days=0) is source
    assert source + timedelta(0) is source
    assert source.to_start_of("D") is source
    assert source.events == []
    assert Book.constructions == before
