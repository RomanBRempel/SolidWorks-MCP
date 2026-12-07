"""sw_batch: a plan of many tool calls, run as ONE call.

A model that builds a part call by call pays a round trip per tool. A plan carries the
steps, the references between them (`$id.path`), conditions and the projection of what to
send back; the server runs it on the COM thread, strictly in order.

What decided the design (measured on SolidWorks 2025 SP3 with 62 documents open: a new
part, ten steps - 10-11 s one by one, 7.3-8.5 s as a plan):

- The rebuilds were 0.2-0.3 s of it (7 of them). What a plan saves is what every separate
  call pays again: switching the view and the feature tree back on and redrawing (0.2-0.7 s
  a call), the cross-process lock with its holder file, the ownership file, the load check.
  A plan pays those once: it is ONE guarded call, and upstream's _quiet_ui counts its depth,
  so the view and the tree come back on when the plan ends - in its `finally`, whatever
  happened. What is left is SolidWorks' own work inside the steps (NewDocument 1.2 s, each
  InsertSketch 0.55 s, CreateCornerRectangle 0.5 s, the one redraw at the end 0.7 s): no
  plan takes that away, so on building steps the gain is 20-30 %, not a half. On parameter
  steps it is a factor of five (eight set_dimension: 3.6 s and 8 rebuilds -> 0.7 s and 1).
- A step is the registered tool itself (toolbox.py), not the session method behind it:
  the same validation, defaults, guard, journal line, change report. That is what makes a
  plan give the part separate calls give.
- Rebuilds: a tool's own rebuild is never taken away from it. Its checks read the geometry
  the rebuild produces (set_dimensions reads a coordinate dimension back from the sketch
  point; with the rebuild held back it found the old value, called the change refused and
  undid it - measured). What IS safe is what the server already has a tool for: consecutive
  parameter steps of one kind (set_dimension[s], set_global[s], link_dimension[s]) are what
  set_dimensions / set_globals / link_dimensions do in one call, with ONE rebuild and their
  full all-or-nothing check. A plan runs such a run as that one call; when it is refused,
  the steps run one by one, exactly as separate calls would, so the error lands on its step.

Rollback: a file, not SolidWorks' undo. The undo stack does not hold what the API does
reliably (not every call lands in it, a rebuild empties it), so "back to the start" would
be a guess. A document that was saved and unchanged when the plan first touched it is
reloaded from its own file (ReloadOrReplace, changes discarded) - exactly the state before,
whatever the steps did, deletions too. A document with unsaved changes (or never saved)
has no such file: a copy of it is saved aside first (a "save as copy" leaves the open
document as it is), then the steps are undone one kind at a time - the features the plan
created (by feature ID), its equations, the dimension values and suppression states it
changed - and the result is compared with the fingerprint taken before. When that does not
match, the reply says so and names the copy; nothing is claimed that was not verified.
Documents the plan created or opened are closed without saving.

Dialogs: a thread of the plan's own watches for a modal SolidWorks dialog (the reply's
dialog watch cannot: a plan may run as a job with nobody waiting). A dialog that can be
cancelled is cancelled and the step it interrupted fails with its text; one that asks a
real question (Yes / No) is left for dialog_respond and the reply says DIALOG_BLOCKING.
"""

import json
import os
import re
import threading
import time

from ..errors import SolidWorksError
from . import dialogs, guard, journal, jpath, script_tool

MAX_STEPS = 100
REPLY_LIMIT = 30_000          # bytes of the reply as JSON (UTF-8)
ERROR_LIMIT = 1500            # characters of one step's error in the reply
SYNC_S = float(os.environ.get("SWMCP_BATCH_SYNC_S", "15"))

ON_ERROR = ("stop", "continue", "rollback")
# Steps that can run for minutes: a plan holding one answers {job_id} at once.
HEAVY = frozenset({"flow_solve", "run_fem", "export", "export_static_body", "export_face_dxf", "rebuild_chain",
                   "make_drawing"})
# Steps after which the current document is another one (or none).
SWITCHERS = frozenset(guard.SWITCHERS | {"close_part"})
# Steps that write the document to its own file: nothing brings the file back.
SAVERS = frozenset({"save_part", "save_assembly", "rebuild_chain", "solidcam_save"})
# Parameter steps the server's many-at-once tools do together: tool -> family
MERGE = {"set_dimension": "dimensions", "set_dimensions": "dimensions", "set_global": "globals",
         "set_globals": "globals", "link_dimension": "links", "link_dimensions": "links"}
# family -> (the tool that does a whole run, its argument)
MERGED_TOOL = {"dimensions": ("set_dimensions", "values"), "globals": ("set_globals", "values"),
               "links": ("link_dimensions", "links")}
# the arguments a parameter step may have for its run to be one call: (name, value) or the mapping
MERGE_ARGS = {"set_dimension": ("dimension_name", "value_mm"), "set_global": ("name", "value"),
              "link_dimension": ("dimension", "expression"), "set_dimensions": ("values",),
              "set_globals": ("values",), "link_dimensions": ("links",)}
READ_PREFIXES = ("get_", "list_", "find_", "check_", "read_", "measure_")
READ_EXTRA = frozenset({"export", "export_face_dxf", "screenshot", "section_screenshot", "section_profile",
                        "api_search", "tool_source", "server_health", "sw_instances", "dialog_list",
                        "dialog_respond", "flow_goals", "flow_info", "flow_status", "flow_compare", "shell_check",
                        "body_properties", "feature_dimensions", "assembly_bom", "slice_mesh",
                        "compare_with_mesh", "sw_context", "solidcam_status", "rebuild", "release_document"})

ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
WHOLE_REF = re.compile(r"^\$[A-Za-z_\"]")
INLINE_REF = re.compile(r"\$\$|\$\{([^{}]*)\}")

# dry_run: the arguments that name a feature / a dimension of the document
FEATURE_ARGS = frozenset({"sketch", "sketches", "guides", "feature", "feature_name", "features", "freeze_to",
                          "rollback_before"})
FEATURE_ARGS_OF = {"delete_feature": ("name",), "suppress_feature": ("name",), "reorder_feature": ("name", "before"),
                   "read_sketch": ("name",), "read_sketches": ("names",), "sweep_cut": ("path",),
                   "sweep_boss": ("path",)}
DIMENSION_ARGS_OF = {"set_dimension": ("dimension_name",), "set_dimensions": ("values",),
                     "link_dimension": ("dimension",), "link_dimensions": ("links",),
                     "check_motion": ("dimension_name",)}
FILE_ARGS_OF = {"open_part": ("path",), "open_assembly": ("path",), "insert_component": ("path",),
                "insert_part": ("path",), "replace_component": ("path",)}


def modifies(tool: str) -> bool:
    """Does a step of this tool change a document? (Unknown tools: yes.)"""
    return not (tool in guard.READ_ONLY or tool in READ_EXTRA or tool.startswith(READ_PREFIXES))


# --- the plan (pure) ----------------------------------------------------------------------------


class PlanError(SolidWorksError):
    """A plan that was not started; `problems` lists every reason."""

    def __init__(self, problems: list):
        self.problems = list(problems)
        shown = "; ".join(self.problems[:12]) + (f"; and {len(self.problems) - 12} more" if len(self.problems) > 12
                                                 else "")
        super().__init__(f"The plan was not started ({len(self.problems)} problem(s)): {shown}")


class Step:
    __slots__ = ("id", "tool", "args", "when", "refs", "index")

    def __init__(self, ident: str, tool: str, args: dict, when, refs: set, index: int):
        self.id, self.tool, self.args, self.when, self.refs, self.index = ident, tool, args, when, refs, index


class Plan:
    __slots__ = ("steps", "doc", "on_error", "defer", "returns", "heavy")

    def __init__(self, steps, doc, on_error, defer, returns, heavy):
        self.steps, self.doc, self.on_error, self.defer, self.returns, self.heavy = (
            steps, doc, on_error, defer, returns, heavy)

    def describe(self) -> dict:
        """What the journal keeps of the plan (each step's arguments are in its own line)."""
        return {"steps": [f"{s.id}:{s.tool}" for s in self.steps], "doc": self.doc, "on_error": self.on_error,
                "defer_rebuild": self.defer, "return": sorted(self.returns)}


def _ref_expr(text: str):
    """The compiled path of a whole-string reference '$id.path'."""
    return jpath.compile(text)


def string_refs(text: str) -> list:
    """The references in one string: [(compiled path, source text)]. A string that IS a
    reference ('$box.dimensions.depth') gives one; '${id.path}' inside a longer string gives
    one each; '$$' is a literal dollar. Raises jpath.PathError for a reference that does not parse."""
    if text.startswith("$$"):
        return []
    if WHOLE_REF.match(text):
        return [(_ref_expr(text), text)]
    out = []
    for match in INLINE_REF.finditer(text):
        if match.group(0) == "$$":
            continue
        inner = match.group(1).strip()
        out.append((jpath.compile(inner if inner.startswith("$") else "$" + inner), match.group(0)))
    return out


def collect_refs(value, found: list) -> None:
    """Every reference in an argument tree (dict keys too: set_dimensions takes {name: value})."""
    if isinstance(value, str):
        found.extend(string_refs(value))
    elif isinstance(value, dict):
        for key, item in value.items():
            collect_refs(key, found)
            collect_refs(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            collect_refs(item, found)


def has_ref(value) -> bool:
    found = []
    try:
        collect_refs(value, found)
    except jpath.PathError:
        return True
    return bool(found)


class StepError(SolidWorksError):
    """A step that could not start (a reference without a value)."""


def _lookup(expr, source: str, results: dict, status: dict):
    names = jpath.root_names(expr)
    for name in sorted(names):
        state = status.get(name)
        if state != "ok":
            raise StepError(f"{source} needs step '{name}', which {_why_not(state)}.")
    value = expr.search(results)
    if value is None:
        raise StepError(f"{source} is null: step '{sorted(names)[0] if names else '?'}' returned no such value "
                        f"(its result has: {_keys_hint(results, names)}).")
    return value


def _why_not(state) -> str:
    return {"error": "failed", "skipped": "was skipped", None: "did not run"}.get(state, str(state))


def _keys_hint(results: dict, names) -> str:
    for name in sorted(names):
        result = results.get(name)
        if isinstance(result, dict):
            return ", ".join(list(result)[:15]) or "nothing"
    return "nothing"


def resolve(value, results: dict, status: dict):
    """`value` with every reference replaced by what the earlier steps returned."""
    if isinstance(value, str):
        if value.startswith("$$"):
            return value[1:]
        if WHOLE_REF.match(value):
            return _lookup(_ref_expr(value), value, results, status)

        def put(match):
            if match.group(0) == "$$":
                return "$"
            inner = match.group(1).strip()
            found = _lookup(jpath.compile(inner if inner.startswith("$") else "$" + inner), match.group(0),
                            results, status)
            return found if isinstance(found, str) else json.dumps(found, ensure_ascii=False)

        return INLINE_REF.sub(put, value) if "$" in value else value
    if isinstance(value, dict):
        return {resolve(key, results, status): resolve(item, results, status) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, results, status) for item in value]
    return value


def compile_plan(spec: dict, spec_of, blocked=()) -> Plan:
    """Check a plan completely before anything runs; PlanError lists every problem.

    spec: {steps, doc, on_error, defer_rebuild, return}. spec_of(name) -> toolbox.ToolSpec or
    None for an unknown tool. blocked: tools a plan may not hold (itself among them)."""
    problems = []
    steps_in = spec.get("steps")
    if not isinstance(steps_in, list) or not steps_in:
        raise PlanError(["steps must be a list of {id, tool, args}, at least one"])
    if len(steps_in) > MAX_STEPS:
        raise PlanError([f"{len(steps_in)} steps: a plan holds at most {MAX_STEPS} (split it)"])
    on_error = str(spec.get("on_error") or "stop").lower()
    if on_error not in ON_ERROR:
        problems.append(f"on_error must be one of {', '.join(ON_ERROR)} (got {spec.get('on_error')!r})")
        on_error = "stop"
    doc = spec.get("doc")
    if doc is not None and not isinstance(doc, str):
        problems.append("doc is a file path or 'active'")
        doc = None
    if isinstance(doc, str) and doc.strip().lower() in ("", "active", "current"):
        doc = "active" if doc.strip() else None

    steps, seen = [], {}
    for index, raw in enumerate(steps_in):
        label = f"step {index + 1}"
        if not isinstance(raw, dict):
            problems.append(f"{label}: must be an object {{id, tool, args}}")
            continue
        extra = sorted(set(raw) - {"id", "tool", "args", "when"})
        if extra:
            problems.append(f"{label}: unknown key(s) {', '.join(extra)} (a step has id, tool, args, when)")
        ident = raw.get("id")
        if ident is None:
            ident = f"s{index + 1}"
        if not isinstance(ident, str) or not ID_RE.match(ident):
            problems.append(f"{label}: id {ident!r} must be a name of letters, digits and '_'")
            ident = f"s{index + 1}"
        label = f"step '{ident}'"
        if ident in seen:
            problems.append(f"{label}: the id is used twice (steps {seen[ident] + 1} and {index + 1})")
        tool = raw.get("tool")
        args = raw.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            problems.append(f"{label}: args must be an object of the tool's arguments")
            args = {}
        tool_spec = None
        if not isinstance(tool, str) or not tool:
            problems.append(f"{label}: tool is missing")
            tool = ""
        elif tool in blocked:
            problems.append(f"{label}: '{tool}' cannot be a step of a plan"
                            + (" (a plan inside a plan)" if tool == "sw_batch" else ""))
        else:
            tool_spec = spec_of(tool)
            if tool_spec is None:
                problems.append(f"{label}: no tool '{tool}'")

        refs, late = set(), []
        try:
            found = []
            collect_refs(args, found)
            for expr, source in found:
                for name in jpath.root_names(expr):
                    refs.add(name)
                    if name not in seen:
                        late.append((source, name))
        except jpath.PathError as exc:
            problems.append(f"{label}: a reference does not parse: {exc} (a literal '$' is written '$$')")
        when = None
        if raw.get("when") is not None:
            if not isinstance(raw["when"], str):
                problems.append(f"{label}: when must be an expression (text)")
            else:
                try:
                    when = jpath.compile(raw["when"])
                    for name in jpath.root_names(when):
                        refs.add(name)
                        if name not in seen:
                            late.append((f"when: {raw['when']}", name))
                except jpath.PathError as exc:
                    problems.append(f"{label}: when does not parse: {exc}")
        for source, name in late:
            known = ", ".join(seen) or "none"
            problems.append(f"{label}: {source} refers to '{name}', which is not an earlier step "
                            f"(earlier steps: {known})")
        if tool_spec is not None:
            skip = {key for key, item in args.items() if has_ref(key) or has_ref(item)}
            for problem in tool_spec.problems(args, skip):
                problems.append(f"{label} ({tool}): {problem}")
        seen.setdefault(ident, index)
        steps.append(Step(ident, tool, args, when, refs, index))

    returns = {}
    wanted = spec.get("return")
    if wanted is not None:
        if not isinstance(wanted, dict):
            problems.append("return must be an object {step id: 'projection of that step's result'}")
        else:
            for key, path in wanted.items():
                if key not in seen:
                    problems.append(f"return: '{key}' is not a step id (steps: {', '.join(seen)})")
                    continue
                if path is None or path is True or (isinstance(path, str) and path.strip() in ("", "@", "*")):
                    returns[key] = None   # the step's whole result
                    continue
                if not isinstance(path, str):
                    problems.append(f"return '{key}': the projection must be text (a JMESPath of the step's result)")
                    continue
                try:
                    expr = jpath.compile(path)
                    unknown = sorted(n for n in jpath.root_names(expr, bare=False) if n not in seen)
                    if unknown:
                        problems.append(f"return '{key}': ${', $'.join(unknown)} is not a step id "
                                        f"(steps: {', '.join(seen)})")
                    returns[key] = expr
                except jpath.PathError as exc:
                    problems.append(f"return '{key}': {exc}")

    if on_error == "rollback":
        for step in steps[:-1]:
            if step.tool in SAVERS:
                problems.append(f"step '{step.id}' ({step.tool}) saves a file and is not the last step: with "
                                "on_error='rollback' nothing could bring the file back. Make it the last step, "
                                "or use on_error='stop'")
    if problems:
        raise PlanError(problems)
    heavy = [f"{s.id}:{s.tool}" for s in steps if s.tool in HEAVY]
    return Plan(steps, doc, on_error, bool(spec.get("defer_rebuild", True)), returns, heavy)


# --- dry run: the names a plan takes from the document (pure part) ------------------------------


def _strings(value) -> list:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [k for k in value if isinstance(k, str)]
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str)]
    return []


def names_to_check(plan: Plan, spec_of) -> dict:
    """What a dry run looks up in the document: {features: [(step, name)], dimensions:
    [(step, name)], files: [(step, path)], unchecked_from: step id or None}; pure.

    A name an earlier step of the plan creates (its `name` argument, or that argument's
    default) is not looked up; neither is anything that holds a reference. After a step
    that switches documents the document is not the one at hand, so the look-ups stop there
    (unchecked_from)."""
    out = {"features": [], "dimensions": [], "files": [], "unchecked_from": None}
    created = set()
    known = True
    for step in plan.steps:
        for arg in FILE_ARGS_OF.get(step.tool, ()):
            for path in _strings(step.args.get(arg)):
                if not has_ref(path):
                    out["files"].append((step.id, path))
        if known:
            feature_args = FEATURE_ARGS_OF.get(step.tool, ()) + tuple(a for a in step.args if a in FEATURE_ARGS)
            for arg in dict.fromkeys(feature_args):
                for name in _strings(step.args.get(arg)):
                    if not has_ref(name) and name not in created:
                        out["features"].append((step.id, name))
            for arg in DIMENSION_ARGS_OF.get(step.tool, ()):
                for name in _strings(step.args.get(arg)):
                    parts = name.split("@")
                    if has_ref(name) or (len(parts) > 1 and parts[1] in created):
                        continue
                    out["dimensions"].append((step.id, name))
        if step.tool in SWITCHERS:
            if known:
                out["unchecked_from"] = step.id
            known = False
        tool_spec = spec_of(step.tool)
        for key in ("name", "new_name"):
            value = step.args.get(key, tool_spec.defaults.get(key) if tool_spec is not None else None)
            if isinstance(value, str) and not has_ref(value):
                created.add(value)
    return out


# --- the run's state ----------------------------------------------------------------------------


class State:
    """What a running plan has done so far; read by the reply's waiter and the dialog watch."""

    def __init__(self):
        self.lock = threading.Lock()
        self.results: dict = {}
        self.status: dict = {}
        self.errors: dict = {}
        self.timings: dict = {}
        self.current = None
        self.dialogs: list = []
        self.step_dialogs: dict = {}
        self.blocked = None
        self.rollback = None
        self.rebuild_errors: list = []
        self.notes: list = []
        self.deferred = None
        self.total_ms = None

    def progress(self) -> dict:
        """Where a running plan stands (for a reply that does not wait for its end)."""
        return {"done": sum(1 for s in self.status.values() if s != "error"), "failed": sorted(self.errors),
                "at": self.current}

    def take_dialog(self, step_id):
        with self.lock:
            return self.step_dialogs.pop(step_id, None)


# --- dialogs ------------------------------------------------------------------------------------

CANCEL_IDS = (2, 8, 3)   # cancel, close, abort: the answers that decline whatever is asked


def safe_button(buttons: list) -> dict | None:
    """The button a plan may press by itself: one that cancels, else the only one there is
    (a message with just OK); None when the dialog asks a real question. Pure."""
    enabled = [b for b in buttons or () if b.get("enabled", True)]
    for ident in CANCEL_IDS:
        for button in enabled:
            if button.get("id") == ident:
                return button
    return enabled[0] if len(enabled) == 1 else None


class DialogWatch(threading.Thread):
    """Looks for a modal SolidWorks dialog while the plan runs (pure Win32, off the COM thread)."""

    def __init__(self, state: State, pids, interval_s: float):
        super().__init__(name="sw-batch-dialogs", daemon=True)
        self.state, self.pids, self.interval = state, pids, interval_s
        self._stop = threading.Event()
        self._handled = set()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        last, seen = None, 0
        while not self._stop.wait(self.interval):
            try:
                found = dialogs.questions(dialogs.blocking(pids=self.pids()))
            except Exception:  # noqa: BLE001 - the watch never breaks a plan
                continue
            if not found:
                last, seen = None, 0
                self.state.blocked = None
                continue
            hwnd = found[0].get("hwnd")
            seen = seen + 1 if hwnd == last else 1
            last = hwnd
            if seen < 2:       # seen on two looks in a row: a box a tool answers itself is not reported
                continue
            try:
                self.handle(found)
            except Exception as exc:  # noqa: BLE001
                self.state.blocked = dialogs.blocking_reply(found, "sw_batch")
                self.state.notes.append(f"dialog watch: {type(exc).__name__}: {exc}")

    def handle(self, found: list) -> None:
        first = found[0]
        hwnd = first.get("hwnd")
        if hwnd in self._handled:          # pressed, and still there: it needs a person
            self.state.blocked = dialogs.blocking_reply(found, "sw_batch")
            return
        self._handled.add(hwnd)
        step = self.state.current
        button = safe_button(first.get("buttons"))
        note = {"step": step, **dialogs.public(first), "pressed": None}
        if button is not None:
            answer = dialogs.respond(button.get("id") or button.get("text"), hwnd=hwnd, pids=self.pids())
            note["pressed"] = button.get("text") or f"id {button.get('id')}"
            note["closed"] = bool(answer.get("closed"))
            if not answer.get("closed"):
                self.state.blocked = dialogs.blocking_reply(found, "sw_batch")
        else:
            self.state.blocked = dialogs.blocking_reply(found, "sw_batch")
        with self.state.lock:
            self.state.dialogs.append(note)
            # A box the plan dismissed makes its step an error. One left for a person does not:
            # they answer it (dialog_respond) and the step ends with what the tool then says.
            if step is not None and button is not None:
                self.state.step_dialogs[step] = note
        try:
            journal.record("sw_batch_dialog", {"step": step}, {"ok": True, "dialogs": [note],
                                                               "pressed": note["pressed"]})
        except Exception:  # noqa: BLE001
            pass


def dialog_error(note: dict, tool: str) -> str:
    text = dialogs.summary([{"title": note.get("title"), "text": note.get("text"),
                             "buttons": [{"text": b} for b in note.get("buttons") or ()]}])
    pressed = f" It was answered with '{note['pressed']}'." if note.get("pressed") else \
        " It was left for dialog_respond."
    return f"Unexpected dialog during '{tool}': {text}.{pressed}"


# --- parameter steps done together (pure) --------------------------------------------------------


def pairs_of_step(tool: str, args: dict) -> dict | None:
    """{name: value} a parameter step sets; None when that cannot be told from its arguments
    (the list form, an argument missing or of another kind) - the step then runs by itself."""
    wanted = MERGE_ARGS.get(tool)
    if wanted is None or set(args) - set(wanted):
        return None
    if len(wanted) == 1:
        values = args.get(wanted[0])
        return dict(values) if isinstance(values, dict) and values else None
    name, value = args.get(wanted[0]), args.get(wanted[1])
    if not isinstance(name, str) or not name or value is None or isinstance(value, bool):
        return None
    return {name: value}


def units(steps: list, merge: bool = True) -> list:
    """The plan as runs of steps: [[step], [step, step], ...]. A run of two or more is
    consecutive parameter steps of one family that ONE many-at-once call can do: none has a
    `when`, none takes a value from another step of the run."""
    out = []
    for step in steps:
        family = MERGE.get(step.tool) if merge else None
        last = out[-1] if out else None
        if (family and step.when is None and last is not None and last[0].when is None
                and MERGE.get(last[0].tool) == family and not (step.refs & {s.id for s in last})):
            last.append(step)
        else:
            out.append([step])
    return out


def merged_call(group: list, resolved: list) -> tuple | None:
    """(tool, arguments) of the one call that does a run of parameter steps, from each step's
    resolved arguments; None when a step does not fit (it then runs by itself). A name set
    twice takes its last value, as it would step by step."""
    values = {}
    for step, args in zip(group, resolved):
        pairs = pairs_of_step(step.tool, args)
        if pairs is None:
            return None
        for name, value in pairs.items():
            values.pop(name, None)
            values[name] = value
    tool, argument = MERGED_TOOL[MERGE[group[0].tool]]
    return tool, {argument: values}


# --- rollback -----------------------------------------------------------------------------------

SW_DOC_PART = 1
SW_SAVE_SILENT_COPY = 1 | 2   # swSaveAsOptions_Silent | swSaveAsOptions_Copy
DOC_EXTENSIONS = {1: ".sldprt", 2: ".sldasm", 3: ".slddrw"}


def _tree(session) -> list:
    """The features a document's state is told by: a part's history, else the whole tree."""
    if int(session._model.GetType()) == SW_DOC_PART:
        return session._history()
    return list(session._iter_features())


def fingerprint(session) -> dict:
    """What "the same document" is compared by: the features (ID, name, type, suppressed),
    the equations and the mass properties."""
    model = session._model
    out = {"type": int(model.GetType())}
    try:
        out["features"] = [[int(f.GetID()), f.Name, f.GetTypeName2(), bool(session._is_suppressed(f))]
                           for f in _tree(session)]
    except Exception as exc:  # noqa: BLE001
        out["features"] = f"unread: {exc}"
    try:
        out["equations"] = [e["equation"] for e in session._equation_entries()]
    except Exception:  # noqa: BLE001
        out["equations"] = None
    try:
        props = session.get_mass_properties()["mass_properties"]
        out["mass"] = {"volume_mm3": props.get("volume_mm3"), "surface_area_mm2": props.get("surface_area_mm2"),
                       "center_of_mass_mm": props.get("center_of_mass_mm")}
    except Exception:  # noqa: BLE001 - an empty part has none
        out["mass"] = None
    return out


def _close(a, b, rel=1e-9, floor=1e-6) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= max(floor, rel * max(abs(a), abs(b)))


def differences(before: dict, after: dict) -> list:
    """How two fingerprints differ, in words; [] when they are the same document state. Pure."""
    out = []
    old, new = before.get("features"), after.get("features")
    if isinstance(old, list) and isinstance(new, list):
        old_ids = {row[0]: row for row in old}
        new_ids = {row[0]: row for row in new}
        added = [row[1] for ident, row in new_ids.items() if ident not in old_ids]
        gone = [row[1] for ident, row in old_ids.items() if ident not in new_ids]
        if added:
            out.append(f"features added: {', '.join(added[:10])}")
        if gone:
            out.append(f"features missing: {', '.join(gone[:10])}")
        for ident, row in old_ids.items():
            now = new_ids.get(ident)
            if now is None:
                continue
            if now[1] != row[1]:
                out.append(f"feature '{row[1]}' is now '{now[1]}'")
            if now[3] != row[3]:
                out.append(f"feature '{row[1]}' is now {'suppressed' if now[3] else 'unsuppressed'}")
        if not added and not gone and [r[0] for r in old] != [r[0] for r in new]:
            out.append("the feature order changed")
    elif old != new:
        out.append("the feature tree could not be compared")
    if before.get("equations") != after.get("equations"):
        out.append("the equations differ")
    a, b = before.get("mass"), after.get("mass")
    if (a is None) != (b is None):
        out.append("mass properties: " + ("gone" if b is None else "the part was empty before"))
    elif a is not None:
        for key in ("volume_mm3", "surface_area_mm2"):
            if not _close(a.get(key), b.get(key)):
                out.append(f"{key}: {a.get(key)} -> {b.get(key)}")
        ca, cb = a.get("center_of_mass_mm") or (), b.get("center_of_mass_mm") or ()
        if len(ca) != len(cb) or any(not _close(x, y, floor=1e-5) for x, y in zip(ca, cb)):
            out.append(f"centre of mass: {list(ca)} -> {list(cb)}")
    return out


class Checkpoints:
    """The states to go back to with on_error='rollback' (see the module doc)."""

    def __init__(self, session, tag: str):
        self.session = session
        self.tag = tag
        self.before = script_tool.open_titles(session)
        self.points: dict = {}
        self.copies: list = []

    def _folder(self) -> str:
        path = os.path.join(journal.home(), "checkpoints")
        os.makedirs(path, exist_ok=True)
        return path

    def take(self) -> None:
        """Before a step that changes something: fix the current document's state, once."""
        model = self.session._model
        if model is None:
            return
        title = model.GetTitle()
        if title in self.points or self.before is None or title not in self.before["docs"]:
            return   # fixed already, or a document the plan itself opened (it is closed on rollback)
        path = model.GetPathName() or ""
        dirty = bool(model.GetSaveFlag())
        point = {"title": title, "path": path, "dirty": dirty, "type": int(model.GetType()),
                 "fingerprint": fingerprint(self.session)}
        if path and not dirty and os.path.isfile(path):
            point["source"] = "file"
        else:
            point["source"] = "copy"
            point["made"] = script_tool.made_state(self.session)
            point["dimensions"] = self._dimensions()
            point["copy"] = self._save_copy(model, point)
        self.points[title] = point

    def _dimensions(self) -> dict | None:
        try:
            return {d["name"]: d["value"] for d in self.session.list_dimensions()["dimensions"] if d["driving"]}
        except Exception:  # noqa: BLE001 - an assembly: no dimension list
            return None

    def _save_copy(self, model, point: dict) -> str | None:
        """A copy of the document as it is now, beside nothing of the user's: "save as copy"
        leaves the open document, its path and its unsaved state as they are."""
        ext = DOC_EXTENSIONS.get(point["type"], ".sldprt")
        stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(point["title"])[0])[:60] or "document"
        target = os.path.join(self._folder(), f"{self.tag}_{stem}{ext}")
        try:
            model.SaveAs3(target, 0, SW_SAVE_SILENT_COPY)
        except Exception as exc:  # noqa: BLE001
            point["copy_error"] = f"{type(exc).__name__}: {exc}"
            return None
        if not os.path.isfile(target):
            point["copy_error"] = "SolidWorks wrote no copy"
            return None
        self.copies.append(target)
        return target

    # --- going back ---------------------------------------------------------------------

    def restore(self) -> dict:
        session = self.session
        report = {"verified": True, "documents": {}, "closed_documents": []}
        try:
            script_tool._close_open_sketch(session)
        except Exception:  # noqa: BLE001
            pass
        report["closed_documents"] = self._close_made()
        for title, point in self.points.items():
            entry = self._restore_one(point)
            report["documents"][title] = entry
            if not entry.get("verified"):
                report["verified"] = False
        current = (self.before or {}).get("current")
        try:
            session._model = next((d for d in session._open_documents() if d.GetTitle() == current), None) \
                if current else None
        except Exception:  # noqa: BLE001
            pass
        return report

    def _close_made(self) -> list:
        """Close what the plan created or opened into a window; nothing of it is saved."""
        session = self.session
        closed = []
        if self.before is None:
            return closed
        try:
            documents = session._open_documents()
        except Exception:  # noqa: BLE001
            return closed
        current = session._model.GetTitle() if session._model is not None else None
        for doc in documents:
            try:
                title = doc.GetTitle()
                if title in self.before["docs"]:
                    continue
                if doc.GetPathName() and not doc.Visible:
                    continue   # a file an assembly loaded for itself: not a document of the plan
                session._sw.CloseDoc(title)
                closed.append(title)
                if title == current:
                    session._model = None
            except Exception:  # noqa: BLE001
                continue
        return closed

    def _find(self, title: str):
        return next((d for d in self.session._open_documents() if d.GetTitle() == title), None)

    def _restore_one(self, point: dict) -> dict:
        session = self.session
        title = point["title"]
        entry = {"method": point["source"], "verified": False}
        model = self._find(title)
        if model is None:
            entry["problem"] = "the document is no longer open"
            if point["source"] == "file":
                entry["note"] = f"its file is as it was: {point['path']}"
            elif point.get("copy"):
                entry["copy"] = point["copy"]
            return entry
        session._model = model
        try:
            if not differences(point["fingerprint"], fingerprint(session)) \
                    and bool(model.GetSaveFlag()) == point["dirty"]:
                entry.update(method="unchanged", verified=True)
                return entry
        except Exception:  # noqa: BLE001 - go on and restore
            pass
        try:
            if point["source"] == "file":
                self._reload(model, point)
            else:
                entry["undone"] = self._undo(point)
        except Exception as exc:  # noqa: BLE001
            entry["problem"] = f"{type(exc).__name__}: {exc}"
        model = self._find(title)
        if model is None:
            entry.setdefault("problem", "the document did not come back")
            return entry
        session._model = model
        left = differences(point["fingerprint"], fingerprint(session))
        entry["verified"] = not left
        if left:
            entry["differences"] = left
            if point.get("copy"):
                entry["copy"] = point["copy"]
                entry["note"] = "The state before the plan is in `copy`."
            elif point.get("copy_error"):
                entry["note"] = f"No copy was saved before the plan: {point['copy_error']}."
        return entry

    def _reload(self, model, point: dict) -> None:
        session = self.session
        session._require_model()   # ReloadOrReplace acts on the active document
        model.ReloadOrReplace(False, point["path"], True)
        session._model = None      # the old object went with the reload

    def _undo(self, point: dict) -> dict:
        session = self.session
        report = {}
        if point.get("made") is not None:
            report.update(script_tool.after_failure(session, point["made"], True))
        old = point.get("dimensions")
        if old:
            try:
                now = {d["name"]: d["value"] for d in session.list_dimensions()["dimensions"] if d["driving"]}
                back = {name: value for name, value in old.items()
                        if name in now and not _close(now[name], value, floor=1e-7)}
                if back:
                    from . import batch
                    batch.set_dimensions(session, back)
                    report["dimensions_restored"] = sorted(back)
            except Exception as exc:  # noqa: BLE001
                report["dimensions_problem"] = f"{type(exc).__name__}: {exc}"
        before = point["fingerprint"].get("features")
        if isinstance(before, list):
            try:
                now = {int(f.GetID()): f for f in _tree(session)}
                for ident, name, _kind, suppressed in before:
                    feat = now.get(ident)
                    if feat is None:
                        continue
                    if feat.Name != name:   # renamed by a step: its old name back
                        feat.Name = name
                        report.setdefault("names_restored", []).append(name)
                    if bool(session._is_suppressed(feat)) != suppressed:
                        session.suppress_feature(name, suppressed)
                        report.setdefault("suppression_restored", []).append(name)
            except Exception as exc:  # noqa: BLE001
                report["restore_problem"] = f"{type(exc).__name__}: {exc}"
        try:
            session._require_model().ForceRebuild3(False)
        except Exception:  # noqa: BLE001
            pass
        return report

    def cleanup(self, keep: bool) -> None:
        """Remove the copies saved aside, unless a rollback could not be verified."""
        if keep:
            return
        for path in self.copies:
            try:
                os.remove(path)
            except OSError:
                pass
        self.copies = []



# --- the run (COM thread) -----------------------------------------------------------------------


def _open_doc(session, toolbox, doc: str) -> dict:
    """The plan's `doc`: 'active' takes SolidWorks' active document when the server has none
    of its own; a path opens the file, or switches to it when it is open already."""
    if doc == "active":
        if session._model is not None:
            return {"ok": True, "current": session._model.GetTitle()}
        active = session._ensure().ActiveDoc
        if active is None:
            raise SolidWorksError("doc='active': no document is open in SolidWorks.")
        from .. import binding
        return toolbox.call("activate_document", {"title": binding.wrap(active, session._mod.IModelDoc2).GetTitle()})
    path = os.path.abspath(doc)
    for document in session._open_documents():
        opened = document.GetPathName() or ""
        if opened and os.path.normcase(os.path.abspath(opened)) == os.path.normcase(path):
            return toolbox.call("activate_document", {"title": document.GetTitle()})
    if not os.path.isfile(path):
        raise SolidWorksError(f"doc: no file '{doc}' and no open document with that path.")
    tool = "open_assembly" if path.lower().endswith(".sldasm") else "open_part"
    return toolbox.call(tool, {"path": path})


def _failing(session) -> list:
    """The features that fail to rebuild in the current document now."""
    try:
        if session._model is None:
            return []
        return [{"name": f.get("name"), "type": f.get("type"), "error": f.get("error", f.get("code"))}
                for f in session._failing_features()]
    except Exception:  # noqa: BLE001 - a drawing, a document that went
        return []


def _run_step(session, toolbox, step: Step, state: State, checkpoints) -> bool:
    """One step, as a separate call of its tool would be; False when it failed."""
    state.current = step.id
    t0 = time.perf_counter()
    try:
        if step.when is not None and not jpath.truthy(step.when.search(state.results)):
            state.status[step.id] = "skipped"
            return True
        args = resolve(step.args, state.results, state.status)
        if checkpoints is not None and modifies(step.tool):
            checkpoints.take()
        if step.tool == "flow_solve" and "timeout_s" not in args:
            args = {**args, "timeout_s": 5}   # the solve is a job of its own: do not wait for it here
        result = toolbox.call(step.tool, args)
    except (SolidWorksError, jpath.PathError) as exc:
        result = {"ok": False, "error": str(exc)}
    state.timings[step.id] = round((time.perf_counter() - t0) * 1000)
    note = state.take_dialog(step.id)
    if note is not None:
        own = "" if result.get("ok", True) else f" The tool said: {result.get('error')}"
        result = {**result, "ok": False, "error": dialog_error(note, step.tool) + own}
    state.results[step.id] = result
    if result.get("ok") is False:
        state.status[step.id] = "error"
        state.errors[step.id] = str(result.get("error", "failed"))[:ERROR_LIMIT]
        return False
    state.status[step.id] = "ok"
    return True


def _run_merged(session, toolbox, group: list, state: State, checkpoints) -> bool:
    """A run of parameter steps as ONE call of the many-at-once tool (one rebuild, its
    all-or-nothing check). False when it was not done that way - a step that does not fit, a
    reference without a value, the call refused (it then changed nothing): the caller runs
    the steps one by one, as separate calls would, and the error lands on its step."""
    try:
        resolved = [resolve(step.args, state.results, state.status) for step in group]
    except (SolidWorksError, jpath.PathError):
        return False
    call = merged_call(group, resolved)
    if call is None:
        return False
    state.current = group[0].id
    if checkpoints is not None:
        checkpoints.take()
    t0 = time.perf_counter()
    try:
        result = toolbox.call(*call)
    except SolidWorksError:
        result = {"ok": False}
    note = state.take_dialog(group[0].id)
    if note is None and result.get("ok") is False:
        return False
    spent = round((time.perf_counter() - t0) * 1000 / len(group))
    ids = [step.id for step in group]
    if note is not None:
        own = "" if result.get("ok", True) else f" The tool said: {result.get('error')}"
        result = {**result, "ok": False, "error": dialog_error(note, call[0]) + own}
    for step in group:
        state.timings[step.id] = spent
        state.results[step.id] = {**result, "merged_steps": ids, "ran_as": call[0]}
        if note is not None:
            state.status[step.id] = "error"
            state.errors[step.id] = result["error"][:ERROR_LIMIT]
        else:
            state.status[step.id] = "ok"
    return True


def execute(session, toolbox, plan: Plan, state: State, pids=None, watch_s: float = 1.5, tag: str = "plan") -> dict:
    """Run the plan on the COM thread, inside ONE guarded call; returns the reply."""
    t0 = time.perf_counter()
    watch = None
    if watch_s > 0 and pids is not None and os.name == "nt":
        watch = DialogWatch(state, pids, watch_s)
        watch.start()
    checkpoints = None
    keep_copies = False
    merged = []
    try:
        if plan.on_error == "rollback":
            checkpoints = Checkpoints(session, tag)
        failed = False
        if plan.doc:
            try:
                opened = _open_doc(session, toolbox, plan.doc)
                if opened.get("ok") is False:
                    raise SolidWorksError(str(opened.get("error")))
            except SolidWorksError as exc:
                state.errors["doc"] = str(exc)[:ERROR_LIMIT]
                failed = True
        for unit in units(plan.steps, plan.defer):
            if failed and plan.on_error != "continue":
                break
            if len(unit) > 1 and _run_merged(session, toolbox, unit, state, checkpoints):
                merged.append([step.id for step in unit])
                failed = failed or any(state.status.get(step.id) == "error" for step in unit)
                continue
            for step in unit:
                if failed and plan.on_error != "continue":
                    break
                if not _run_step(session, toolbox, step, state, checkpoints):
                    failed = True
                if not plan.defer:
                    try:
                        session._wake_all()   # as between separate calls: the view and the tree come back on
                    except Exception:  # noqa: BLE001
                        pass
        state.current = None

        if failed and plan.on_error == "rollback" and checkpoints is not None:
            state.rollback = checkpoints.restore()
            keep_copies = not state.rollback.get("verified")
            for ident, status in list(state.status.items()):
                if status == "ok":
                    state.status[ident] = "rolled_back"
            written = _files_written(plan, state)
            if written:
                state.rollback["not_undone"] = written
        else:
            if merged:
                state.deferred = {"merged_steps": merged, "rebuilds_saved": sum(len(ids) - 1 for ids in merged)}
            if any(modifies(s.tool) for s in plan.steps if state.status.get(s.id) == "ok"):
                state.rebuild_errors = _failing(session)
    finally:
        state.current = None
        if watch is not None:
            watch.stop()
        if checkpoints is not None:
            checkpoints.cleanup(keep_copies)
    state.total_ms = round((time.perf_counter() - t0) * 1000)
    reply = shape_reply(plan, state)
    if any(step.tool in guard.HEAVY for step in plan.steps):
        try:   # here, with CommandInProgress still set: the same question costs a second after the call
            guard._note_load(session, reply)
        except Exception:  # noqa: BLE001
            pass
    return reply


def after(session, state: State, result):
    """After the plan's guarded call has ended (COM thread): is anything still switched off?

    Upstream's _quiet_ui switches the view, the feature tree and the sketch display of every
    document a call stilled back on when the OUTERMOST call ends - in its `finally`, so also
    after an error, a rollback or a dialog. This is the check that it did: nothing left in the
    session's list of stilled documents and no call still open. It asks SolidWorks nothing:
    the first COM call after the redraw waits for SolidWorks to finish drawing (1.4 s measured
    on a new part), which every plan would pay for a line of reassurance."""
    try:
        pending = len(session._to_wake)
        if pending:
            session._wake_all()
        report = {"restored": True}
        if pending:
            report["switched_back_on_late"] = pending
        if session._quiet_depth:
            report = {"restored": False, "problem": "a call is still open on the COM thread"}
    except Exception as exc:  # noqa: BLE001
        report = {"restored": False, "problem": f"{type(exc).__name__}: {exc}"}
    if isinstance(result, dict):
        result["ui"] = report
    return result


def _files_written(plan: Plan, state: State) -> list:
    """The files the plan's finished steps wrote: a rollback leaves them."""
    out = []
    for step in plan.steps:
        result = state.results.get(step.id)
        if not isinstance(result, dict) or result.get("ok") is False or not (step.tool in HEAVY or step.tool in SAVERS
                                                                              or step.tool.startswith("save_")):
            continue
        paths = result.get("files") or [result.get("path")]
        out.extend(f"{step.id}: {p}" for p in paths if isinstance(p, str))
    return out


# --- the reply ----------------------------------------------------------------------------------


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def fit(reply: dict, limit: int = REPLY_LIMIT) -> dict:
    """The reply within `limit` bytes: the biggest projections are replaced by a note until
    it fits (then errors are shortened); `truncated` says so. Pure."""
    if _size(reply) <= limit:
        return reply
    reply = dict(reply)
    reply["truncated"] = True
    result = dict(reply.get("result") or {})
    reply["result"] = result
    for key in sorted(result, key=lambda k: -_size(result[k])):
        if _size(reply) <= limit:
            return reply
        size = _size(result[key])
        if size > 200:
            result[key] = {"truncated": True, "bytes": size,
                           "hint": "narrow the projection in `return` (a field, [0], [*].name)"}
    for key in ("rebuild_errors", "dialogs"):
        if _size(reply) > limit and isinstance(reply.get(key), list) and len(reply[key]) > 5:
            reply[key] = reply[key][:5] + [{"more": len(reply[key]) - 5}]
    errors = dict(reply.get("errors") or {})
    reply["errors"] = errors
    for key in sorted(errors, key=lambda k: -len(str(errors[k]))):
        if _size(reply) <= limit:
            break
        errors[key] = str(errors[key])[:300] + "…"
    if _size(reply) > limit:   # a hundred steps of long ids: the per-step maps go last
        for key in ("timings_ms", "result"):
            reply[key] = {"truncated": True, "entries": len(reply.get(key) or {})}
            if _size(reply) <= limit:
                break
    return reply


def shape_reply(plan: Plan, state: State) -> dict:
    """{ok, result, errors, timings_ms, rebuild_errors, truncated} (+ what applies)."""
    if plan.returns:
        result = {}
        for key, expr in plan.returns.items():
            status = state.status.get(key, "not_run")
            if status != "ok" and key not in state.results:
                result[key] = None   # skipped or never run: `not_ok` says which
                continue
            try:
                own = state.results.get(key)
                result[key] = own if expr is None else expr.search(own, state.results)
            except jpath.PathError as exc:
                result[key] = {"error": str(exc)}
    else:
        result = {step.id: state.status.get(step.id, "not_run") for step in plan.steps}
    reply = {"ok": not state.errors, "result": result, "errors": dict(state.errors),
             "timings_ms": dict(state.timings), "rebuild_errors": list(state.rebuild_errors), "truncated": False,
             "total_ms": state.total_ms}
    if plan.returns:
        other = {s.id: state.status.get(s.id, "not_run") for s in plan.steps if state.status.get(s.id) != "ok"}
        if other:
            reply["not_ok"] = other
    if state.rollback is not None:
        reply["rollback"] = state.rollback
    if state.deferred is not None:
        reply["deferred"] = state.deferred
    if state.dialogs:
        reply["dialogs"] = list(state.dialogs)
    if state.notes:
        reply["notes"] = list(state.notes)
    return fit(reply)


# --- dry run (COM thread, read-only) ------------------------------------------------------------


def sw_batch_check(session, plan: Plan, spec_of) -> dict:
    """dry_run: look up, without changing anything, what the plan takes from SolidWorks -
    the document, the files, and the features and dimensions it names."""
    wanted = names_to_check(plan, spec_of)
    problems = []
    for step_id, path in wanted["files"]:
        if not os.path.isfile(path):
            problems.append(f"step '{step_id}': no file '{path}'")
    document = None
    model = session._model
    if plan.doc and plan.doc != "active":
        path = os.path.abspath(plan.doc)
        opened = None
        try:
            opened = next((d for d in session._open_documents()
                           if os.path.normcase(os.path.abspath(d.GetPathName() or "?")) == os.path.normcase(path)),
                          None)
        except Exception:  # noqa: BLE001
            pass
        if opened is None and not os.path.isfile(path):
            problems.append(f"doc: no file '{plan.doc}' and no open document with that path")
        model = opened   # a file that is not open cannot be looked into without opening it
        if opened is None:
            document = {"path": path, "open": False}
    first = plan.steps[0]
    needs_document = first.tool not in SWITCHERS and (wanted["features"] or wanted["dimensions"]
                                                     or modifies(first.tool))
    looked = {"features": 0, "dimensions": 0}
    if model is None:
        if needs_document and document is None:
            if plan.doc == "active":
                try:
                    if session._ensure().ActiveDoc is None:
                        problems.append("doc='active': no document is open in SolidWorks")
                except Exception:  # noqa: BLE001
                    pass
            elif not plan.doc:
                problems.append(f"step '{first.id}' ({first.tool}) needs a current document and there is none: "
                                "start with new_part / open_part, or give doc")
    else:
        document = {"title": model.GetTitle(), "path": model.GetPathName(), "open": True}
        saved, session._model = session._model, model
        session._reading += 1
        try:
            names = None
            for step_id, name in wanted["features"]:
                if names is None:
                    names = _feature_names(session)
                looked["features"] += 1
                if name not in names:
                    close = [n for n in names if n.lower() == name.lower()]
                    problems.append(f"step '{step_id}': no feature '{name}' in '{document['title']}'"
                                    + (f" (did you mean '{close[0]}'?)" if close else ""))
            for step_id, name in wanted["dimensions"]:
                looked["dimensions"] += 1
                try:
                    found = model.Parameter(name)
                except Exception:  # noqa: BLE001
                    found = None
                if found is None:
                    problems.append(f"step '{step_id}': no dimension '{name}' in '{document['title']}'")
        finally:
            session._reading -= 1
            session._model = saved
    reply = {"ok": not problems, "dry_run": True, "steps": len(plan.steps), "problems": problems,
             "document": document, "looked_up": looked,
             "runs_as": "job (answers job_id at once)" if plan.heavy else f"one call (a job past {SYNC_S:g} s)"}
    if plan.heavy:
        reply["heavy_steps"] = plan.heavy
    if wanted["unchecked_from"]:
        reply["note"] = (f"Features and dimensions named after step '{wanted['unchecked_from']}' were not "
                         "looked up: from there on the current document is another one.")
    if problems:
        reply["error"] = f"{len(problems)} problem(s): " + "; ".join(problems[:10])
    return reply


def _feature_names(session) -> set:
    names = set()
    for feat in session._history():
        names.add(feat.Name)
        try:
            for sub in session._sub_features(feat):
                names.add(sub.Name)
        except Exception:  # noqa: BLE001
            pass
    try:
        for feat in session._iter_features():   # planes, folders, the origin: named by tools too
            names.add(feat.Name)
    except Exception:  # noqa: BLE001
        pass
    return names
