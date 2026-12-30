# Configure parsing rules with Configs

Use `Configs` whenever your date strings use day-first ordering, domain-specific month or weekday names, office timezone labels, or exact IANA region names.

---

## Choose date order (`yearfirst` and `dayfirst`)

Set `yearfirst` and `dayfirst` when constructing `Configs`. Both flags are read-only on the instance; pass `yearfirst` or `dayfirst` directly to any parse call for a **one-off override** without changing `cfg` (boolean options accept `bool` and NumPy boolean scalars only, rejecting integers such as `1` with `TypeError`):

(configs-use-day-first)=
```python
from rstimes import Configs, parse_str

rules = Configs(yearfirst=False, dayfirst=True)
value = parse_str("01/02/2024", cfg=rules)
print(value.date())
```

**Output**

```text
2024-02-01
```

Call `rules.order_hint()` to inspect the active order (`"Y/M/D"`, `"Y/D/M"`, `"M/D/Y"`, or `"D/M/Y"`). To make a different permanent order, allocate a second `Configs(...)` instance.

---

## Customize parser vocabularies

Add custom words with `add_*`, remove one word with `del_*` (returns `True` if removed), or replace an entire table with `set_*` (pass an empty container to clear a table, or `None` to restore its defaults):

(configs-add-month-word)=
```python
from rstimes import Configs, parse_str

rules = Configs()
rules.add_month("harvest", 10)
value = parse_str("7 harvest 2024", cfg=rules)
print(value.date())
```

**Output**

```text
2024-10-07
```

Each vocabulary table maps tokens to one parser role:

| Table | Meaning of entries |
| --- | --- |
| `jump` | Separator or noise words that can be skipped (may overlap other tables). |
| `pertain` | Linking words such as `"of"`. |
| `utc` | Labels treated as UTC. |
| `tzoffset` | Fixed UTC offsets in integer seconds (`add_tzoffset` accepts `hours`, `minutes`, `seconds`, bounded to `[-86399, 86399]` seconds). |
| `tzone` | Exact IANA region names (for example `"America/New_York"`, bounded to 128 UTF-8 bytes total and 64 bytes per segment). |
| `month` | Month names mapped to `1..12` (January = `1`). |
| `weekday` | Weekday names mapped to `0..6` (Monday = `0`). |
| `hms` | Clock unit words mapped to `0` (hour), `1` (minute), `2` (second). |
| `ampm` | Meridiem words mapped to `0` (AM) or `1` (PM). |

Reading a table property (such as `rules.month`) returns an independent copy of that dictionary (mutating the returned dictionary does not affect the original `Configs` instance)—always update a `Configs` object through its `add_*`, `del_*`, and `set_*` methods. Ordinary vocabulary matches lowercase, uppercase, and title-case forms automatically, while `tzone` requires exact IANA spelling. Integer table codes accept `int` and `__index__` objects and reject `bool` and floats with `TypeError`.

---

## Register fixed-offset labels and regional timezones

Use `add_tzoffset` for labels with a constant offset year-round, and `add_tzone` for IANA regions that observe daylight-saving transitions:

(configs-fixed-offset-alias)=
```python
from rstimes import Configs, parse_str

rules = Configs()
rules.add_tzoffset("desktime", hours=8, minutes=30)
value = parse_str(
    "2024-01-01 09:00 desktime",
    cfg=rules, ignoretz=False,
)
print(value.isoformat())
```

**Output**

```text
2024-01-01T09:00:00+08:30
```

If a string contains both a registered regional zone and a fixed offset, the regional zone supplies the timezone. In `strptime` format strings, `%Z` matches names from the effective `Configs` while `%z` reads numeric offsets.

---

## Clear, reset, and separate `ConfigError`, `ParseError`, and `RuntimeError`

`clear_settings()` empties every vocabulary table, and `reset_settings()` restores all default tables. Neither changes `yearfirst` or `dayfirst`—create a new `Configs` instance to change the date order:

(configs-reset-vocabulary)=
```python
from rstimes import Configs

rules = Configs(yearfirst=False, dayfirst=True)
rules.add_month("harvest", 10)
rules.reset_settings()
print(rules.order_hint())
print(rules.month.get("harvest"))
```

**Output**

```text
D/M/Y
None
```

Three different exceptions tell you what went wrong and what to do next:

| Exception | When it happens | Recovery |
| --- | --- | --- |
| **`ConfigError`** | Registering a conflicting word across distinct semantic tables, an empty/invalid token, or an out-of-range offset in `add_*` / `set_*`. | Fix the rule; failed mutations are atomic and leave the previous `Configs` tables untouched. |
| **`ParseError`** | Parsing fails on text (including an unavailable registered timezone name in `tzone`). | Catch `ParseError` before `ValueError`, verify the text or registered timezone data, and re-run. |
| **`RuntimeError`** | A thread edits `Configs` while another thread reads or edits the same instance concurrently. | Finish all mutations before sharing a `Configs`, guard writes externally, or make per-thread copies beforehand with `copy.copy(cfg)`. |

---

## Copy, save with `pickle`, and understand read versus freeze timing

### Copy independently for different feeds

Both `copy.copy` and `copy.deepcopy` return an independent editable `Configs` instance (`Configs` has no `.copy()` method), so editing one never affects the other:

(configs-copy-month-mapping)=
```python
from copy import copy

from rstimes import Configs, parse_str

source = Configs()
source.add_month("harvest", 10)
trial = copy(source)
trial.add_month("harvest", 2)
print(parse_str("7 harvest 2024", cfg=source).date())
print(parse_str("7 harvest 2024", cfg=trial).date())
```

**Output**

```text
2024-10-07
2024-02-07
```

### Persist rules with `pickle`

Use standard `pickle` to save and restore a `Configs` object (unpickle only trusted data):

(configs-restore-rules)=
```python
import pickle

from rstimes import Configs

rules = Configs(yearfirst=False, dayfirst=True)
rules.add_month("harvest", 10)
saved = pickle.dumps(rules)
restored = pickle.loads(saved)
print(restored.order_hint())
print(restored.month["harvest"])
```

**Output**

```text
D/M/Y
10
```

`Configs` pickles a version 2 snapshot containing the two order flags, eight vocabulary tables, and registered `tzone` region names. Older version 1, legacy, or malformed snapshots raise `ValueError` or `TypeError` on load without modifying the target configuration.

### Live reads versus frozen Polars `Expr` snapshots

When your changes take effect depends on whether you run an eager call or build a lazy Polars expression:

- **Eager calls (`parse_str`, `parse`, `parse_to_epoch`, `Pydt.parse`, `Pddt.parse`, `Pldt.parse`, `Series.pldt.parse`)**: read the live `Configs` state at call time. Concurrent read-only parsing on a shared `Configs` is thread-safe (including first-use cache initialization), whereas concurrent mutation and reading can raise `RuntimeError`—finish edits before publishing to threads, or copy with `copy.copy(cfg)` beforehand. See [Free-threaded Python](../compatibility/free-threaded.md).
- **Polars `Expr.pldt`**: freezes an immutable snapshot of `Configs` at **expression creation time**, so worker threads execute with zero Python interaction. Editing `Configs` afterward never changes an already-built expression—rebuild the expression if you want new rules to apply. See [Polars expressions](expressions.md) and the [Parser API reference](../api/reference/rstimes/parser/index.rst).
