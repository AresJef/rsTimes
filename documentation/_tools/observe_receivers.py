"""Observe the public receiver of an example while retaining its expected output."""

import ast
import builtins
from collections import defaultdict
from contextlib import redirect_stdout
import doctest
from datetime import date, datetime, timedelta
from itertools import count
import inspect
import io
import json
import operator
import re
import sys
from types import (
    BuiltinFunctionType, FunctionType, MethodDescriptorType, MethodType, MethodWrapperType, ModuleType,
    WrapperDescriptorType,
)


CLASS_MODULES = {
    "Pldt": "rstimes.pldt", "Pddt": "rstimes.pddt", "Pydt": "rstimes.pydt",
    "Delta": "rstimes.delta", "Configs": "rstimes.parser",
    "RstimesError": "rstimes.errors", "ParseError": "rstimes.errors", "ConfigError": "rstimes.errors",
    "DependencyWarning": "rstimes.errors",
}
OPERATORS = {
    "Add": ("__add__", operator.add), "Sub": ("__sub__", operator.sub),
    "Mul": ("__mul__", operator.mul), "TrueDiv": ("__truediv__", operator.truediv),
    "FloorDiv": ("__floordiv__", operator.floordiv),
}
EXPR = "polars.expr.expr.Expr"
FRAME = "polars.dataframe.frame.DataFrame"
LAZY_FRAME = "polars.lazyframe.frame.LazyFrame"
QUERY_OWNERS = {FRAME, LAZY_FRAME, "polars.dataframe.group_by.GroupBy", "polars.lazyframe.group_by.LazyGroupBy"}
PROJECTIONS = {"select", "with_columns", "agg"}
KEEP_COLUMNS = {"lazy", "group_by", "sort", "filter", "slice", "head", "tail", "limit"}
NATIVE_SLOTS = (BuiltinFunctionType, MethodDescriptorType, WrapperDescriptorType)


def type_label(value):
    cls = value if isinstance(value, type) else type(value)
    return cls.__module__ + "." + cls.__qualname__


class Instrument(ast.NodeTransformer):
    def helper(self, helper, location, *arguments):
        call = ast.Call(ast.Name(helper, ast.Load()), list(arguments), [])
        return ast.copy_location(call, location)

    def visit_Call(self, node):
        target = node.func
        if isinstance(target, ast.Attribute):
            node.func = self.attribute(target, True)
        else:
            node.func = self.helper("_audit_callable", target, self.visit(target), ast.Constant(node.lineno))
        node.args = [self.visit(arg) for arg in node.args]
        node.keywords = [self.visit(arg) for arg in node.keywords]
        return node

    def attribute(self, node, invoked):
        return self.helper("_audit_attr", node, self.visit(node.value), ast.Constant(node.attr),
                           ast.Constant(invoked), ast.Constant(node.lineno))

    def visit_Attribute(self, node):
        return self.attribute(node, False) if isinstance(node.ctx, ast.Load) else self.generic_visit(node)

    def visit_BinOp(self, node):
        kind = "TrueDiv" if isinstance(node.op, ast.Div) else type(node.op).__name__
        if kind not in OPERATORS:
            return self.generic_visit(node)
        return self.helper("_audit_binary", node, self.visit(node.left), self.visit(node.right),
                           ast.Constant(kind), ast.Constant(node.lineno))


def loaded_member(module, name):
    package = sys.modules.get(module)
    return vars(package).get(name) if package is not None else None


def native_operator(candidates, declined, kind, left, right, conversion_error):
    """Attribute only known native protocols, without replaying an operand."""
    if kind not in {"Add", "Sub"}:
        return None
    forward = OPERATORS[kind][0]
    pydt = loaded_member("rstimes.pydt", "Pydt")
    delta = loaded_member("rstimes.delta", "Delta")
    numpy_date = loaded_member("numpy", "datetime64")
    numpy_duration = loaded_member("numpy", "timedelta64")
    relative = loaded_member("dateutil.relativedelta", "relativedelta")
    pandas_duration = loaded_member("pandas", "Timedelta")
    timestamp = loaded_member("pandas", "Timestamp")
    nat = loaded_member("pandas", "NaT")

    for index, (slot, receiver, _, _) in enumerate(candidates):
        if index in declined:
            continue
        reflected = receiver is right and left is not right
        operation = "__r" + forward[2:] if reflected else forward
        other = left if reflected else right
        bases = type(other).__mro__

        def original(cls):
            return (cls in type(receiver).__mro__
                    and slot is inspect.getattr_static(cls, operation, None))

        duration = timedelta in bases or numpy_duration in bases or relative in bases
        if original(pydt):
            if operation == "__rsub__":
                # Inherited datetime slot, not Pydt's date/string parser.
                return index if datetime in bases else None
            if duration or (kind == "Sub" and (date in bases or str in bases)):
                return index
            # Pydt decodes NumPy dates before declining addition.
            if numpy_date in bases and (kind == "Sub" or conversion_error):
                return index
            continue
        if original(delta):
            if delta in bases:
                if not reflected:
                    return index
                continue
            if duration or (nat is not None and other is nat):
                return index
            if (kind == "Add" or reflected) and (date in bases or numpy_date in bases):
                return index
            continue

        # Only known, unmodified host slots may be passed over. In particular
        # pandas Timedelta handles datetime addition but defers to Delta.
        if not reflected and delta in bases and any(original(cls) for cls in (
                date, datetime, timedelta, pandas_duration, timestamp, type(nat),
                numpy_date, numpy_duration)):
            continue
        if (not reflected and kind == "Add" and pydt in bases
                and (original(timedelta) or original(numpy_duration))):
            continue
        return None
    return None


class Observer:
    def __init__(self, inventory):
        self.inventory = set(inventory)
        self.events = set()
        self.phase = "visible"
        self.expression_ids = count(1)
        self.accessors = {}
        self.flows = {}
        self.columns = {}

    def owners(self, value):
        cls = value if isinstance(value, type) else type(value)
        for base in cls.__mro__:
            name = base.__name__
            module = sys.modules.get(CLASS_MODULES.get(name, ""))
            if module is not None and vars(module).get(name) is base:
                path = module.__name__ + "." + name if module.__name__ == "rstimes.errors" else "rstimes." + name
                yield path
        if type_label(value) in {"polars.series.series.Series", EXPR}:
            yield "polars." + cls.__name__

    def member(self, receiver, name):
        accessor = self.accessors.get(id(receiver))
        if accessor:
            _, path, actual = accessor
            return path + "." + name, actual
        if isinstance(receiver, ModuleType) and receiver.__name__.startswith("rstimes"):
            prefix = "rstimes.errors" if receiver.__name__ == "rstimes.errors" else "rstimes"
            return prefix + "." + name, receiver.__name__
        actual = type_label(receiver)
        for path in self.owners(receiver):
            member = path + "." + name
            if member in self.inventory:
                return member, actual
        return "", actual

    def record(self, path, receiver, effect, line, **details):
        if path in self.inventory:
            self.events.add((path, receiver, effect, line, tuple(sorted(details.items()))))

    def creation(self, path, actor, line, effect):
        if not path.startswith("polars.Expr.pldt."):
            self.record(path, actor, effect, line)
            return set()
        origin = (path, actor, line, next(self.expression_ids), self.phase)
        self.record_origin(origin, effect)
        return {origin}

    def record_origin(self, origin, effect, **details):
        entry, actor, line, number, phase = origin
        self.record(entry, actor, effect, line, expression_id=number, origin_phase=phase, **details)

    def flow(self, item, seen=None):
        if seen is None:
            seen = set()
        if id(item) in seen:
            return set()
        if type(item) in {tuple, list}:
            seen.add(id(item))
            return set().union(*(self.flow(value, seen) for value in item))
        if type(item) is dict:
            seen.add(id(item))
            return set().union(*(self.flow(value, seen) for value in item.values()))
        return self.flows.get(id(item), (None, set()))[1]

    def register_output(self, result, identities):
        if identities and type_label(result).startswith("polars.expr."):
            self.flows[id(result)] = (result, identities)

    def projection(self, source, args, kwargs):
        positional = []
        for item in args:
            positional.extend(item if type(item) in {list, tuple} else (item,))
        projected = {}
        for named, expr in [(None, item) for item in positional] + list(kwargs.items()):
            if type(expr) is str:
                output, roots = expr, (expr,)
            elif type_label(expr) == EXPR:
                meta = expr.meta
                try:
                    if meta.has_multiple_outputs():
                        return None
                    output, roots = (meta.output_name(raise_if_undetermined=False) if named is None else named,
                                     meta.root_names())
                except sys.modules["polars"].exceptions.PolarsError:
                    return None
                if output is None:
                    return None
            elif type_label(expr) == "polars.series.series.Series":
                output, roots = expr.name, ()
            else:
                return None
            projected[output if named is None else named] = self.projection_origins(source, expr, roots)
        return projected

    def projection_origins(self, source, expr, roots):
        return self.flow(expr).union(*(source.get(root, set()) for root in roots))

    def materialized_column(self, frame, column, origin, action):
        self.record_origin(origin, action)

    def query(self, function, receiver, name, args, kwargs):
        incoming = self.columns.get(id(receiver), (None, {}))[1]
        if not incoming and not self.flow((args, kwargs)):
            return function(*args, **kwargs)
        if name in PROJECTIONS:
            projected = self.projection(incoming, args, kwargs)
            columns = {} if projected is None else (incoming | projected if name == "with_columns" else projected)
        else:
            columns = incoming

        try:
            result = function(*args, **kwargs)
        except Exception as error:
            if name in {"select", "collect", "collect_schema"} and type_label(error) == "polars.exceptions.ComputeError":
                plugin = re.match(r"the plugin failed with message: Expr\.pldt\.(\w+):", str(error))
                if plugin:
                    entry = "polars.Expr.pldt." + plugin[1]
                    matching = {origin for origins in columns.values() for origin in origins if origin[0] == entry}
                    if len(matching) == 1:
                        self.record_origin(matching.pop(), name + "-raises", exception=type(error).__name__)
            raise

        columns = {column: origins for column, origins in columns.items() if origins}
        materialized = type_label(result) == FRAME
        if name == "collect_schema":
            for column in result:
                for origin in columns.get(column, ()):
                    self.materialized_column(result, column, origin, name)
            return result
        if columns and not materialized:
            self.columns[id(result)] = (result, columns)
        if materialized and result.height and name in {"select", "collect"}:
            for column in result.columns:
                for origin in columns.get(column, ()):
                    self.materialized_column(result, column, origin, name)
        return result

    def wrapped(self, function, receiver, name, path, actor, line):
        def observed(*args, **kwargs):
            if actor in QUERY_OWNERS and name in PROJECTIONS | KEEP_COLUMNS | {"collect", "collect_schema"}:
                return self.query(function, receiver, name, args, kwargs)
            flow = self.flow((receiver, args, kwargs))
            try:
                result = function(*args, **kwargs)
            except Exception as error:
                self.record(path, actor, "raises", line, exception=type(error).__name__)
                raise
            own = self.creation(path, actor, line, "called")
            self.register_output(result, own | flow)
            return result
        return observed

    def attribute(self, receiver, name, invoked, line):
        value = getattr(receiver, name)
        path, actor = self.member(receiver, name)
        if name == "pldt":
            if actor == EXPR:
                root = "polars.Expr.pldt"
            elif actor == "polars.series.series.Series" or path == "rstimes.Pldt.pldt":
                root = "polars.Series.pldt"
            else:
                root = ""
            if root:
                self.accessors[id(value)] = (value, root, actor)
                self.record(root, actor, "read", line)
                if flow := self.flow(receiver):
                    self.flows[id(value)] = (value, flow)
        elif path in {"rstimes.Pddt.pddt", "rstimes.Pldt.dt", "rstimes.Pldt.plot", "rstimes.Pldt.ext"}:
            self.accessors[id(value)] = (value, path, actor)

        if invoked and callable(value):
            if isinstance(value, type) or isinstance(receiver, ModuleType):
                return self.callable(value, line)
            if path in self.inventory or actor.startswith("polars."):
                return self.wrapped(value, receiver, name, path, actor, line)
        else:
            own = self.creation(path, actor, line, "read")
            self.register_output(value, own | self.flow(receiver))
        return value

    def constructor(self, cls, path, line):
        actor = type_label(cls)

        def observed(*args, **kwargs):
            self.record(path, actor, "constructor", line)
            if inspect.getattr_static(type(cls), "__call__") is not type.__call__:
                return cls(*args, **kwargs)

            name = path.rsplit(".", 1)[-1]
            owner = vars(sys.modules[CLASS_MODULES[name]])[name]
            methods = {}
            native = set()
            for member in ("__new__", "__init__"):
                descriptor = vars(owner).get(member)
                target = descriptor.__func__ if isinstance(descriptor, staticmethod) else descriptor
                if isinstance(target, FunctionType):
                    methods[target.__code__] = member
                elif isinstance(target, NATIVE_SLOTS) and inspect.getattr_static(cls, member) is descriptor:
                    native.add(member)

            def observe_slot(frame, event, arg):
                if event != "call" or frame.f_code not in methods:
                    return
                member = methods[frame.f_code]
                first_argument = frame.f_locals.get(frame.f_code.co_varnames[0])
                if (member == "__new__" and first_argument is cls
                        or member == "__init__" and type(first_argument) is cls):
                    self.record(path + "." + member, actor, "constructor", line)

            # type.__call__ enters the native allocator first. Returning an
            # exact instance through it also completes the effective init slot.
            if "__new__" in native:
                self.record(path + ".__new__", actor, "constructor", line)
            if methods:
                previous = sys.getprofile()
                sys.setprofile(observe_slot)
                try:
                    result = cls(*args, **kwargs)
                finally:
                    sys.setprofile(previous)
            else:
                result = cls(*args, **kwargs)
            if "__init__" in native and type(result) is cls:
                self.record(path + ".__init__", actor, "constructor", line)
            return result

        return observed

    def callable(self, value, line):
        if value is builtins.getattr:
            return self.named_attribute
        if isinstance(value, type):
            path = next(iter(self.owners(value)), "")
            if path in self.inventory:
                return self.constructor(value, path, line)
            return value
        if not isinstance(value, (BuiltinFunctionType, FunctionType, MethodType, MethodWrapperType)):
            return value
        host = getattr(value, "__self__", None)
        name = value.__name__
        if host is not None and host is not builtins:
            path, actor = self.member(host, name)
            if path in self.inventory or actor.startswith("polars."):
                return self.wrapped(value, host, name, path, actor, line)
        for module_name in ("rstimes", "rstimes.parser", "rstimes.pydt"):
            module = sys.modules.get(module_name)
            if module is not None and vars(module).get(name) is value:
                if name in {"parse", "parse_str"}:
                    return self.parser_call(value, module_name, line)
                self.record("rstimes." + name, module_name, "called", line)
                break
        return value

    def parser_call(self, function, module_name, line):
        def observed(*args, **kwargs):
            try:
                result = function(*args, **kwargs)
            except Exception as error:
                self.record("rstimes." + function.__name__, module_name, "raises", line,
                            exception=type(error).__name__)
                raise
            supplied = inspect.signature(function).bind(*args, **kwargs).arguments.get("dtclass")
            details = {}
            if isinstance(supplied, type):
                details["dtclass"] = "type"
                if supplied is not datetime and issubclass(supplied, datetime) and type(result) is supplied:
                    details["result"] = "requested-subclass"
            elif callable(supplied):
                details["dtclass"] = "callable"
                if result is None:
                    details["result"] = "None"
            self.record("rstimes." + function.__name__, module_name, "called", line, **details)
            return result
        return observed

    def named_attribute(self, receiver, name, *default):
        # A caller can use getattr for discovery without invoking the result.
        try:
            return self.attribute(receiver, name, False, 0)
        except AttributeError:
            if default:
                return default[0]
            raise

    def binary(self, left, right, kind, line):
        name, execute = OPERATORS[kind]
        reverse = "__r" + name[2:]
        candidates = []
        for receiver, operation in ((left, name), (right, reverse)):
            path, actor = self.member(receiver, operation)
            self.record(path, actor, "operator-candidate", line)
            if operation == reverse and type(left) is type(right):
                continue
            slot = inspect.getattr_static(type(receiver), operation, None)
            if slot is not None:
                candidates.append((slot, receiver, path, actor))

        tracked = any(path in self.inventory for _, _, path, _ in candidates)
        if (len(candidates) == 2 and type(left) in type(right).__mro__[1:]
                and candidates[1][0] is not inspect.getattr_static(type(left), reverse, None)):
            candidates.reverse()

        # Match both operands before locals can be rebound. A native slot may
        # call the reflected method with a converted argument during delegation.
        watched = []
        for index, (slot, receiver, _, _) in enumerate(candidates):
            if tracked and isinstance(slot, FunctionType):
                other = right if receiver is left else left
                watched.append((slot.__code__, receiver, other, index))
        winner = None
        declined = set()

        def called(frame, event, arg):
            nonlocal winner
            if frame.f_back is not caller:
                return
            if event == "return" and winner is not None and arg is NotImplemented:
                declined.add(winner)
                winner = None
            if event != "call":
                return
            for code, receiver, other, index in watched:
                if code is not frame.f_code:
                    continue
                local = frame.f_locals
                names = code.co_varnames
                if code.co_argcount >= 2:
                    first, second = local[names[0]], local[names[1]]
                elif code.co_flags & inspect.CO_VARARGS:
                    args = local[names[code.co_argcount + code.co_kwonlyargcount]]
                    if code.co_argcount == 1 and args:
                        first, second = local[names[0]], args[0]
                    elif code.co_argcount == 0 and len(args) >= 2:
                        first, second = args[:2]
                    else:
                        continue
                else:
                    continue
                if first is receiver and second is other:
                    winner = index
                    break

        unsupported = False
        conversion_error = False
        if watched:
            caller = sys._getframe()
            previous = sys.getprofile()
            sys.setprofile(called)
        try:
            result = execute(left, right)
        except (ValueError, OverflowError):
            conversion_error = True
            raise
        except TypeError as error:
            # A TypeError raised inside an operand (including a timezone
            # callback) is different from CPython exhausting both slots.
            unsupported = (type(error) is TypeError and error.__traceback__.tb_next is None
                           and len(error.args) == 1 and type(error.args[0]) is str
                           and error.args[0].startswith("unsupported operand type(s) for "))
            raise
        finally:
            if watched:
                sys.setprofile(previous)
                del caller
            if tracked and winner is None and not unsupported:
                winner = native_operator(candidates, declined, kind, left, right, conversion_error)
            if winner is not None:
                _, _, path, actor = candidates[winner]
                self.record(path, actor, "operator", line)
        self.register_output(result, self.flow((left, right)))
        return result

    def bindings(self):
        return {"_audit_attr": self.attribute, "_audit_callable": self.callable, "_audit_binary": self.binary}

    def observations(self):
        return [dict(entry=path, receiver=actor, effect=effect, line=line, **dict(details))
                for path, actor, effect, line, details in sorted(self.events)]


def rewrite(code, file, mode):
    return ast.fix_missing_locations(Instrument().visit(ast.parse(code, file, mode)))


def visible(source, observer, filename, expected_error, checks=""):
    module = ModuleType("__main__")
    sys.modules["__main__"] = module
    scope = vars(module)
    scope.update(observer.bindings())
    stdout = io.StringIO()
    exception, message = None, None
    try:
        with redirect_stdout(stdout):
            exec(compile(rewrite(source, filename, "exec"), filename, "exec"), scope)
    except Exception as error:
        caught = error
        exception, message = type(error).__name__, str(error)
    printed = stdout.getvalue().rstrip("\n")
    if exception is not None and exception == expected_error:
        printed = "\n".join(part for part in (printed, f"{exception}: {message}") if part)
    uses = [dict(event, phase="visible") for event in observer.observations()]
    observer.events.clear()
    if checks and expected_error == exception:
        if exception:
            scope["example_error"] = caught
        observer.phase = "checks"
        tree = rewrite(checks, filename + ":checks", "exec")
        ast.increment_lineno(tree, len(source.splitlines()) + 1)
        with redirect_stdout(io.StringIO()):
            exec(compile(tree, filename, "exec"), scope)
        uses.extend(dict(event, phase="checks") for event in observer.observations())
    return {"output": printed, "exception": exception, "uses": uses}


def contracts(groups, observer, filename):
    scope = {"__name__": "__rstimes_documentation_example__", **observer.bindings()}
    results = {}
    for name, code in groups.items():
        observer.events.clear()
        runner = doctest.DocTestRunner()
        log = io.StringIO()
        test = doctest.DocTestParser().get_doctest(code, scope, name, filename, 0)
        for example in test.examples:
            example.source = ast.unparse(rewrite(example.source, filename, "single")) + "\n"
        verdict = runner.run(test, out=log.write, clear_globs=False)
        scope.update(test.globs)
        results[name] = {"attempted": verdict.attempted, "failures": verdict.failed,
                         "errors": log.getvalue()[:5000], "uses": observer.observations()}
    return results


if __name__ == "__main__":
    config = json.load(sys.stdin)
    observer = Observer(config["inventory"])
    filename = config["filename"]
    if "code" in config:
        result = visible(config["code"], observer, filename, config.get("raises"), config.get("checks", ""))
    else:
        result = contracts(config["contracts"], observer, filename)
    print(json.dumps(result, ensure_ascii=False))
