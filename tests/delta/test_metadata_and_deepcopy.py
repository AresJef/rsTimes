"""Delta metadata keeps strict codec and immutable native values."""
import pytest
import copy
from rstimes import Delta

pytestmark = pytest.mark.core


CORE17 = ("years", "months", "days", "hours", "minutes", "seconds", "microseconds", "nanoseconds",
          "year", "month", "day", "weekday", "hour", "minute", "second", "microsecond", "nanosecond")


class MetadataDelta(Delta):
    pass


class Dictionary(dict):
    pass


class Key(str):
    pass


def test_delta_restores_independent_shallow_metadata_without_changing_core():
    value = MetadataDelta(months=1, nanoseconds=1, nanosecond=123)
    value.old = "replaced"
    fields, initial_hash = tuple(getattr(value, name) for name in CORE17), hash(value)
    payload = []
    dictionary = {"payload": payload, "me": value}
    value.__setstate__(dictionary)
    assert value.__dict__ is not dictionary and "old" not in value.__dict__
    assert value.payload is payload and value.me is value
    dictionary[42] = "late edit"
    assert 42 not in value.__dict__
    assert tuple(getattr(value, name) for name in CORE17) == fields
    assert hash(value) == initial_hash


@pytest.mark.parametrize("invalid", [Dictionary(ok=1), {42: "invalid"}, {Key("name"): "invalid"}])
@pytest.mark.parametrize("part", ["dictionary", "slots"])
def test_delta_rejects_noncanonical_metadata_before_applying_either_part(invalid, part):
    value = MetadataDelta(nanoseconds=1)
    value.old = "retained"
    state = (invalid, {"extra": 2}) if part == "dictionary" else ({"new": 1}, invalid)
    with pytest.raises(TypeError):
        value.__setstate__(state)
    assert value.__dict__ == {"old": "retained"}
    assert value.nanoseconds == 1


class Child(Delta):
    pass


def test_child_copy_reads_the_current_deepcopy_helper(monkeypatch):
    class Items(list):
        pass

    value = Child(days=1)
    value.items = Items([1, 2])
    assert copy.deepcopy(value).items == value.items
    seen = []

    def current(items, memo):
        seen.append(items)
        return Items(items)

    monkeypatch.setattr(Items, "__deepcopy__", current, raising=False)
    result = copy.deepcopy(value)
    assert len(seen) == 1 and seen[0] is value.items
    assert type(result) is Child and result.days == 1
    assert result.items == [1, 2] and result.items is not value.items


def test_child_copy_keeps_the_current_helper_error_and_memo(monkeypatch):
    class Label:
        pass

    value = Child(days=1)
    value.label = Label()
    assert copy.deepcopy(value).label is not value.label
    marker = RuntimeError("current deepcopy helper failed")
    memo = {}

    def current(label, passed_memo):
        assert label is value.label and passed_memo is memo
        assert id(value) in memo and type(memo[id(value)]) is Child
        raise marker

    monkeypatch.setattr(Label, "__deepcopy__", current, raising=False)
    with pytest.raises(RuntimeError) as error:
        copy.deepcopy(value, memo)
    assert error.value is marker
