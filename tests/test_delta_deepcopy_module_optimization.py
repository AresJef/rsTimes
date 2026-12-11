"""Standard deepcopy uses live business hooks and the caller's memo."""
import copy

import pytest

from rstimes import Delta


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
