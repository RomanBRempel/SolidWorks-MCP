"""A subset of JMESPath, for sw_batch: `$step.path` references, `when` conditions and
`return` projections. Pure Python, no dependency (the jmespath package is not installed
with the server, and one engine everywhere keeps a plan's meaning the same on every PC).

What it reads:

    a.b.c  "quoted key".x          fields (null when missing, never an error)
    a[0]  a[-1]  a[1:3]  a[::2]     index, slice
    a[*].b   a.*   a[]              projections: the rest applies to every element
    a[?kind == 'hole' && d > `5`]   filter
    == != < <= > >=  &&  ||  !      comparison and logic (numbers and strings order)
    `1.5`  `"json"`  'raw text'     literals; bare numbers, true, false, null too
    {v: a.b, n: length(c)}  [a, b]  multiselect
    a[*].b | [0]                    pipe: ends a projection
    length keys values contains starts_with ends_with abs min max sum avg
    not_null to_number to_string join sort reverse type
    @                               the current value
    $name                           the field `name` of the ROOT, from anywhere

Not JMESPath: `$name` (a step's result by its id, also inside a filter), bare numbers
and booleans. Missing from JMESPath here: expression references (&expr) and the
functions that take them (sort_by, max_by, min_by, map), merge, ceil, floor.
"""

import json
import re

__all__ = ["PathError", "compile", "search", "truthy", "root_names"]


class PathError(ValueError):
    """A path that cannot be read; the message names the position."""


_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<number>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<quoted>"(?:[^"\\]|\\.)*")
  | (?P<raw>'(?:[^'\\]|\\.)*')
  | (?P<literal>`(?:[^`\\]|\\.)*`)
  | (?P<op>\[\?|&&|\|\||==|!=|<=|>=|[.\[\]\(\)\{\},:@*|!<>$])
""", re.VERBOSE)

_COMPARE = ("==", "!=", "<=", ">=", "<", ">")
_BARE = {"true": True, "false": False, "null": None}


def _tokens(text: str) -> list:
    out, pos = [], 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise PathError(f"unexpected {text[pos]!r} at position {pos} in {text!r}")
        kind = match.lastgroup
        if kind != "ws":
            out.append((kind, match.group(kind), pos))
        pos = match.end()
    out.append(("end", "", len(text)))
    return out


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = _tokens(text)
        self.at = 0

    # --- token helpers ---------------------------------------------------------------

    def peek(self, ahead: int = 0) -> tuple:
        return self.tokens[min(self.at + ahead, len(self.tokens) - 1)]

    def is_op(self, *values, ahead: int = 0) -> bool:
        kind, value, _pos = self.peek(ahead)
        return kind == "op" and value in values

    def take(self) -> tuple:
        token = self.tokens[self.at]
        self.at += 1
        return token

    def expect(self, value: str) -> None:
        if not self.is_op(value):
            self.fail(f"expected {value!r}")
        self.at += 1

    def fail(self, what: str):
        kind, value, pos = self.peek()
        got = "the end" if kind == "end" else repr(value)
        raise PathError(f"{what}, got {got} at position {pos} in {self.text!r}")

    # --- grammar ---------------------------------------------------------------------

    def parse(self):
        node = self.pipe()
        if self.peek()[0] != "end":
            self.fail("unexpected text")
        return node

    def pipe(self):
        node = self.either()
        while self.is_op("|"):
            self.take()
            node = ("pipe", node, self.either())
        return node

    def either(self):
        node = self.both()
        while self.is_op("||"):
            self.take()
            node = ("or", node, self.both())
        return node

    def both(self):
        node = self.negation()
        while self.is_op("&&"):
            self.take()
            node = ("and", node, self.negation())
        return node

    def negation(self):
        if self.is_op("!"):
            self.take()
            return ("not", self.negation())
        return self.comparison()

    def comparison(self):
        left = self.term()
        if self.is_op(*_COMPARE):
            op = self.take()[1]
            return ("compare", op, left, self.term())
        return left

    def term(self):
        """A primary followed by .field / [..] steps: ('term', [steps])."""
        steps = [self.primary()]
        while True:
            if self.is_op("."):
                self.take()
                steps.append(self.after_dot())
            elif self.is_op("[", "[?"):
                steps.append(self.bracket())
            else:
                break
        return ("term", steps)

    def after_dot(self):
        kind, value, _pos = self.peek()
        if kind == "name":
            if self.is_op("(", ahead=1):
                return self.function()
            self.take()
            return ("field", value)
        if kind == "quoted":
            self.take()
            return ("field", json.loads(value))
        if self.is_op("*"):
            self.take()
            return ("values",)
        if self.is_op("{"):
            return self.hash()
        if self.is_op("["):
            return self.list_or_bracket(after_dot=True)
        self.fail("expected a field name after '.'")

    def primary(self):
        kind, value, _pos = self.peek()
        if kind == "name":
            if self.is_op("(", ahead=1):
                return self.function()
            self.take()
            if value in _BARE:
                return ("value", _BARE[value])
            return ("field", value)
        if kind == "quoted":
            self.take()
            return ("field", json.loads(value))
        if kind == "number":
            self.take()
            return ("value", float(value) if any(c in value for c in ".eE") else int(value))
        if kind == "raw":
            self.take()
            return ("value", value[1:-1].replace("\\'", "'"))
        if kind == "literal":
            self.take()
            body = value[1:-1].replace("\\`", "`")
            try:
                return ("value", json.loads(body))
            except ValueError:
                return ("value", body)   # JMESPath's lenient form: `text` is the string
        if self.is_op("@"):
            self.take()
            return ("current",)
        if self.is_op("$"):
            self.take()
            kind, value, _pos = self.peek()
            if kind not in ("name", "quoted"):
                self.fail("expected a step id after '$'")
            self.take()
            return ("root", value if kind == "name" else json.loads(value))
        if self.is_op("*"):
            self.take()
            return ("values",)
        if self.is_op("("):
            self.take()
            node = self.pipe()
            self.expect(")")
            return ("group", node)
        if self.is_op("{"):
            return self.hash()
        if self.is_op("[", "[?"):
            return self.list_or_bracket(after_dot=False)
        self.fail("expected a field, a literal or '('")

    def function(self):
        name = self.take()[1]
        if name not in _FUNCTIONS:
            raise PathError(f"unknown function {name}() in {self.text!r}; there are: {', '.join(sorted(_FUNCTIONS))}")
        self.expect("(")
        args = []
        if not self.is_op(")"):
            args.append(self.pipe())
            while self.is_op(","):
                self.take()
                args.append(self.pipe())
        self.expect(")")
        return ("call", name, args)

    def hash(self):
        self.expect("{")
        pairs = []
        while True:
            kind, value, _pos = self.take()
            if kind not in ("name", "quoted"):
                self.at -= 1
                self.fail("expected a key")
            self.expect(":")
            pairs.append((value if kind == "name" else json.loads(value), self.pipe()))
            if self.is_op(","):
                self.take()
                continue
            self.expect("}")
            return ("hash", pairs)

    def list_or_bracket(self, after_dot: bool):
        """'[' in first position: an index / slice / star / filter of the current value, or
        a multiselect list [a, b]."""
        if self.is_op("[?"):
            return self.bracket()
        kind, value, _pos = self.peek(1)
        if kind == "number" or (kind == "op" and value in ("*", "]", ":")):
            if after_dot:
                self.fail("expected a field name after '.'")
            return self.bracket()
        self.expect("[")
        items = [self.pipe()]
        while self.is_op(","):
            self.take()
            items.append(self.pipe())
        self.expect("]")
        return ("list", items)

    def bracket(self):
        if self.is_op("[?"):
            self.take()
            node = self.pipe()
            self.expect("]")
            return ("filter", node)
        self.expect("[")
        if self.is_op("]"):
            self.take()
            return ("flatten",)
        if self.is_op("*"):
            self.take()
            self.expect("]")
            return ("each",)
        parts, current = [], None
        while not self.is_op("]"):
            kind, value, _pos = self.peek()
            if kind == "number" and "." not in value and "e" not in value.lower():
                self.take()
                current = int(value)
            elif self.is_op(":"):
                self.take()
                parts.append(current)
                current = None
                if len(parts) > 2:
                    self.fail("a slice has at most three parts")
                continue
            else:
                self.fail("expected an index, a slice, '*' or '?'")
        self.take()
        if not parts:
            if current is None:
                self.fail("expected an index")
            return ("index", current)
        parts.append(current)
        while len(parts) < 3:
            parts.append(None)
        if parts[2] == 0:
            raise PathError(f"a slice step cannot be 0 in {self.text!r}")
        return ("slice", parts[0], parts[1], parts[2])


# --- evaluation -------------------------------------------------------------------------


def truthy(value) -> bool:
    """JMESPath truth: null, false, "", [] and {} are false; 0 is true."""
    return not (value is None or value is False or value == "" or value == [] or value == {})


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _compare(op: str, left, right):
    if op == "==":
        return _same(left, right)
    if op == "!=":
        return not _same(left, right)
    if not ((_number(left) and _number(right)) or (isinstance(left, str) and isinstance(right, str))):
        return None  # JMESPath: an ordering of other types is null
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]


def _same(left, right) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    return left == right


def _need(name: str, args: list, count: int) -> None:
    if len(args) != count:
        raise PathError(f"{name}() takes {count} argument(s), got {len(args)}")


def _numbers(name: str, value) -> list:
    if not isinstance(value, list) or not all(_number(v) for v in value):
        raise PathError(f"{name}() takes a list of numbers")
    return value


def _fn_length(args):
    if isinstance(args[0], (str, list, dict)):
        return len(args[0])
    raise PathError("length() takes a string, a list or an object")


def _fn_contains(args):
    subject, wanted = args
    if isinstance(subject, str):
        return isinstance(wanted, str) and wanted in subject
    if isinstance(subject, list):
        return any(_same(item, wanted) for item in subject)
    return False


def _fn_min(args):
    values = args[0]
    if not isinstance(values, list) or not (all(_number(v) for v in values) or all(isinstance(v, str) for v in values)):
        raise PathError("min() takes a list of numbers or of strings")
    return min(values) if values else None


def _fn_max(args):
    values = args[0]
    if not isinstance(values, list) or not (all(_number(v) for v in values) or all(isinstance(v, str) for v in values)):
        raise PathError("max() takes a list of numbers or of strings")
    return max(values) if values else None


def _fn_avg(args):
    values = _numbers("avg", args[0])
    return sum(values) / len(values) if values else None


def _fn_to_number(args):
    value = args[0]
    if _number(value):
        return value
    if isinstance(value, str):
        try:
            return float(value) if any(c in value for c in ".eE") else int(value)
        except ValueError:
            return None
    return None


def _fn_to_string(args):
    return args[0] if isinstance(args[0], str) else json.dumps(args[0], ensure_ascii=False, separators=(",", ":"))


def _fn_join(args):
    glue, items = args
    if not isinstance(glue, str) or not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise PathError("join() takes a string and a list of strings")
    return glue.join(items)


def _fn_sort(args):
    values = args[0]
    if not isinstance(values, list) or not (all(_number(v) for v in values) or all(isinstance(v, str) for v in values)):
        raise PathError("sort() takes a list of numbers or of strings")
    return sorted(values)


def _fn_reverse(args):
    if isinstance(args[0], (str, list)):
        return args[0][::-1]
    raise PathError("reverse() takes a string or a list")


def _fn_type(args):
    value = args[0]
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if _number(value):
        return "number"
    return {str: "string", list: "array", dict: "object"}.get(type(value), "object")


def _text(name: str, args) -> tuple:
    if not all(isinstance(a, str) for a in args):
        raise PathError(f"{name}() takes two strings")
    return args[0], args[1]


_FUNCTIONS = {
    "length": (1, _fn_length),
    "keys": (1, lambda a: list(a[0]) if isinstance(a[0], dict) else None),
    "values": (1, lambda a: list(a[0].values()) if isinstance(a[0], dict) else None),
    "contains": (2, _fn_contains),
    "starts_with": (2, lambda a: (lambda s, p: s.startswith(p))(*_text("starts_with", a))),
    "ends_with": (2, lambda a: (lambda s, p: s.endswith(p))(*_text("ends_with", a))),
    "abs": (1, lambda a: abs(a[0]) if _number(a[0]) else None),
    "min": (1, _fn_min),
    "max": (1, _fn_max),
    "sum": (1, lambda a: sum(_numbers("sum", a[0]))),
    "avg": (1, _fn_avg),
    "not_null": (None, lambda a: next((v for v in a if v is not None), None)),
    "to_number": (1, _fn_to_number),
    "to_string": (1, _fn_to_string),
    "join": (2, _fn_join),
    "sort": (1, _fn_sort),
    "reverse": (1, _fn_reverse),
    "type": (1, _fn_type),
}

_PROJECTIONS = ("each", "values", "flatten", "filter", "slice")


def _project(step: tuple, value, root):
    """The elements a projection step spreads over, or None when it does not apply."""
    kind = step[0]
    if kind == "each":
        return list(value) if isinstance(value, list) else None
    if kind == "values":
        return list(value.values()) if isinstance(value, dict) else None
    if kind == "flatten":
        if not isinstance(value, list):
            return None
        out = []
        for item in value:
            out.extend(item) if isinstance(item, list) else out.append(item)
        return out
    if kind == "filter":
        if not isinstance(value, list):
            return None
        return [item for item in value if truthy(_eval(step[1], item, root))]
    if kind == "slice":
        return value[step[1]:step[2]:step[3]] if isinstance(value, list) else None
    raise PathError(f"internal: {kind}")


def _single(step: tuple, value, root):
    kind = step[0]
    if kind == "field":
        return value.get(step[1]) if isinstance(value, dict) else None
    if kind == "index":
        if not isinstance(value, list):
            return None
        return value[step[1]] if -len(value) <= step[1] < len(value) else None
    return _eval(step, value, root)


def _steps(steps: list, value, root, first: bool):
    """Apply a term's steps in order; the first projection spreads the rest over its elements
    and drops the nulls, as JMESPath does. `first`: steps[0] is the term's primary."""
    for i, step in enumerate(steps):
        if step[0] in _PROJECTIONS:
            items = _project(step, value, root)
            if items is None:
                return None
            rest = steps[i + 1:]
            spread = [_steps(rest, item, root, False) for item in items] if rest else items
            return [item for item in spread if item is not None]
        value = _eval(step, value, root) if first and i == 0 else _single(step, value, root)
        if value is None:
            return None
    return value


def _eval(node: tuple, value, root):
    kind = node[0]
    if kind == "term":
        return _steps(node[1], value, root, True)
    if kind == "field":
        return value.get(node[1]) if isinstance(value, dict) else None
    if kind == "root":
        return root.get(node[1]) if isinstance(root, dict) else None
    if kind == "value":
        return node[1]
    if kind == "current":
        return value
    if kind == "group":
        return _eval(node[1], value, root)
    if kind == "pipe":
        return _eval(node[2], _eval(node[1], value, root), root)
    if kind == "or":
        left = _eval(node[1], value, root)
        return left if truthy(left) else _eval(node[2], value, root)
    if kind == "and":
        left = _eval(node[1], value, root)
        return _eval(node[2], value, root) if truthy(left) else left
    if kind == "not":
        return not truthy(_eval(node[1], value, root))
    if kind == "compare":
        return _compare(node[1], _eval(node[2], value, root), _eval(node[3], value, root))
    if kind == "hash":
        return {key: _eval(item, value, root) for key, item in node[1]} if value is not None else None
    if kind == "list":
        return [_eval(item, value, root) for item in node[1]] if value is not None else None
    if kind == "call":
        count, fn = _FUNCTIONS[node[1]]
        args = [_eval(arg, value, root) for arg in node[2]]
        if count is not None:
            _need(node[1], args, count)
        return fn(args)
    if kind in ("index", "each", "values", "flatten", "filter", "slice"):
        return _steps([node], value, root, False)
    raise PathError(f"internal: {kind}")


class Expr:
    """A compiled path."""

    __slots__ = ("text", "node")

    def __init__(self, text: str, node: tuple):
        self.text = text
        self.node = node

    def search(self, data, root=None):
        """The value read from `data`; `$name` reads field `name` of `root` (default: data itself)."""
        return _eval(self.node, data, data if root is None else root)

    def __repr__(self) -> str:
        return f"jpath({self.text!r})"


_CACHE: dict = {}


def compile(text: str) -> Expr:  # noqa: A001 - the name jmespath uses
    """Parse `text`; PathError says what is wrong and where."""
    if not isinstance(text, str) or not text.strip():
        raise PathError("an empty path")
    found = _CACHE.get(text)
    if found is None:
        found = Expr(text, _Parser(text).parse())
        if len(_CACHE) < 2000:
            _CACHE[text] = found
    return found


def search(path, data):
    """The value `path` (text or a compiled Expr) reads from `data`; None when it is not there."""
    expr = path if isinstance(path, Expr) else compile(path)
    return expr.search(data)


def root_names(path, bare: bool = True) -> set:
    """The fields of the ROOT a path reads: `$name` anywhere, and a bare first field where
    the current value still is the root (not inside a filter, after a pipe or a projection).
    sw_batch checks them against the step ids before anything runs. bare=False: only the
    `$name` ones (a path applied to one step's result, where a bare field is that result's)."""
    expr = path if isinstance(path, Expr) else compile(path)
    names = set()

    def walk(node, at_root: bool) -> None:
        kind = node[0]
        if kind == "term":
            steps = node[1]
            head = steps[0]
            if head[0] == "field" and at_root and bare:
                names.add(head[1])
            else:
                walk(head, at_root)
            for step in steps[1:]:
                walk(step, False)
        elif kind == "root":
            names.add(node[1])
        elif kind in ("or", "and"):
            walk(node[1], at_root)
            walk(node[2], at_root)
        elif kind == "pipe":
            walk(node[1], at_root)
            walk(node[2], False)
        elif kind in ("not", "group"):
            walk(node[1], at_root)
        elif kind == "compare":
            walk(node[2], at_root)
            walk(node[3], at_root)
        elif kind == "hash":
            for _key, item in node[1]:
                walk(item, at_root)
        elif kind == "list":
            for item in node[1]:
                walk(item, at_root)
        elif kind == "call":
            for arg in node[2]:
                walk(arg, at_root)
        elif kind == "filter":
            walk(node[1], False)

    walk(expr.node, True)
    return names
