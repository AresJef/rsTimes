"""Business state, reduction and real slot name protocols."""
import copy
import pickle
import pytest
from rstimes import Pddt, Pldt
from rstimes._core.protocol import definition

pytestmark = [pytest.mark.pandas, pytest.mark.polars]


BASES = (Pddt, Pldt)
OPERATIONS = (
    ("copy", copy.copy),
    ("deepcopy", copy.deepcopy),
    ("named_copy", lambda value: value.copy()),
    ("named_deepcopy", lambda value: value.copy(deep=True)),
    ("reduce_ex4", lambda value: value.__reduce_ex__(4)),
    ("reduce_ex5", lambda value: value.__reduce_ex__(5)),
    ("pickle", lambda value: pickle.loads(pickle.dumps(value))),
)


def business_type(base, mode, visits, calls):
    enabled = False

    class Meta(type(base)):
        @property
        def __mro__(cls):
            visits.append("mro")
            if mode == "mro_raises":
                raise RuntimeError("display MRO must not run")
            if mode == "mro_hides_child":
                return type.__dict__["__mro__"].__get__(base)
            return type.__dict__["__mro__"].__get__(cls)

        @property
        def __dict__(cls):
            if not enabled:
                # ABCMeta is allowed to read its new class during creation.
                # Only library protocol discovery is under test here.
                return type.__dict__["__dict__"].__get__(cls)
            visits.append("dict")
            if mode == "dict_raises":
                raise RuntimeError("display dictionary must not run")
            if mode == "dict_hides_hook":
                return {"application_metadata": True}
            return type.__dict__["__dict__"].__get__(cls)

    class Business(base, metaclass=Meta):
        def __reduce__(self):
            calls.append("actual_reduce")
            return str, ("chosen business result",)

    enabled = True
    return Business


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("mode", (
    "display_control", "mro_raises", "mro_hides_child",
    "dict_raises", "dict_hides_hook",
))
@pytest.mark.parametrize("label,operation", OPERATIONS, ids=[item[0] for item in OPERATIONS])
def test_real_reduction_cannot_be_replaced_by_metaclass_display(base, mode, label, operation):
    visits, calls = [], []
    business = business_type(base, mode, visits, calls)
    value = business(["2024-01-01"])
    visits.clear()
    result = operation(value)
    expected = (str, ("chosen business result",)) if label.startswith("reduce_ex") else "chosen business result"
    assert result == expected
    assert calls == ["actual_reduce"]
    assert visits == []


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("mode", ("mro_raises", "dict_hides_hook"))
def test_definition_reads_live_class_changes_without_a_metadata_cache(base, mode):
    visits, calls = [], []
    business = business_type(base, mode, visits, calls)
    original = type.__dict__["__dict__"].__get__(business)["__reduce__"]
    visits.clear()
    assert definition(business, "__reduce__") is original

    def replacement(self):
        calls.append("replacement")
        return str, ("live replacement",)

    business.__reduce__ = replacement
    assert definition(business, "__reduce__") is replacement
    value = business(["2024-01-01"])
    assert copy.copy(value) == "live replacement"
    assert calls == ["replacement"] and visits == []


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("deep", (False, True))
def test_default_state_copy_preserves_business_aliases(base, deep):
    class Business(base):
        __slots__ = ("business_slot",)

    value = Business(["2024-01-01", None], name="dates")
    shared = [value]
    value.business_slot = shared
    value.business = shared
    result = value.copy(deep=deep)
    assert type(result) is Business and result is not value
    assert result.name == "dates"
    assert result.business is result.business_slot
    assert (result.business is shared) is (not deep)
    assert result.business[0] is (result if deep else value)


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("deep", (False, True))
def test_actual_object_state_protocol_failure_is_preserved(base, deep):
    original = LookupError("copyreg actual slot discovery failure")

    class Meta(type(base)):
        @property
        def __mro__(cls):
            raise original

    class Business(base, metaclass=Meta):
        __slots__ = ("business_slot",)

    value = Business(["2024-01-01"])
    value.business_slot = "value"
    # object.__getstate__ delegates slot discovery to copyreg._slotnames.
    # Its real external exception is not a failed static-definition lookup.
    with pytest.raises(LookupError) as caught:
        value.copy(deep=deep)
    assert caught.value is original


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("deep", (False, True))
def test_real_state_descriptors_remain_bound_normally(base, deep):
    visits, calls = [], []

    class Meta(type(base)):
        @property
        def __mro__(cls):
            visits.append("display_mro")
            raise AssertionError("display MRO must not run")

    class Business(base, metaclass=Meta):
        @property
        def __getstate__(self):
            def get():
                calls.append("get")
                return {"application": self.application}
            return get

        @property
        def __setstate__(self):
            def set_state(state):
                calls.append("set")
                self.application = state["application"]
            return set_state

    value = Business(["2024-01-01"])
    value.application = ["business"]
    result = value.copy(deep=deep)
    assert type(result) is Business and calls == ["get", "set"]
    assert result.application == ["business"] and visits == []
    assert (result.application is value.application) is (not deep)


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("hook", ("__getstate__", "__setstate__"))
@pytest.mark.parametrize("deep", (False, True))
def test_actual_state_descriptor_failure_keeps_its_exception(base, hook, deep):
    original = LookupError("actual state failure")
    calls = []

    class Business(base):
        pass

    def descriptor(self):
        def fail(*args):
            calls.append(hook)
            raise original
        return fail

    setattr(Business, hook, property(descriptor))
    value = Business(["2024-01-01"])
    value.application = ["business"]
    with pytest.raises(LookupError) as caught:
        value.copy(deep=deep)
    assert caught.value is original and calls == [hook]


def _set_recipe_state(target, state):
    target.update(state)
    target["setter"] = "called by pickle"


@pytest.mark.parametrize("base", BASES)
def test_six_item_recipe_preserves_distinct_copy_and_pickle_protocols(base):
    calls = []

    class Recipe:
        def __reduce_ex__(self, protocol):
            return dict, (), {"application": 42}, None, None, _set_recipe_state

    class Business(base):
        def __reduce_ex__(self, protocol):
            calls.append(protocol)
            return Recipe().__reduce_ex__(protocol)

    value = Business(["2024-01-01"])
    for operation, reference in (
        (copy.copy, copy.copy),
        (copy.deepcopy, copy.deepcopy),
        (lambda item: item.copy(), copy.copy),
        (lambda item: item.copy(deep=True), copy.deepcopy),
    ):
        with pytest.raises(TypeError) as expected:
            reference(Recipe())
        with pytest.raises(TypeError) as caught:
            operation(value)
        assert str(caught.value) == str(expected.value)
    assert calls == [4] * 4
    assert pickle.loads(pickle.dumps(value, protocol=5)) == {
        "application": 42, "setter": "called by pickle",
    }
    assert calls == [4, 4, 4, 4, 5]


@pytest.mark.parametrize("base", BASES)
@pytest.mark.parametrize("deep", (False, True))
def test_string_recipe_returning_source_preserves_name_and_rejects_renaming(base, deep):
    calls = []

    class Business(base):
        def __reduce_ex__(self, protocol):
            calls.append(protocol)
            return "application_identity"

    value = Business(["2024-01-01"], name="source")
    assert value.copy(deep=deep) is value
    with pytest.raises(ValueError, match="cannot be renamed"):
        value.copy(name="different", deep=deep)
    assert value.name == "source" and calls == [4, 4]


class SlotName(str):
    pass


class PretendText:
    @property
    def __class__(self):
        return str


@pytest.fixture(params=("Pddt", "Pldt"))
def series_class(request):
    pytest.importorskip({"Pddt": "pandas", "Pldt": "polars"}[request.param])
    import rstimes

    return getattr(rstimes, request.param)


@pytest.mark.parametrize("bad_key", [11, PretendText()], ids=("int", "pretend-str"))
def test_default_slot_name_prevalidation_is_atomic(series_class, bad_key):
    value = series_class([7], unit="ns", name="stamp")
    with pytest.raises(TypeError, match="slot names must be strings"):
        value.__setstate__(({"business": "changed"}, {"allowed": 1, bad_key: 2}))
    assert not hasattr(value, "business") and not hasattr(value, "allowed")
    assert value.name == "stamp" and value[0].isoformat().startswith("1970-01-01")


def test_true_slot_name_and_user_setter_remain_real_protocols(series_class):
    marker = LookupError("actual business setter")
    trace = []

    class Business(series_class):
        def __setattr__(self, name, value):
            if name == "allowed":
                trace.append((name, value))
            if name == "raise_here":
                raise marker
            super().__setattr__(name, value)

    value = Business([7], unit="ns", name="stamp")
    with pytest.raises(LookupError) as observed:
        value.__setstate__(({"business": 1}, {SlotName("allowed"): 2, "raise_here": 3}))
    assert observed.value is marker and trace == [("allowed", 2)]
    assert value.business == 1 and value.allowed == 2 and value.name == "stamp"
