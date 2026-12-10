//! Python boundary methods for optional parserinfo integration.

pub(super) const SOURCE: &str = r####"from rstimes import errors
class _Boundary:
    @classmethod
    def from_parserinfo(cls, info):
        'Copy vocabulary and calendar-order flags from dateutil parserinfo.\n\nRequires optional python-dateutil; install rsTimes[dateutil] and restart Python.\n\nParameters\n----------\ninfo : dateutil.parser.parserinfo\n    An instance or real subclass supplying the vocabulary and ordering flags.\n    Custom parsing methods and internal parserinfo caches are not copied.\n\nReturns\n-------\nConfigs\n    An independent configuration using the imported rules.\n\nRaises\n------\nImportError\n    python-dateutil is not installed; install rsTimes[dateutil] and restart Python.\nTypeError\n    The source is not a parserinfo instance or a non-None vocabulary table\n    has an unsupported outer container, or an ordering flag is not a Python\n    bool or NumPy boolean scalar. Integers such as 0 and 1, text and other\n    truth-value objects are not accepted. The message identifies the field.\nConfigError\n    A token, mapped value or cross-table combination is invalid.\nOverflowError\n    A numeric configuration value exceeds the supported integer range.\n\nNotes\n-----\nJUMP, PERTAIN and UTCZONE accept list, tuple or set; TZOFFSET accepts dict.\nMONTHS, WEEKDAYS, HMS and AMPM accept list or tuple. Real subclasses of these\ncontainers are accepted. None leaves that table empty; it does not restore\nits default vocabulary. Other outer types, including generators and empty\ncontainers of the wrong type, raise TypeError before iteration.\n\nEach source table is read once in its established order. A string row is one\ncomplete alias. Existing alias collections, value ranges, case variants and\nconflict checks apply. The imported configuration does not depend on later\nchanges to the source. TZOFFSET values are UTC offsets in seconds.\n\nExamples\n--------\n>>> from dateutil.parser import parserinfo\n>>> from rstimes import Configs\n>>> cfg = Configs.from_parserinfo(parserinfo(dayfirst=True))\n>>> cfg.dayfirst\nTrue\n'
        try:
            if parserinfo is None:
                error = ImportError(
                    "dateutil integration requires python-dateutil; install rstimes[dateutil]"
                )
                # The normal failure boundary completes args with public context.
                error.msg = None
                raise errors._own_error(error, "info", info)
            if not issubclass(type(info), parserinfo):
                raise errors._own_error(TypeError("must be a dateutil.parser.parserinfo instance"), "info", info)
            def source(name, flag=False):
                try:
                    value = getattr(info, name)
                except Exception as error:
                    raise errors._location_error(errors._external_error(error), "", "reading info." + name)
                if not flag:
                    return value
                return _bool_option(value, "Configs.from_parserinfo", "info." + name)
            cfg = cls(yearfirst=source('yearfirst', True), dayfirst=source('dayfirst', True))
            cfg.clear_settings()
            def table(name, accepted, description, destination, conversion):
                value = source(name)
                if value is None:
                    return
                if not issubclass(type(value), accepted):
                    raise errors._own_error(TypeError("must be " + description + "; got " + errors._preview(value)), "info." + name, value)
                try:
                    incoming = conversion(value)
                except Exception as error:
                    raise errors._location_error(errors._external_error(error), "", "reading info." + name)
                try:
                    getattr(cfg, destination)(incoming)
                except Exception as error:
                    errors._raise_argument_context(error, "", "info." + name, value)
            def word(value):
                return str.__str__(value) if type(value) is not str and issubclass(type(value), str) else value
            def words(value):
                return {token if type(token) is str else word(token) for token in value}
            def offsets(value):
                # Retain the actual source dictionary-copy protocol once;
                # only then prepare keys for this library's destination table.
                incoming = dict(value)
                return {(token if type(token) is str else word(token)): number
                        for token, number in incoming.items()}
            def rows(value, offset):
                return {(token if type(token) is str else word(token)): i + offset for i, row in enumerate(value)
                        for token in ((row,) if issubclass(type(row), str) else row)}
            table('JUMP', (list, tuple, set), 'a list, tuple, set or None', 'set_jump', words)
            table('PERTAIN', (list, tuple, set), 'a list, tuple, set or None', 'set_pertain', words)
            table('UTCZONE', (list, tuple, set), 'a list, tuple, set or None', 'set_utc', words)
            table('TZOFFSET', (dict,), 'a dict or None', 'set_tzoffset', offsets)
            table('MONTHS', (list, tuple), 'a list, tuple or None', 'set_month', lambda v: rows(v, 1))
            table('WEEKDAYS', (list, tuple), 'a list, tuple or None', 'set_weekday', lambda v: rows(v, 0))
            table('HMS', (list, tuple), 'a list, tuple or None', 'set_hms', lambda v: rows(v, 0))
            table('AMPM', (list, tuple), 'a list, tuple or None', 'set_ampm', lambda v: rows(v, 0))
            return cfg
        except Exception as error:
            errors._raise_argument_context(error, "Configs.from_parserinfo", "arguments", None)
setattr(Configs, "from_parserinfo", vars(_Boundary)["from_parserinfo"])
"####;
