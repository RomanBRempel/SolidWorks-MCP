"""Calling a registered tool by its name from the COM thread: what sw_batch steps and the
`tools.<name>(...)` functions of a script run.

A tool is the async function FastMCP holds. Calling THAT - not the session method behind
it - is what makes a step the same as a separate call: the same argument validation, the
same defaults, the same guard, journal entry, change report and expectations.

On the COM thread the function cannot wait for the COM thread's queue: it would wait for
itself. make_reentrant() lets worker.submit run the work at once when the caller already is
that thread; the tool's coroutine is then driven to its end on a private event loop of the
thread (nothing in it really waits: every COM call it awaits has finished when it returns).
"""

import asyncio
import concurrent.futures
import inspect
import threading

from ..errors import SolidWorksError

# Tools that make no sense from inside a plan or a script: they start a plan / a script of
# their own, hand the work to the queue this call already occupies, or switch the UI back on.
BLOCKED = frozenset({"sw_batch", "run_script_async", "run_saved_script_async", "release_ui"})
# From a script also: a script inside a script.
BLOCKED_IN_SCRIPT = BLOCKED | {"run_script", "run_saved_script"}

_local = threading.local()


def make_reentrant(worker) -> None:
    """worker.submit(fn) runs fn at once when called ON the COM thread (a step of a plan,
    a tool called by a script); from any other thread it queues as before."""
    if worker is None or getattr(worker, "_rbr_reentrant", False):
        return
    queued = worker.submit

    def submit(fn):
        if threading.current_thread() is not worker._thread:
            return queued(fn)
        future = concurrent.futures.Future()
        future.set_running_or_notify_cancel()
        try:
            future.set_result(fn())
        except BaseException as exc:  # noqa: BLE001 - relayed to the caller, as the queue does
            future.set_exception(exc)
        return future

    worker.submit = submit
    worker._rbr_reentrant = True


class ToolSpec:
    """What a plan needs to know about a tool before running it."""

    __slots__ = ("name", "fields", "required", "defaults", "summary", "_model")

    def __init__(self, name: str, fields, required, defaults: dict, summary: str = "", model=None):
        self.name = name
        self.fields = frozenset(fields)
        self.required = frozenset(required)
        self.defaults = dict(defaults)
        self.summary = summary
        self._model = model

    def problems(self, args: dict, skip=()) -> list:
        """What is wrong with `args`: unknown names, missing ones, values of the wrong type.
        `skip`: arguments whose value is only known when the plan runs (a `$step` reference)."""
        out = []
        unknown = sorted(set(args) - self.fields)
        if unknown:
            out.append(f"unknown argument(s) {', '.join(unknown)} (it takes: {', '.join(sorted(self.fields)) or 'none'})")
        missing = sorted(self.required - set(args))
        if missing:
            out.append(f"missing argument(s) {', '.join(missing)}")
        if self._model is None or unknown or missing:
            return out
        known = {k: v for k, v in args.items() if k not in skip}
        try:
            if not skip:
                self._model.model_validate(known)
            else:
                out.extend(self._field_problems(known))
        except Exception as exc:  # noqa: BLE001 - pydantic's ValidationError, said in one line
            out.extend(_validation_lines(exc))
        return out

    def _field_problems(self, args: dict) -> list:
        """Each given value against its own annotation (the whole model cannot be validated
        while a required argument is still a reference)."""
        from pydantic import TypeAdapter
        out = []
        fields = self._model.model_fields
        by_name = {(info.alias or name): info for name, info in fields.items()}
        for key, value in args.items():
            info = by_name.get(key)
            if info is None or info.annotation is None:
                continue
            try:
                TypeAdapter(info.annotation).validate_python(value)
            except Exception as exc:  # noqa: BLE001
                out.extend(f"{key}: {line}" for line in _validation_lines(exc))
        return out


def _validation_lines(exc) -> list:
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return [str(exc).splitlines()[0][:200]]
    out = []
    for item in errors()[:5]:
        where = ".".join(str(p) for p in item.get("loc", ()))
        out.append(f"{where + ': ' if where else ''}{item.get('msg', 'invalid value')}")
    return out


def spec_of(tool) -> ToolSpec:
    """ToolSpec of a FastMCP tool."""
    model = getattr(getattr(tool, "fn_metadata", None), "arg_model", None)
    fields, required, defaults = [], [], {}
    if model is not None:
        for name, info in model.model_fields.items():
            key = info.alias or name
            fields.append(key)
            if info.is_required():
                required.append(key)
            else:
                defaults[key] = info.default
    summary = " ".join((tool.description or "").split())
    return ToolSpec(tool.name, fields, required, defaults, summary[:160], model)


class Toolbox:
    """The registered tools, callable by name on the COM thread."""

    def __init__(self, mcp, worker):
        self._mcp = mcp
        self._worker = worker
        self._specs: dict = {}

    def _tool(self, name: str):
        try:
            return self._mcp._tool_manager.get_tool(name)
        except Exception:  # noqa: BLE001 - an mcp without a tool manager: no tool by that name
            return None

    def names(self) -> list:
        try:
            return sorted(t.name for t in self._mcp._tool_manager.list_tools())
        except Exception:  # noqa: BLE001
            return []

    def spec(self, name: str) -> ToolSpec | None:
        found = self._specs.get(name)
        if found is None:
            tool = self._tool(name)
            if tool is None:
                return None
            found = self._specs[name] = spec_of(tool)
        return found

    def signature(self, name: str) -> str:
        tool = self._tool(name)
        if tool is None:
            raise SolidWorksError(f"No tool '{name}'.")
        try:
            return f"{name}{inspect.signature(tool.fn)}"
        except (TypeError, ValueError):
            return f"{name}(...)"

    def on_com_thread(self) -> bool:
        return self._worker is not None and threading.current_thread() is self._worker._thread

    def call(self, name: str, args: dict | None = None):
        """Run tool `name` to its end, here, and return what it returns (a result dict; a
        picture a tool adds to its reply is left out). Only on the COM thread."""
        tool = self._tool(name)
        if tool is None:
            raise SolidWorksError(f"No tool '{name}'.")
        if self._worker is not None and not self.on_com_thread():
            raise SolidWorksError("A tool is called by name only from the COM thread (a plan or a script).")
        try:
            result = _drive(tool.run(dict(args or {})))
        except SolidWorksError:
            raise
        except Exception as exc:  # noqa: BLE001 - FastMCP's ToolError: bad arguments, or the tool raised
            cause = exc.__cause__
            if isinstance(cause, SolidWorksError):
                raise cause from None
            text = str(cause or exc)
            raise SolidWorksError(f"{name}: {text.splitlines()[0][:600] if text else type(exc).__name__}") from None
        if isinstance(result, (list, tuple)):   # [result, Image]: screenshot and the like
            result = next((item for item in result if isinstance(item, dict)), {"ok": True})
        if not isinstance(result, dict):
            result = {"ok": True, "result": result}
        return result


def _drive(coroutine):
    """Run a coroutine to its end on this thread's private loop. A call made from inside
    another driven call (a script run by a plan calls a tool) gets a loop of its own: asyncio
    runs one loop per thread at a time, so the outer one is set aside for the moment."""
    depth = getattr(_local, "depth", 0)
    loops = getattr(_local, "loops", None)
    if loops is None:
        loops = _local.loops = []
    while len(loops) <= depth:
        loops.append(asyncio.new_event_loop())
    loop = loops[depth]
    outer = asyncio.events._get_running_loop()
    _local.depth = depth + 1
    try:
        if outer is not None:
            asyncio.events._set_running_loop(None)
        return loop.run_until_complete(coroutine)
    finally:
        _local.depth = depth
        if outer is not None:
            asyncio.events._set_running_loop(outer)


# --- code mode: the tools as functions of a script ----------------------------------------


class ScriptTools:
    """`tools` in a run_script namespace: every server tool as a function.

        box = tools.add_box(width_mm=60, height_mm=40, depth_mm=10)
        for x in (10, 25, 40):
            tools.add_hole(diameter_mm=5, x_mm=x, y_mm=10)
        result = tools.get_mass_properties()["mass_properties"]["volume_mm3"]

    A call returns the tool's result dict and raises when the tool answers ok false (the
    script then fails and what it made is rolled back, as for any other error);
    tools.call(name, check=False, **arguments) returns the failure instead.
    tools.help() lists the names, tools.help('add_hole') gives one tool's parameters.
    """

    def __init__(self, toolbox: Toolbox, blocked=BLOCKED_IN_SCRIPT):
        object.__setattr__(self, "_toolbox", toolbox)
        object.__setattr__(self, "_blocked", frozenset(blocked))

    def call(self, name: str, /, check: bool = True, **arguments):
        if name in self._blocked:
            raise SolidWorksError(f"tools.{name} is not available inside a script.")
        result = self._toolbox.call(name, arguments)
        if check and result.get("ok") is False:
            raise SolidWorksError(f"{name}: {result.get('error', 'failed')}")
        return result

    def help(self, name: str | None = None):
        if name is None:
            return [n for n in self._toolbox.names() if n not in self._blocked]
        spec = self._toolbox.spec(name)
        if spec is None:
            raise SolidWorksError(f"No tool '{name}'.")
        return {"signature": self._toolbox.signature(name), "summary": spec.summary}

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        if self._toolbox.spec(name) is None:
            raise AttributeError(f"No tool '{name}'; tools.help() lists them.")

        def tool(**arguments):
            return self.call(name, **arguments)

        tool.__name__ = name
        tool.__doc__ = self._toolbox.spec(name).summary
        return tool

    def __setattr__(self, name, value):
        raise AttributeError("tools is read-only")

    def __dir__(self):
        return self.help()
