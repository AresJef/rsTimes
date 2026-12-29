"""Scalar formatting and atomic restoration of business state."""
import pytest
from datetime import datetime, timezone
from rstimes import Pydt

pytestmark = pytest.mark.core


@pytest.mark.parametrize("literal", ["", "日期", "🌏", "\0", "\ud800", "\udfff"])
@pytest.mark.parametrize("suffix,expanded", [("%Y", "%Y"), ("%%f", "%%f"),
                                           ("%f", "123456"), ("%.3f", ".123"),
                                           ("%.0f", "")])
def test_python_strftime_literals_keep_mature_platform_result(literal, suffix, expanded):
    ordinary = datetime(2024, 1, 2, 3, 4, 5, 123456)
    value = Pydt.fromdatetime(ordinary)
    try:
        expected = ordinary.strftime(literal + expanded)
    except Exception as error:
        with pytest.raises(type(error)):
            value.strftime(literal + suffix)
    else:
        assert value.strftime(literal + suffix) == expected


@pytest.mark.parametrize("literal", ["", "日期", "🌏", "\0", "\ud800", "\udfff"])
def test_strptime_literal_codepoints_are_preserved_and_mismatch_is_a_value_error(literal):
    text = "2024-01-02" + literal
    fmt = "%Y-%m-%d" + literal
    expected = datetime.strptime(text, fmt)
    assert Pydt.strptime(text, fmt) == expected
    with pytest.raises(ValueError, match="does not match") as observed:
        Pydt.strptime(text + "X", fmt + "Y")
    assert not isinstance(observed.value, UnicodeEncodeError)


@pytest.mark.parametrize("window", ["key validation", "dictionary update"])
def test_restore_validates_the_same_snapshot_with_interleaved_source_edit(window):
    from rstimes._core.protocol import apply_state

    dictionary = {"saved": "good"}
    slots = {"extra": 2}
    value = Pydt(2024, 1, 2)

    def edit_source():
        dictionary[12345] = "unvalidated"
        dictionary["saved"] = "changed"
        slots["extra"] = 3
        slots[12345] = "unvalidated"

    def admit(actual, expected):
        if window == "key validation" and expected is str:
            edit_source()
        return issubclass(actual, expected)

    def update(target, captured):
        if window == "dictionary update":
            edit_source()
        target.__dict__.update(captured)

    apply_state(value, (dictionary, slots), admit=admit, update=update, string_keys=True)
    assert 12345 in dictionary and 12345 in slots
    assert value.__dict__ == {"saved": "good", "extra": 2}


@pytest.mark.parametrize("part", ["dictionary", "slots"])
def test_restore_rejects_invalid_key_before_applying_either_part(part):
    value = Pydt(2024, 1, 2)
    value.old = "retained"
    dictionary, slots = {"new": 1}, {"extra": 2}
    (dictionary if part == "dictionary" else slots)[42] = "invalid"
    with pytest.raises(TypeError):
        value.__setstate__((dictionary, slots))
    assert value.__dict__ == {"old": "retained"}


def test_restore_keeps_real_dictionary_update_tuple_and_original_exception():
    from datetime import timezone

    dictionary, slots = {"saved": []}, {"extra": 2}
    calls = []
    marker = LookupError("business update")

    class BusinessMapping:
        def update(self, entries):
            assert type(entries) is tuple
            calls.append(entries)
            dictionary[12345] = "late"
            slots[12345] = "late"
            raise marker

    mapping = BusinessMapping()

    class Child(Pydt):
        def __getattribute__(self, name):
            return mapping if name == "__dict__" else super().__getattribute__(name)

    value = Child(2024, 1, 2, tzinfo=timezone.utc, fold=1)
    original_hash = hash(value)
    with pytest.raises(LookupError) as observed:
        value.__setstate__((dictionary, slots))
    assert observed.value is marker and len(calls) == 1
    assert calls[0] == (("saved", dictionary["saved"]),)
    assert (value.year, value.month, value.day, value.tzinfo, value.fold) == (2024, 1, 2, timezone.utc, 1)
    assert hash(value) == original_hash


def test_pydt_does_not_adopt_column_default_codec_dict_subclasses():
    class Dictionary(dict):
        pass

    value = Pydt(2024, 1, 2)
    with pytest.raises(TypeError):
        value.__setstate__(Dictionary(payload=1))
    assert "payload" not in value.__dict__


def test_restore_callbacks_cannot_change_captured_dict_or_slots():
    saved=[]
    first=[]
    dictionary={'saved':saved}
    slots={'payload_a':first,'payload_b':2}
    calls=[]
    class Child(Pydt):
        __slots__=('payload_a','payload_b')
        def __getattribute__(self,name):
            if name=='__dict__':
                calls.append('dictionary')
                dictionary[42]='late invaliddictionary key'
                slots['payload_b']=999
                slots[42]='late invalidslot key'
            return super().__getattribute__(name)
        def __setattr__(self,name,value):
            calls.append(name)
            if name=='payload_a':
                slots.clear()
                slots['late']='must not beapplied'
            return super().__setattr__(name,value)
    value=Child(2024,1,2,tzinfo=timezone.utc,fold=1)
    before_hash=hash(value)
    calls.clear()
    assert value.__setstate__((dictionary,slots)) is None
    actual=object.__getattribute__(value,'__dict__')
    assert actual=={'saved':saved}
    assert actual['saved'] is saved
    assert object.__getattribute__(value,'payload_a') is first
    assert object.__getattribute__(value,'payload_b')==2
    assert calls==['dictionary','payload_a','payload_b']
    assert 42 in dictionary and slots=={'late':'must not beapplied'}
    assert (value.year,value.month,value.day,value.hour,value.minute,value.second,value.microsecond,value.tzinfo,value.fold)==(2024,1,2,0,0,0,0,timezone.utc,1)
    assert hash(value)==before_hash
