# Configure parsing rules with Configs

Use `Configs` whenever your date strings use day-first ordering, domain-specific month or weekday names, office timezone labels, or exact IANA region names.

---

## Choose date order (`yearfirst` and `dayfirst`)

Set `yearfirst` and `dayfirst` when constructing `Configs`. Both flags are read-only on the instance; pass `yearfirst` or `dayfirst` directly to a parse call when you want a one-off override.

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

Call `rules.order_hint()` to inspect the active order (`"Y/M/D"`, `"Y/D/M"`, `"M/D/Y"`, or `"D/M/Y"`).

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
| `tzoffset` | Fixed UTC offsets in integer seconds (`add_tzoffset` accepts `hours`, `minutes`, `seconds`). |
| `tzone` | Exact IANA region names (for example `"America/New_York"`). |
| `month` | Month names mapped to `1..12` (January = `1`). |
| `weekday` | Weekday names mapped to `0..6` (Monday = `0`). |
| `hms` | Clock unit words mapped to `0` (hour), `1` (minute), `2` (second). |
| `ampm` | Meridiem words mapped to `0` (AM) or `1` (PM). |

Reading a table property (such as `rules.month`) returns an independent snapshot—always mutate a `Configs` object through its `add_*`, `del_*`, and `set_*` methods. Ordinary vocabulary matches lowercase, uppercase, and title-case forms automatically, while `tzone` requires exact IANA spelling. Integer table codes reject `bool`.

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

## Clear, reset, and guard against conflicts

`clear_settings()` empties every vocabulary table, and `reset_settings()` restores all default tables. Neither changes `yearfirst` or `dayfirst`—create a new `Configs` instance to change the date order.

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

Conflicting words across distinct semantic tables raise `ConfigError`, and any failed `set_*` or `add_*` call leaves the previous configuration unchanged (atomic failure).

---

## Copy, save with `pickle`, and share across threads

### Copy independently for different feeds

Both `copy.copy` and `copy.deepcopy` return an independent editable `Configs` instance, so editing one never affects the other:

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

### Share safely across threads and Polars expressions

- **Free-threaded & multi-threaded Python**: Finish all `add_*`/`del_*`/`set_*` edits before publishing a `Configs` instance to worker threads, synchronize external edits, or make independent copies beforehand with `copy.copy(cfg)` (`Configs` has no `.copy()` method). Concurrent read-only parsing on a shared `Configs` is thread-safe (including first-use cache initialization), whereas overlapping edits or concurrent mutation and reading on the same instance can conflict or raise `RuntimeError`—do not rely on `RuntimeError` to detect every race. See [Free-threaded Python](../compatibility/free-threaded.md).
- **Polars `Expr.pldt`**: Expression methods capture a snapshot of `Configs` when the expression is constructed; editing `Configs` later does not alter an already-built expression. See [Polars expressions](expressions.md) and the [Parser API reference](../api/reference/rstimes/parser/index.rst).
