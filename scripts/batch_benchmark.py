"""Live benchmark of sw_batch against the same steps sent one by one.

Run it with the server's own interpreter, in a process of its own, never through MCP:

    <uv tools>\\solidworks-mcp\\Scripts\\python.exe scripts\\batch_benchmark.py [folder] [--runs N] [--no-defer]

It attaches to the ONE running SolidWorks (it never starts one), works only on new parts it
creates itself and closes them without saving; the STEP files and its own journal go to
`folder` (default: a swmcp_batch_benchmark folder in the temp directory).

The plan is the acceptance scenario: new part -> sketch -> boss -> hole -> pattern -> fillet ->
set_dimensions -> rebuild -> mass properties -> STEP. Each step goes through the registered MCP
tool (the path a client's call takes, minus the transport), so "one by one" is ten tool calls
and "batch" is one sw_batch call with the same ten steps. It prints, per run: the time of
each step, the rebuilds SolidWorks was asked for, and whether both ways gave the same part
(feature list, mass properties, solids in the STEP file).

Two times are given for each way: `total_s` - until the (last) reply, which is what the caller
waits for - and `settled_s` - until SolidWorks has answered one more trivial call. The view and
the feature tree are drawn when a call ends; a plan ends once, so SolidWorks draws the whole
part then, and the NEXT call waits for that. Counting only the reply would flatter the plan.
"""

import asyncio
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = os.path.abspath(ARGS[0]) if ARGS else os.path.join(tempfile.gettempdir(), "swmcp_batch_benchmark")
RUNS = int(sys.argv[sys.argv.index("--runs") + 1]) if "--runs" in sys.argv else 3
DEFER = "--no-defer" not in sys.argv
os.makedirs(ROOT, exist_ok=True)
os.environ["SWMCP_HOME"] = os.path.join(ROOT, "home")  # own journal and ownership records

from solidworks_mcp import server  # noqa: E402
from solidworks_mcp.rbr import register  # noqa: E402

register(server)
MANAGER = server.mcp._tool_manager
HAS_BATCH = any(t.name == "sw_batch" for t in MANAGER.list_tools())
COUNTS = {"rebuilds": 0, "rebuild_s": 0.0}


def plan(step_path: str) -> list:
    """The ten steps; `$id.path` refers to an earlier step's result."""
    return [
        {"id": "part", "tool": "new_part", "args": {}},
        {"id": "sketch", "tool": "sketch_rect",
         "args": {"on": "front", "corner_mm": [0, 0, 0], "width_mm": 60, "height_mm": 40, "name": "SK_BASE"}},
        {"id": "boss", "tool": "extrude_sketch", "args": {"sketch": "SK_BASE", "depth_mm": 10, "name": "Base"}},
        {"id": "hole", "tool": "add_hole", "args": {"diameter_mm": 5, "x_mm": 10, "y_mm": 10, "name": "Hole"}},
        {"id": "pattern", "tool": "add_linear_pattern",
         "args": {"count": 3, "spacing_mm": 15, "direction": "+x", "feature_name": "Hole"}},
        {"id": "fillet", "tool": "add_fillet", "args": {"radius_mm": 2, "edges": "z", "name": "Fillet"}},
        {"id": "dims", "tool": "set_dimensions", "args": {"values": {"$sketch.dimensions.width": 70}}},
        {"id": "rebuild", "tool": "rebuild", "args": {}},
        {"id": "mass", "tool": "get_mass_properties", "args": {}},
        {"id": "step", "tool": "export", "args": {"path": step_path}},
    ]


def count_rebuilds() -> None:
    """Count and time the rebuilds SolidWorks is asked for (ForceRebuild3 / EditRebuild3)."""
    mod = server._session._mod
    for name in ("ForceRebuild3", "EditRebuild3"):
        original = getattr(mod.IModelDoc2, name)
        if getattr(original, "_counted", False):
            continue

        def counted(self, *args, _orig=original, **kwargs):
            t0 = time.perf_counter()
            try:
                return _orig(self, *args, **kwargs)
            finally:
                COUNTS["rebuilds"] += 1
                COUNTS["rebuild_s"] += time.perf_counter() - t0

        counted._counted = True
        setattr(mod.IModelDoc2, name, counted)


async def tool(tool_name: str, /, **args) -> dict:
    result = await MANAGER.call_tool(tool_name, args)
    if isinstance(result, (list, tuple)):
        result = result[0]
    return result


def resolve(value, results: dict):
    """The one-by-one client's part: put earlier results into the arguments by hand."""
    if isinstance(value, str) and value.startswith("$"):
        ident, _, path = value[1:].partition(".")
        node = results[ident]
        for key in path.split("."):
            node = node[key]
        return node
    if isinstance(value, dict):
        return {resolve(k, results): resolve(v, results) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, results) for v in value]
    return value


async def fingerprint(step_path: str) -> dict:
    feats = await tool("list_features")
    mass = await tool("get_mass_properties")
    props = mass.get("mass_properties") or {}
    solids = None
    try:
        with open(step_path, encoding="latin-1") as fh:
            solids = fh.read().count("MANIFOLD_SOLID_BREP")
    except OSError:
        pass
    return {"features": [(f["name"], f["type"], f["suppressed"]) for f in feats.get("features", [])],
            "volume_mm3": round(props.get("volume_mm3", 0.0), 3),
            "area_mm2": round(props.get("surface_area_mm2", 0.0), 3),
            "step_solids": solids}


MADE = []   # titles of the parts this run created and has not closed yet


async def close() -> None:
    await tool("close_part", save=False)
    MADE.clear()


async def close_left() -> None:
    """After a failure: close the never-saved parts this run made, by title."""
    def work():
        session = server._session
        for doc in session._open_documents():
            if doc.GetTitle() in MADE and not doc.GetPathName():
                session._sw.CloseDoc(doc.GetTitle())
        session._model = None
    if MADE:
        await asyncio.wrap_future(server._worker.submit(work))
        MADE.clear()


async def note_made() -> None:
    status = await tool("get_status")
    title = (status.get("current_part") or status.get("current_document") or status.get("active_document"))
    if isinstance(title, dict):
        title = title.get("title")
    if title and title not in MADE:
        MADE.append(title)


async def one_by_one(step_path: str) -> dict:
    results, timings = {}, {}
    COUNTS.update(rebuilds=0, rebuild_s=0.0)
    t_all = time.perf_counter()
    for step in plan(step_path):
        t0 = time.perf_counter()
        out = await tool(step["tool"], **resolve(step["args"], results))
        timings[step["id"]] = round((time.perf_counter() - t0) * 1000)
        if step["tool"] == "new_part":
            await note_made()
        if not out.get("ok", True):
            raise RuntimeError(f"one by one: step {step['id']} failed: {out.get('error')}")
        results[step["id"]] = out
    total = time.perf_counter() - t_all
    counts = dict(COUNTS)
    await tool("get_status")
    settled = time.perf_counter() - t_all
    return {"total_s": round(total, 3), "settled_s": round(settled, 3), "timings_ms": timings, **counts,
            "fingerprint": await fingerprint(step_path)}


async def batched(step_path: str) -> dict:
    COUNTS.update(rebuilds=0, rebuild_s=0.0)
    t0 = time.perf_counter()
    total = None
    try:
        out = await tool("sw_batch", steps=plan(step_path), defer_rebuild=DEFER, wait_s=50,
                         **{"return": {"mass": "mass_properties.volume_mm3"}})
        while out.get("state") in ("queued", "running"):
            out = await tool("get_job", job_id=out["job_id"], wait_s=45)
            out = out.get("result") or out
        total = time.perf_counter() - t0
    finally:
        await note_made()   # whatever happened: the part the plan made is this run's to close (a get_status)
    settled = time.perf_counter() - t0
    counts = dict(COUNTS)
    if not out.get("ok", True) or out.get("errors"):
        raise RuntimeError(f"batch failed: {json.dumps(out, ensure_ascii=False, default=str)[:2000]}")
    return {"total_s": round(total, 3), "settled_s": round(settled, 3), "timings_ms": out.get("timings_ms"),
            **counts, "reply_chars": len(json.dumps(out, ensure_ascii=False, default=str)),
            "fingerprint": await fingerprint(step_path)}


async def main() -> int:
    status = await tool("get_status")
    if not status.get("ok", True):
        print("SolidWorks is not reachable:", status.get("error"))
        return 2
    count_rebuilds()
    rows = []
    for run in range(RUNS):
        single = await one_by_one(os.path.join(ROOT, f"single_{run}.step"))
        await close()
        row = {"run": run, "one_by_one": single}
        if HAS_BATCH:
            row["batch"] = await batched(os.path.join(ROOT, f"batch_{run}.step"))
            await close()
            row["same_part"] = single["fingerprint"] == row["batch"]["fingerprint"]
            row["ratio"] = round(row["batch"]["total_s"] / single["total_s"], 3)
            row["ratio_settled"] = round(row["batch"]["settled_s"] / single["settled_s"], 3)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False, default=str), flush=True)
    print("\none by one, s (reply, settled):",
          [(r["one_by_one"]["total_s"], r["one_by_one"]["settled_s"]) for r in rows])
    if HAS_BATCH:
        print(f"batch (defer_rebuild={DEFER}), s (reply, settled):",
              [(r["batch"]["total_s"], r["batch"]["settled_s"]) for r in rows])
        print("ratio batch / one by one, to the reply:", [r["ratio"] for r in rows])
        print("ratio batch / one by one, settled:", [r["ratio_settled"] for r in rows])
        print("rebuilds (one by one, batch):", [(r["one_by_one"]["rebuilds"], r["batch"]["rebuilds"]) for r in rows])
        print("same part:", [r["same_part"] for r in rows])
    return 0 if all(r.get("same_part", True) for r in rows) else 1


async def guarded_main() -> int:
    try:
        return await main()
    except RuntimeError as exc:
        print("FAIL", exc)
        return 1
    finally:
        await close_left()


if __name__ == "__main__":
    code = asyncio.run(guarded_main())
    server._worker.shutdown()
    sys.exit(code)
