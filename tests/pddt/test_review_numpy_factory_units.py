"""Named NumPy construction retains source precision and first-error order."""
import numpy as np
import pytest

from rstimes import Pddt

pytestmark = pytest.mark.pandas


NAT = -(2**63)


@pytest.mark.parametrize("unit", ("ms", "us", "ns"))
@pytest.mark.parametrize("size", (0, 1, 3))
def test_nat_scalar_retains_declared_unit_through_broadcast(unit, size):
    result = Pddt.fromdatetime64(np.datetime64("NaT", "3" + unit), size=size)
    assert result.unit == unit
    assert result.asi8.tolist() == [NAT] * size
    assert result.isna().tolist() == [True] * size


@pytest.mark.parametrize("carrier", (list, tuple, iter, lambda items: np.array(items, dtype="O")))
@pytest.mark.parametrize("reverse", [False, True])
def test_object_nat_participates_in_implicit_unit_once(carrier, reverse):
    values = [np.datetime64(2, "s"), np.datetime64("NaT", "3ns")]
    expected = [2_000_000_000, NAT]
    if reverse:
        values.reverse()
        expected.reverse()
    result = Pddt.fromdatetime64(carrier(values), name="stamp", tz="UTC")
    assert result.unit == "ns" and result.name == "stamp"
    assert result.asi8.tolist() == expected
    assert result.isna().tolist() == [tick == NAT for tick in expected]


@pytest.mark.parametrize("carrier", ("scalar", "typed", "object"))
def test_actual_multiplier_value_decodes_once_and_keeps_explicit_precision(carrier):
    scalar = np.datetime64(2, "3ns")
    source = {"scalar": scalar, "typed": np.array([2], dtype="datetime64[3ns]"),
              "object": [scalar]}[carrier]
    kwargs = {"size": 1} if carrier == "scalar" else {}
    result = Pddt.fromdatetime64(source, **kwargs)
    assert result.unit == "ns" and result.asi8.tolist() == [6]
    with pytest.raises(ValueError, match="loss|precision|unit"):
        Pddt.fromdatetime64(source, unit="us", **kwargs)


def test_generic_nat_object_and_generic_native_dtype_have_different_roles():
    value = Pddt.fromdatetime64([np.datetime64("NaT")])
    assert value.unit == "s" and value.asi8.tolist() == [NAT]
    for source in (np.empty(0, dtype="datetime64"), np.array(["NaT"], dtype="datetime64")):
        with pytest.raises(ValueError, match="unsupported NumPy datetime unit"):
            Pddt.fromdatetime64(source)
    for dtype in ("ns", "3ns"):
        empty = Pddt.fromdatetime64(np.empty(0, dtype=f"datetime64[{dtype}]"))
        missing = Pddt.fromdatetime64(np.array(["NaT"], dtype=f"datetime64[{dtype}]"))
        assert empty.unit == missing.unit == "ns" and missing.asi8.tolist() == [NAT]
    assert Pddt.fromdatetime64([np.datetime64("NaT", "ns")], unit="s").unit == "s"


@pytest.mark.parametrize("size", (None, 0))
def test_source_unit_validation_precedes_scalar_count(size):
    with pytest.raises(ValueError, match="unsupported NumPy date unit"):
        Pddt.fromdatetime64(np.datetime64("NaT", "ps"), size=size)
    if size is None:
        with pytest.raises(ValueError, match="requires size"):
            Pddt.fromdatetime64(np.datetime64("NaT", "ns"))


def test_public_options_precede_bad_numpy_source():
    value = np.datetime64("NaT", "ps")
    with pytest.raises(ValueError, match="unit") as raised:
        Pddt.fromdatetime64(value, size=-1, unit="invalid")
    assert "NumPy" not in str(raised.value)
    with pytest.raises(ValueError, match="size"):
        Pddt.fromdatetime64(value, size=-1)
    with pytest.raises(TypeError, match="size"):
        Pddt.fromdatetime64(value, size=True)


def test_one_iterator_consumes_only_the_first_invalid_value():
    calls = []

    def source():
        calls.append(0)
        yield np.datetime64("NaT", "ps")
        calls.append(1)
        yield np.datetime64("2024-01-01", "D")

    with pytest.raises(ValueError, match=r"dt64\[0\].*unsupported NumPy date unit"):
        Pddt.fromdatetime64(source())
    assert calls == [0]


def test_numpy_factory_keeps_original_iterator_error_and_independent_controls():
    marker = LookupError("broken reader")

    def source():
        yield np.datetime64(1, "us")
        raise marker

    with pytest.raises(LookupError) as observed:
        Pddt.fromdatetime64(source())
    assert observed.value is marker
    value = np.datetime64("NaT", "ns")
    assert Pddt(np.array([value])).unit == "ns"
    assert Pddt.parse(np.array([value])).isna().tolist() == [True]


@pytest.mark.parametrize("unit", ("s", "ms", "us", "ns"))
def test_same_unit_factory_copies_ticks_and_validates_mask(unit):
    source = np.array([1, NAT, 3], dtype=f"datetime64[{unit}]")[::-1]
    result = Pddt.fromdatetime64(source, unit=unit, name="dates")
    assert result.unit == unit and result.name == "dates"
    source[:] = np.datetime64(0, unit)
    assert result.asi8.tolist() == [3, NAT, 1]
    with pytest.raises(ValueError, match="ambiguous mask length"):
        Pddt.fromdatetime64(source, ambiguous=[True])


def test_cross_unit_factory_preserves_result_role_and_mask_priority():
    source = np.array([0, 1], dtype="datetime64[ns]")
    with pytest.raises(ValueError, match=r"result\[1\]") as caught:
        Pddt.fromdatetime64(source, unit="us")
    assert "round_ok" not in str(caught.value)
    with pytest.raises(ValueError, match="ambiguous mask length"):
        Pddt.fromdatetime64(source, unit="us", ambiguous=[True])
    with pytest.raises(OverflowError, match=r"result\[1\]"):
        Pddt.fromdatetime64(np.array([0, 2**63 - 1], dtype="datetime64[s]"), unit="ns")


def test_date_iterator_never_requests_length():
    class Dates:
        def __init__(self):
            self.values = iter([np.datetime64(7, "ms")])

        def __iter__(self):
            return self

        def __next__(self):
            return next(self.values)

        def __len__(self):
            raise AssertionError("unexpected length probe")

    assert Pddt.fromdatetime64(Dates()).asi8.tolist() == [7]


def test_as_unit_integer_limits_keep_nat_and_floor_negative_ticks():
    safe = 9_223_372_036_854_775
    values = Pddt(np.array([NAT, safe], dtype="datetime64[us]"))
    assert values.as_unit("ns").asi8.tolist() == [NAT, safe * 1000]
    overflow = Pddt(np.array([NAT, safe + 1], dtype="datetime64[us]"))
    with pytest.raises(OverflowError, match=r"data\[1\]"):
        overflow.as_unit("ns")
    assert overflow.asi8.tolist() == [NAT, safe + 1]
    negative = Pddt(np.array([NAT, -1500], dtype="datetime64[ns]"))
    assert negative.as_unit("us", round_ok=True).asi8.tolist() == [NAT, -2]
    with pytest.raises(ValueError, match=r"data\[1\]"):
        negative.as_unit("us", round_ok=False)


def test_rescale_rejects_exact_nat_collision_with_dtype_multiplier():
    import rstimes._native as native

    data = np.array([NAT, NAT // 2], dtype="i8").tobytes()
    with pytest.raises(OverflowError, match=r"data\[1\]"):
        native._pddt_rescale(data, "ns", "ns", False, "Pddt.as_unit", 2)
