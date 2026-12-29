"""Use public locale metadata without depending on POSIX nl_langinfo."""
import locale
import pytest
import rstimes._core.formatting as formatting
import pandas as pd
from datetime import datetime
from rstimes import Pddt, Pydt

pytestmark = pytest.mark.pandas


@pytest.mark.parametrize("fmt", ["%c", "%x", "%X"])
def test_composite_formats_work_without_nl_langinfo(monkeypatch, fmt):
    original = locale.setlocale(locale.LC_TIME)
    try:
        locale.setlocale(locale.LC_TIME, "C")
        with monkeypatch.context() as patch:
            patch.delattr(locale, "nl_langinfo", raising=False)
            formatting._locale_data.cache_clear()
            formatting._with_locale.cache_clear()
            for value in (
                datetime(2024, 5, 7, 13, 14, 15),
                datetime(2000, 2, 29, 1, 2, 3),
            ):
                text = value.strftime(fmt)
                expected = datetime.strptime(text, fmt)
                assert Pydt.strptime(text, fmt) == expected
                assert Pddt.strptime([text], fmt)[0].to_pydatetime() == expected
    finally:
        locale.setlocale(locale.LC_TIME, original)
        formatting._locale_data.cache_clear()
        formatting._with_locale.cache_clear()


@pytest.mark.parametrize("locale", ["fr-fr", "FR-fr", "fr_FR.UTF-8", "FR_fr@custom"])
def test_locale_case_separator_and_suffix_preserve_public_names(locale):
    value = Pydt(2024, 5, 7)
    assert value.month_name(locale) == "mai"
    assert value.weekday_name(locale) == "mardi"
    values = Pddt([value, None], name="calendar")
    for method, expected in (("month_name", "mai"), ("weekday_name", "mardi")):
        result = getattr(values, method)(locale)
        assert result[0] == expected and pd.isna(result[1])
        assert result.name == "calendar"


def test_locale_string_subclass_uses_its_stored_text():
    class Identifier(str):
        def lower(self):
            raise AssertionError("a real string's value needs no user normalization callback")

        def __str__(self):
            raise AssertionError("a real string's stored identifier must be used")

    assert Pydt(2024, 5, 7).month_name(Identifier("fr_FR")) == "mai"


@pytest.mark.parametrize("locale", [" fr_FR", "fr_FR ", "fr_ＦＲ"])
def test_locale_normalization_does_not_guess_new_identifiers(locale):
    with pytest.raises(ValueError, match="locale"):
        Pydt(2024, 5, 7).month_name(locale)
