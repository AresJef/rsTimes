"""Check test discovery, execution and evidence in the current working tree."""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tomllib

if __name__ == "__main__" and (not __debug__ or os.environ.get("PYTHONOPTIMIZE")):
    raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from verify_rust_tests import packages
finally:
    sys.path.pop(0)

ROOT = Path(__file__).resolve().parents[1]
# Keep lifetimes intact. A character literal must include its closing quote.
RUST_TOKEN = re.compile(
    r'//[^\n]*|/\*|\b[bc]?r(#*)".*?"\1|"(?:\\.|[^"\\])*"|'
    r"'(?:\\(?:u\{[0-9a-fA-F_]+\}|x[0-9a-fA-F]{2}|.)|[^'\\\n])'", re.S)
ATTRIBUTE = re.compile(r"#\s*\[\s*(test|ignore)\b[^\]]*\]")
EMPTY = re.compile(
    r"(?:\s*#\s*\[[^\]]*\])*\s*(?:pub(?:\s*\([^)]*\))?\s+)?"
    r"fn\s+\w+\s*\([^)]*\)[^{;]*\{[;\s]*(?:return[;\s]*)?\}")
BATCH = re.compile(r"(?:^|_)(?:wave[a-z0-9]*|s\d+[a-z]?|(?:item|issue|ticket|task|pr|rv|doc|b|p|w)[_-]?\d+[a-z]?)(?:_|$)", re.I)
MARKERS = {"core", "polars", "pandas", "dateutil", "arrow", "oracle", "heavy", "free_threaded", "narrow_probe"}


def rust_code(source: str) -> str:
    parts = []
    start = 0
    while match := RUST_TOKEN.search(source, start):
        parts.append(source[start:match.start()])
        end = match.end()
        if match.group() == "/*":
            depth = 1
            while depth:
                token = re.search(r"/\*|\*/", source[end:])
                if not token:
                    raise ValueError("Unclosed Rust block comment")
                depth += 1 if token.group() == "/*" else -1
                end += token.end()
        parts.append(re.sub(r"[^\n]", " ", source[match.start():end]))
        start = end
    return "".join(parts) + source[start:]


def check_rust(root, emit):
    for package in packages(root).values():
        for target in package["targets"]:
            emit(target, 1, "RST01", "为集成测试添加独立执行与收据")
        library = package["library"]
        total = 0
        for path in library.parent.rglob("*.rs"):
            source = rust_code(path.read_text(encoding="utf-8"))
            for match in ATTRIBUTE.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                if match[1] == "ignore":
                    emit(path, line, "RST02", "移除 ignore 并执行测试")
                else:
                    total += 1
                    if EMPTY.match(source, match.end()):
                        emit(path, line, "RST03", "补充测试体或委托真实校验")
        if not total or not library.is_file():
            emit(library, 1, "RST01", "恢复库入口和可发现的单元测试")

    workflow = root / ".github/workflows/build.yml"
    if not workflow.exists():
        emit(workflow, 1, "RST04", "恢复 rust 作业")
        return
    job = False
    run_indent = None
    profiles = set()
    for line, raw in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if re.match(r"^  [\w-]+:", raw):
            job = raw.strip() == "rust:"
            run_indent = None
        if not job:
            continue
        command = raw.strip()
        if command.startswith(("run:", "- run:")):
            command = command.partition(":")[2].strip()
            run_indent = len(raw) - len(raw.lstrip())
        elif run_indent is None or len(raw) - len(raw.lstrip()) <= run_indent:
            run_indent = None
            continue
        if not re.match(r"python(?:3(?:\.\d+)?)?\s+", command):
            continue
        args = shlex.split(command, comments=True)[1:]
        if "tools/verify_rust_tests.py" not in args:
            continue
        index = args.index("tools/verify_rust_tests.py")
        tail = args[index + 1:]
        if "--receipt" in tail:
            position = tail.index("--receipt")
            if position + 1 < len(tail) and not tail[position + 1].startswith("-"):
                del tail[position:position + 2]
        flags = set(tail)
        if (set(args[:index]) != {"-I", "-B", "-S"} or not {"--workspace", "--locked", "--lib"} <= flags
                or flags - {"--workspace", "--locked", "--lib", "--release", "--offline"}):
            emit(workflow, line, "RST04", "执行未过滤的 Rust 库测试")
        else:
            profiles.add("--release" in flags)
    if profiles != {False, True}:
        emit(workflow, 1, "RST04", "rust 作业须用 verify_rust_tests.py 执行 debug 和 release")


def keyword(call, name):
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def bounded(call, position=None):
    timeout = keyword(call, "timeout")
    if timeout is None and position is not None and len(call.args) > position:
        timeout = call.args[position]
    return timeout is not None and not (isinstance(timeout, ast.Constant) and not timeout.value)


def local_nodes(scope):
    """Walk executable statements without borrowing evidence from nested definitions."""
    for child in ast.iter_child_nodes(scope):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield child
            yield from local_nodes(child)


def process_methods(scope, binding):
    return [(node.func.attr, node) for node in local_nodes(scope) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and ast.unparse(node.func.value) == binding]


def waits_bounded(methods):
    return all(bounded(call, 0 if name == "wait" else 1)
               for name, call in methods if name in ("wait", "communicate"))


def deadline_phases(scope, before=None):
    phases = set()
    for node in local_nodes(scope):
        if not isinstance(node, ast.Assign) or before is not None and node.lineno >= before:
            continue
        target = node.targets[0]
        pairs = [(target, node.value)]
        if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
            pairs = zip(target.elts, node.value.elts)
        for name, value in pairs:
            if ast.unparse(name) != "deadline":
                continue
            if not (isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add)
                    and isinstance(value.right, ast.Name)):
                return set()
            phases.add(value.right.id)
    return phases


def supervised(call, scope, tree):
    binding = next((n.targets[0] for n in local_nodes(scope)
                    if isinstance(n, ast.Assign) and n.value is call), None)
    if not isinstance(binding, ast.Name):
        return False
    methods = process_methods(scope, binding.id)
    if not waits_bounded(methods):
        return False
    for block in local_nodes(scope):
        if not isinstance(block, ast.Try) or block.lineno <= call.lineno:
            continue
        for loop in block.body:
            if not isinstance(loop, ast.While):
                continue
            if deadline_phases(scope, loop.lineno) != {"startup"} or deadline_phases(loop) != {"execution", "cleanup"}:
                continue
            tests = [loop.test, *(n.test for n in local_nodes(loop) if isinstance(n, ast.If))]
            if not any(name == "poll" and c in ast.walk(test) for name, c in methods for test in tests):
                continue
            if not any(isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.Gt, ast.GtE))
                       and ast.unparse(n.comparators[0]) == "deadline" for test in tests for n in ast.walk(test)):
                continue
            for statement in block.finalbody:
                for stop in ast.walk(statement):
                    if not isinstance(stop, ast.Call) or not stop.args or ast.unparse(stop.args[0]) != binding.id:
                        continue
                    helper = next((fn for fn in tree.body if isinstance(fn, ast.FunctionDef)
                                   and fn.name == ast.unparse(stop.func)), None)
                    if helper is None or not helper.args.args:
                        continue
                    cleanup = process_methods(helper, helper.args.args[0].arg)
                    actions = [name for name, _ in cleanup]
                    if ({"terminate", "kill"} <= set(actions) and actions.count("wait") >= 2
                            and waits_bounded(cleanup)):
                        return True
    return False


def isolated(call, scope, tree, command_name):
    assignments = {ast.unparse(n.targets[0]): n.value for n in ast.walk(scope)
                   if isinstance(n, ast.Assign) and n.lineno < call.lineno}

    # Expand the parameterized explicit/environment probes as separate argv
    # lists. Taking the union of their flags would let -I mask the env probe.
    variants = [{}]
    for decorator in getattr(scope, "decorator_list", ()):
        if (isinstance(decorator, ast.Call) and ast.unparse(decorator.func).endswith(".parametrize")
                and len(decorator.args) >= 2 and isinstance(decorator.args[0], ast.Constant)
                and isinstance(decorator.args[1], (ast.Tuple, ast.List))
                and all(isinstance(v, (ast.Tuple, ast.List)) for v in decorator.args[1].elts)):
            variants = [{decorator.args[0].value: v} for v in decorator.args[1].elts]

    def arguments(expr, bindings):
        if isinstance(expr, ast.Name) and expr.id in bindings:
            rest = bindings.copy()
            return arguments(rest.pop(expr.id), rest)
        if isinstance(expr, ast.Starred):
            return arguments(expr.value, bindings)
        if isinstance(expr, (ast.List, ast.Tuple)):
            return [value for part in expr.elts for value in arguments(part, bindings)]
        if isinstance(expr, ast.IfExp):
            return []
        return [expr.value if isinstance(expr, ast.Constant) else ast.unparse(expr)]

    if command_name == "subprocess.Popen":
        if not supervised(call, scope, tree):
            return False
    elif not bounded(call):
        return False
    command = call.args[0] if call.args else keyword(call, "args")
    if command is None:
        return False
    env = keyword(call, "env")
    optimized = None
    removed = set()
    if env is not None:
        name = ast.unparse(env)
        value = assignments.get(name, env)
        optimized = assignments.get(name + "['PYTHONOPTIMIZE']")
        if isinstance(value, ast.Dict):
            optimized = next((v for k, v in zip(value.keys, value.values)
                              if isinstance(k, ast.Constant) and k.value == "PYTHONOPTIMIZE"), optimized)
        removed = {n.args[0].value for n in ast.walk(scope) if isinstance(n, ast.Call)
                   and n.lineno < call.lineno and ast.unparse(n.func) == name + ".pop"
                   and n.args and isinstance(n.args[0], ast.Constant)}
    for variant in variants:
        argv = arguments(command, assignments | variant)
        if not argv:
            return False
        if argv[0] == "cargo":
            continue
        flags = set()
        for arg in argv[1:]:
            if not isinstance(arg, str) or not arg.startswith("-") or arg in ("-c", "-m"):
                break
            flags.add(arg)
        if isinstance(optimized, ast.Constant) and optimized.value == "1" and "-O" not in flags:
            if (flags.intersection({"-I", "-E"}) or not {"-B", "-s", "-P"} <= flags
                    or not {"PYTHONPATH", "PYTHON_GIL"} <= removed):
                return False
        elif not {"-I", "-B"} <= flags:
            return False
    return True


def empty(statement):
    return isinstance(statement, ast.Pass) or (
        isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))


def empty_return(node):
    return isinstance(node, ast.Return) and (node.value is None or
        isinstance(node.value, ast.Constant) and node.value.value is None)


def constant_pass(expr):
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        return any(constant_pass(value) for value in expr.values)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return isinstance(expr.operand, ast.Constant) and not expr.operand.value
    return isinstance(expr, ast.Constant) and bool(expr.value)


def check_test(path, tree, emit):
    def issue(node, rule, message):
        emit(path, node.lineno, rule, message)

    if path.stem.startswith("test_") and BATCH.search(path.stem):
        emit(path, 1, "PY06", "按行为域命名并归并波次文件")
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    aliases = {}
    for statement in ast.walk(tree):
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
        elif isinstance(statement, ast.ImportFrom) and statement.module:
            for alias in statement.names:
                aliases[alias.asname or alias.name] = statement.module + "." + alias.name

    def resolve(expr):
        head, dot, tail = ast.unparse(expr).partition(".")
        return aliases.get(head, head) + dot + tail

    for node in ast.walk(tree):
        if isinstance(node, functions) and node.name.startswith("test_"):
            body = [item for item in node.body if not empty(item)]
            if not body or (len(body) == 1 and isinstance(body[0], ast.Return)
                            and isinstance(body[0].value, ast.Constant)):
                issue(node, "PY02", "补充测试体")
            for decorator in node.decorator_list:
                if resolve(decorator) in ("pytest.mark.skip", "pytest.mark.xfail"):
                    issue(decorator, "PY03", "注明跳过条件和理由")
            for item in local_nodes(node):
                if not isinstance(item, ast.Return) or not empty_return(item):
                    continue
                parent = parents[item]
                if isinstance(parent, ast.If):
                    branch = parent.body if item in parent.body else parent.orelse
                elif parent is node:
                    branch = node.body
                else:
                    continue
                prior = branch[:branch.index(item)]
                # A checked branch may finish early after its assertion or delegation.
                if not any(isinstance(stmt, (ast.Assert, ast.With, ast.If))
                           or isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                           for stmt in prior):
                    issue(item, "PY03", "用有理由的 skip 替代静默早退")
        elif isinstance(node, ast.Assign) and any(ast.unparse(t) == "pytestmark" for t in node.targets):
            marks = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
            for mark in marks:
                if resolve(mark) in ("pytest.mark.skip", "pytest.mark.xfail"):
                    issue(mark, "PY03", "注明跳过条件和理由")
        elif isinstance(node, ast.Assert):
            expr = node.test
            if (constant_pass(expr)
                    or (isinstance(expr, ast.Compare) and len(expr.ops) == 1
                        and isinstance(expr.ops[0], (ast.Eq, ast.Is))
                        and isinstance(expr.left, (ast.Name, ast.Constant))
                        and ast.unparse(expr.left) == ast.unparse(expr.comparators[0]))):
                issue(node, "PY02", "与独立预期比较")
        elif isinstance(node, ast.ExceptHandler):
            caught = {resolve(n).split(".")[-1] for n in ast.walk(node.type)
                      if isinstance(n, (ast.Name, ast.Attribute))} if node.type else {"BaseException"}
            if caught & {"AssertionError", "Exception", "BaseException", "ImportError", "ModuleNotFoundError"}:
                if all(empty(stmt) or empty_return(stmt) for stmt in node.body):
                    issue(node, "PY04", "传播异常或验证具体错误")
                elif (caught & {"ImportError", "ModuleNotFoundError"}
                      and any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in getattr(parents[node], "body", ()))
                      and not any(isinstance(n, ast.Raise) for n in ast.walk(node))):
                    issue(node, "PY04", "区分缺包与损坏的可选依赖")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names]
            if isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
            if any(part.startswith("test_") for name in names for part in name.split(".")):
                issue(node, "PY06", "提取共享原语，禁止跨测试导入")
        elif isinstance(node, ast.Constant) and node.value == "RSTIMES_RECORD_FIXED_PANDAS3":
            if not any(isinstance(n, ast.If) and node in ast.walk(n.test)
                       and isinstance(n.body[0], ast.Raise) for n in ast.walk(tree)):
                issue(node, "PY07", "将冻结数据录制移出测试")
        elif isinstance(node, ast.Call):
            name = resolve(node.func)
            scope = node
            while scope in parents and not isinstance(scope, functions):
                scope = parents[scope]
            if name.endswith((".skip", ".skipif", ".skipIf", ".skipUnless", ".skipTest", ".xfail")):
                reason = keyword(node, "reason")
                index = 1 if name.endswith((".skipif", ".skipIf", ".skipUnless", ".mark.xfail")) else 0
                if reason is None and len(node.args) > index:
                    reason = node.args[index]
                if reason is None or isinstance(reason, ast.Constant) and not str(reason.value or "").strip():
                    issue(node, "PY03", "注明跳过条件和理由")
            if name == "pytest.main" and isinstance(parents[node], ast.Expr):
                issue(node, "PY08", "检查并传递 pytest 退出状态")
            if name in ("subprocess.call", "subprocess.run", "subprocess.check_output", "subprocess.check_call", "subprocess.Popen"):
                if not isolated(node, scope, tree, name) or (name == "subprocess.call" and isinstance(parents[node], ast.Expr)):
                    issue(node, "PY05", "隔离解释器 -I -B 并限制执行和回收时间")
            if name == "runpy.run_path" and node.args:
                target = node.args[0]
                if isinstance(target, ast.Name):
                    bindings = [stmt for stmt in local_nodes(scope) if isinstance(stmt, ast.Assign)
                                and stmt.lineno < node.lineno and ast.unparse(stmt.targets[0]) == target.id]
                    if bindings:
                        target = bindings[-1].value
                if any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                       and Path(n.value).match("test_*.py") for n in ast.walk(target)):
                    issue(node, "PY06", "禁止 runpy 读取其他测试")
            if name == "linecache.getline":
                issue(node, "PY07", "按行为观察，勿依赖源码行")
            if name.endswith(".setswitchinterval") and not any(
                    ast.unparse(d) == "pytest.mark.heavy" for d in getattr(scope, "decorator_list", ())):
                issue(node, "PY07", "将解释器级调度修改隔离到 heavy")
            if name.split(".")[-1] == "Barrier" and not bounded(node, 2):
                parent = parents[node]
                variable = ast.unparse(parent.targets[0]) if isinstance(parent, ast.Assign) else ast.unparse(node)
                waits = [n for n in ast.walk(scope) if isinstance(n, ast.Call)
                         and ast.unparse(n.func) == variable + ".wait"]
                if not waits or not all(bounded(wait, 0) for wait in waits):
                    issue(node, "PY07", "为 Barrier 或每次 wait 设置 timeout")
            if name.split(".")[-1] in ("Mock", "MagicMock"):
                effect = keyword(node, "side_effect")
                if isinstance(effect, ast.Lambda) and isinstance(effect.body, ast.Name) and any(
                        arg.arg == effect.body.id for arg in effect.args.args):
                    issue(node, "PY04", "禁止仅把输入回显为预期的 Mock")
                answer = keyword(node, "return_value")
                parent = parents[node]
                if answer is not None and isinstance(parent, ast.Assign):
                    binding = ast.unparse(parent.targets[0])
                    for check in ast.walk(scope):
                        if not isinstance(check, ast.Assert) or not isinstance(check.test, ast.Compare):
                            continue
                        expr = check.test
                        if not isinstance(expr.ops[0], ast.Eq):
                            continue
                        left, right = expr.left, expr.comparators[0]
                        if any(isinstance(call, ast.Call) and ast.unparse(call.func) == binding
                               and ast.unparse(value) == ast.unparse(answer)
                               for call, value in ((left, right), (right, left))):
                            issue(check, "PY04", "验证被测行为，勿直接断言 Mock 配置的返回值")


def check_gate(path, tree, emit):
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    names = {ast.unparse(call.func) for call in calls}
    source = ast.unparse(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            emit(path, node.lineno, "PY08", "发行门禁须显式抛错")
    needs = {
        "run_release_tests": {"receipts.prepare", "receipts.Reports", "pytest.main", "plugin.verify"},
        "verify_wheel": {"receipts.read", "_verify_arrow_junit"},
        "check_public_docs": {"check_docs"},
        "_test_receipt": {"xml_counts", "require_debug"},
        "verify_rust_tests": {"counts", "result.check_returncode"},
    }
    if needs.get(path.stem, set()) - names:
        emit(path, 1, "PY08", "恢复非零收据生成和校验")
    if path.stem == "run_release_tests":
        if (not any(ast.unparse(c.func) == "pytest.main" and keyword(c, "plugins") for c in calls)
                or "return int(result)" not in source or "raise SystemExit(run_tests(options))" not in source
                or ".receipt.json" not in source):
            emit(path, 1, "PY08", "传递 pytest 退出码、活钩子和 XML 收据")
        checks = {ast.unparse(n.test) for n in ast.walk(tree) if isinstance(n, ast.If)
                  and any(isinstance(statement, ast.Raise) for statement in n.body)}
        gil_checks = {"free_threaded and " + variable for variable in
                      ("gil_at_start", "gil_after_import", "gil_after_work")}
        if ("sys.path.insert" in names or "native._free_threaded_build() is not free_threaded" not in checks
                or not gil_checks <= checks or sum(ast.unparse(c.func) == "sys._is_gil_enabled" for c in calls) != 3):
            emit(path, 1, "PY09", "移除路径注入并保留 ABI 和三点 GIL 核验")
    if path.stem == "_test_receipt":
        fields = {"passed_cases", "passed_subtests", "skipped"}
        compared = {n.slice.value for op in ast.walk(tree) if isinstance(op, ast.Compare)
                    for n in ast.walk(op) if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant)}
        if fields - compared or not {"pytest_itemcollected", "pytest_runtest_logreport"} <= {
                n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}:
            emit(path, 1, "PY08", "交叉核验实跑、普通用例、子测试与跳过数")
    if path.stem == "release_records" and not any(
            isinstance(node, ast.If) and ast.unparse(node.test) == "cases <= skipped"
            and any(isinstance(stmt, ast.Raise) for stmt in node.body) for node in ast.walk(tree)):
        emit(path, 1, "PY08", "拒绝普通通过数为零的 XML")
    if path.stem == "wheel_smoke":
        if ("hashlib.sha256(Path(native.__file__).read_bytes()).hexdigest()" not in source
                or "'native_sha256'" not in source or "Path(native.__file__).resolve().is_relative_to" not in names):
            emit(path, 1, "PY09", "核对安装前缀并输出已安装扩展 SHA-256")
    if path.stem == "verify_wheel":
        compared = any(isinstance(n, ast.If) and ast.unparse(n.test) == "installed['native_sha256'] != native_sha256"
                       and any(isinstance(stmt, ast.Raise) for stmt in n.body) for n in ast.walk(tree))
        if "native_sha256 = hashlib.sha256(archive.read(native)).hexdigest()" not in source or not compared:
            emit(path, 1, "PY09", "实比 wheel 与已安装扩展的 SHA-256")


def scan(root: Path) -> list[tuple[str, int, str, str]]:
    issues = []

    def emit(path, line, rule, action):
        issues.append((path.relative_to(root).as_posix(), line, rule, action))

    check_rust(root, emit)
    project = root / "pyproject.toml"
    content = project.read_text(encoding="utf-8")
    options = tomllib.loads(content)["tool"]["pytest"]["ini_options"]
    markers = {entry.partition(":")[0].strip() for entry in options.get("markers", [])}
    flags = options.get("addopts", [])
    if isinstance(flags, str):
        flags = shlex.split(flags)
    if (MARKERS - markers or "--strict-markers" not in flags or "pyarrow" in content
            or "tests" not in options.get("testpaths", ())):
        emit(project, 1, "PY01", "注册严格分层标记，使用 arrow")
    registry = root / "tests/typing/pyright_exceptions.json"
    if not registry.is_file():
        emit(registry, 1, "PY08", "恢复静态例外对应的运行期测试清单")
    else:
        entries = json.loads(registry.read_bytes())["entries"]
        if not entries or any(not entry["runtime_tests"] for entry in entries):
            emit(registry, 1, "PY08", "每条例外须登记运行期测试")
        for target in sorted({p for entry in entries for p in entry["runtime_tests"]}):
            if not (root / target).resolve().is_relative_to(root) or not (root / target).is_file():
                emit(registry, 1, "PY08", f"恢复或更新运行期测试 {target}")
    files = list((root / "tests").rglob("*.py"))
    if not any(p.name.startswith("test_") for p in files):
        emit(root / "tests", 1, "PY01", "恢复可发现的 Python 测试")
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        check_test(path, tree, emit)
    for tool in ("run_release_tests", "verify_wheel", "wheel_smoke", "check_public_docs",
                 "_test_receipt", "verify_rust_tests", "check_test_hygiene", "release_records"):
        path = root / "tools" / (tool + ".py")
        if not path.is_file():
            emit(path, 1, "PY08", "恢复门禁入口")
            continue
        check_gate(path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), emit)
    return sorted(issues)


def main() -> int:
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise RuntimeError("Release checks require assertions enabled. Disable -O and PYTHONOPTIMIZE.")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.parse_args()
    try:
        issues = scan(ROOT)
    except (OSError, SyntaxError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    for path, line, rule, action in issues:
        print(f"{path}:{line}:{rule}:{action}")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
