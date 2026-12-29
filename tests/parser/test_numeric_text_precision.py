"""Independent binary64 answers for a validated short-decimal digit fold."""
import struct
import pytest
import json
import subprocess
import sys
from rstimes import parse_to_float

pytestmark = pytest.mark.core


class StoredText(str):
    def __str__(self):
        raise AssertionError("read the stored string")

    def __len__(self):
        raise AssertionError("read the stored length")

    def __getitem__(self, key):
        raise AssertionError("read the stored characters")


CASES = [
    ("1234,56789", True, False, "1234.56789"),
    ("£1234.56789 EUR", False, False, "1234.56789"),
    ("价 -0,00000元", False, False, "-0.0"),
    ("😀 +.125 items", False, False, "0.125"),
    ("qty -123456789012345 items", False, False, "-123456789012345"),
    ("qty 0.12345678901234 items", False, False, "0.12345678901234"),
    ("qty 999999999999999 items", False, False, "999999999999999"),
    ("1234,", True, False, "1234"),
    ("price -1234,500 EUR", False, True, "-1234.5"),
    ("price 1.234,500 EUR", False, True, "1234.5"),
    ("price 1.2345e2 EUR", False, False, "123.45"),
    ("price 9999999999999999.0 EUR", False, False, "9999999999999999.0"),
]


@pytest.mark.parametrize("carrier", [str, StoredText])
@pytest.mark.parametrize("text,strict,grouping,expected", CASES)
def test_short_decimal_and_adjacent_fallbacks_keep_independent_float_bits(
    carrier, text, strict, grouping, expected
):
    result = parse_to_float(carrier(text), strict=strict, allow_grouping=grouping)
    assert type(result) is float
    assert struct.pack("!d", result) == struct.pack("!d", float(expected))


@pytest.mark.heavy
@pytest.mark.free_threaded
@pytest.mark.parametrize("workers", [2, 4])
def test_numeric_text_shared_reads_have_a_reclaimable_process_deadline(workers):
    code = r'''
from concurrent.futures import ThreadPoolExecutor
import json
import sys
from rstimes import parse_to_float, parse_to_integer

gil_before = sys._is_gil_enabled()
integer_text = "quantity -123.456.789 items"
floating_text = "price -1.234,56 EUR"
def run(seed):
    total = 0
    for _ in range(500):
        assert parse_to_integer(integer_text, strict=False, allow_grouping=True) == -123456789
        assert parse_to_float(floating_text, strict=False, allow_grouping=True) == -1234.56
        assert parse_to_integer("-170141183460469231731687303715884105728") == -(2**127)
        try:
            parse_to_integer("1,23,456", allow_grouping=True)
        except ValueError:
            total += 1
        else:
            raise AssertionError("invalid grouping accepted")
    return total
with ThreadPoolExecutor(max_workers=WORKERS) as pool:
    values = list(pool.map(run, range(WORKERS)))
gil_after = sys._is_gil_enabled()
assert gil_before == gil_after
print(json.dumps(dict(values=values, gil_before=gil_before, gil_after=gil_after)))
'''.replace("WORKERS", str(workers))
    # The whole child is reclaimed on timeout, even if a thread stalls or an
    # executor cannot shut down. Never leave a thread stress test in pytest itself.
    result = subprocess.run([sys.executable, "-I", "-B", "-c", code],
                            text=True, encoding="utf-8", capture_output=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["values"] == [500] * workers
