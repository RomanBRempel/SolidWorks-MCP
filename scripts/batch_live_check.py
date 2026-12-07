"""Live scenarios of sw_batch / sw_context / tools.* against the running SolidWorks.

Run it with the server's own interpreter, in a process of its own, never through MCP:

    <uv tools>\\solidworks-mcp\\Scripts\\python.exe scripts\\batch_live_check.py [folder] [--only name,name]

It attaches to the ONE running SolidWorks (it never starts one), works only on parts it
creates itself - never-saved ones, and files it saves into `folder` - and closes them at the
end without saving. Its journal and ownership records go to `folder`/home. The last line it
prints is a JSON report {scenario: {ok, ...}}; tests/test_rbr_batch_live.py runs it and reads
that. Two scenarios show a SolidWorks message box for a few seconds (the dialog handling is
what they test); nothing in it needs a person.
"""

import asyncio
import json
import os
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
ROOT = os.path.abspath(ARGS[0]) if ARGS else os.path.join(tempfile.gettempdir(), "swmcp_batch_live")
ONLY = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
os.makedirs(ROOT, exist_ok=True)
os.environ["SWMCP_HOME"] = os.path.join(ROOT, "home")

from solidworks_mcp import binding, server  # noqa: E402
from solidworks_mcp.rbr import register  # noqa: E402

register(server)
MANAGER = server.mcp._tool_manager
MADE = []          # titles of never-saved parts this run created
COUNTS = {"rebuilds": 0}
RUN = time.strftime("%H%M%S")


async def tool(tool_name: str, /, **args) -> dict:
    result = await MANAGER.call_tool(tool_name, args)
    if isinstance(result, (list, tuple)):
        result = next((item for item in result if isinstance(item, dict)), result[0])
    return result


async def must(tool_name: str, /, **args) -> dict:
    out = await tool(tool_name, **args)
    if not out.get("ok", True):
        raise RuntimeError(f"{tool_name} failed: {out.get('error')}")
    return out


async def on_com(fn):
    return await asyncio.wrap_future(server._worker.submit(fn))


async def batch(**args) -> dict:
    """sw_batch, waited for to its end (through get_job when it answered as a job)."""
    out = await tool("sw_batch", **args)
    while out.get("state") in ("queued", "running") and not out.get("dialog_blocking"):
        record = await tool("get_job", job_id=out["job_id"], wait_s=45)
        out = record.get("result") if record.get("state") in ("done", "failed") else record
        if out is None:
            out = {"ok": False, "error": record.get("error")}
    return out


def count_rebuilds() -> None:
    mod = server._session._mod
    for name in ("ForceRebuild3", "EditRebuild3"):
        original = getattr(mod.IModelDoc2, name)
        if getattr(original, "_counted", False):
            continue

        def counted(self, *args, _orig=original, **kwargs):
            COUNTS["rebuilds"] += 1
            return _orig(self, *args, **kwargs)

        counted._counted = True
        setattr(mod.IModelDoc2, name, counted)


async def current() -> dict:
    docs = (await must("list_documents"))["documents"]
    return next((d for d in docs if d.get("current")), {})


async def state() -> dict:
    """What "the same document" is compared by: features, mass properties, dimensions, equations."""
    feats = await must("list_features")
    mass = await tool("get_mass_properties")
    props = mass.get("mass_properties") or {}
    dims = await must("list_dimensions")
    eqs = await must("list_equations")
    return {"features": [(f["name"], f["type"], f["suppressed"]) for f in feats["features"]],
            "volume_mm3": round(props.get("volume_mm3", 0.0), 4),
            "area_mm2": round(props.get("surface_area_mm2", 0.0), 4),
            "com_mm": [round(c, 4) for c in props.get("center_of_mass_mm", [])],
            "dimensions": {d["name"]: round(d["value"], 6) for d in dims["dimensions"]},
            "equations": [e["equation"] for e in eqs["equations"]]}


async def ui() -> dict:
    """The current document's view and feature tree, asked of SolidWorks itself."""
    def read():
        s = server._session
        m = s._model
        view = binding.wrap(m.ActiveView, s._mod.IModelView)
        fm = binding.wrap(m.FeatureManager, s._mod.IFeatureManager)
        return {"graphics": bool(view.EnableGraphicsUpdate), "tree": bool(fm.EnableFeatureTree),
                "tree_window": bool(fm.EnableFeatureTreeWindow),
                "command_in_progress": bool(s._sw.CommandInProgress)}
    return await on_com(read)


def ui_on(flags: dict) -> bool:
    return flags["graphics"] and flags["tree"] and flags["tree_window"] and not flags["command_in_progress"]


async def base_part() -> dict:
    """A new part made by separate calls: a 60 x 40 x 10 block with a hole."""
    await must("new_part")
    MADE.append((await current())["title"])
    box = await must("add_box", width_mm=60, height_mm=40, depth_mm=10, name="Block")
    hole = await must("add_hole", diameter_mm=5, x_mm=10, y_mm=10, name="HoleA")
    return {"title": MADE[-1], "box": box, "hole": hole}


async def close_current() -> None:
    await tool("close_part", save=False)


async def close_all_made() -> None:
    def work():
        session = server._session
        root = os.path.normcase(ROOT)
        for doc in session._open_documents():
            path = doc.GetPathName() or ""
            if (not path and doc.GetTitle() in MADE) or (path and os.path.normcase(path).startswith(root)):
                session._sw.CloseDoc(doc.GetTitle())
        session._model = None
    await on_com(work)
    MADE.clear()


def failing_tail() -> list:
    """Steps 1-5 change the part in every way a plan can, step 6 fails, step 7 never runs."""
    return [
        {"id": "hole2", "tool": "add_hole", "args": {"diameter_mm": 4, "x_mm": 30, "y_mm": 20, "name": "HoleB"}},
        {"id": "pat", "tool": "add_linear_pattern",
         "args": {"count": 2, "spacing_mm": 12, "direction": "+x", "feature_name": "HoleB"}},
        {"id": "fil", "tool": "add_fillet", "args": {"radius_mm": 2, "edges": "z", "name": "FilletB"}},
        {"id": "dims", "tool": "set_dimensions", "args": {"values": {"__WIDTH__": 72}}},
        {"id": "glob", "tool": "set_global", "args": {"name": "RB_TEST", "value": 7}},
        {"id": "bad", "tool": "extrude_sketch", "args": {"sketch": "NoSuchSketch", "depth_mm": 5}},
        {"id": "mass", "tool": "get_mass_properties", "args": {}},
    ]


def with_width(steps: list, name: str) -> list:
    return json.loads(json.dumps(steps).replace("__WIDTH__", name))


# --- scenarios ------------------------------------------------------------------------------------


async def rollback_unsaved() -> dict:
    """Criterion (c): an error at step 6 with on_error='rollback' on a part that was never saved."""
    base = await base_part()
    before = await state()
    doc_before = await current()
    out = await batch(steps=with_width(failing_tail(), base["box"]["dimensions"]["width"]), on_error="rollback",
                      wait_s=50)
    after = await state()
    doc_after = await current()
    flags = await ui()
    entry = (out.get("rollback") or {}).get("documents", {}).get(base["title"], {})
    return {"ok": (out.get("ok") is False and "bad" in out.get("errors", {}) and after == before
                   and (out.get("rollback") or {}).get("verified") is True and ui_on(flags)
                   and doc_after.get("title") == doc_before.get("title") and not doc_after.get("path")),
            "identical": after == before, "verified": (out.get("rollback") or {}).get("verified"),
            "method": entry.get("method"), "undone": entry.get("undone"), "ui": flags,
            "statuses": out.get("result"), "errors": out.get("errors"),
            "differences": [k for k in before if before[k] != after[k]], "total_ms": out.get("total_ms")}


async def rollback_saved() -> dict:
    """The same on a saved, unchanged part: reloaded from its file - a deletion comes back too."""
    base = await base_part()
    path = os.path.join(ROOT, f"rb_saved_{RUN}.sldprt")
    await must("save_part", path=path)
    stamp = os.path.getmtime(path)
    before = await state()
    steps = [{"id": "del", "tool": "delete_feature", "args": {"name": "HoleA"}}] + \
        with_width(failing_tail(), base["box"]["dimensions"]["width"])[2:]
    out = await batch(steps=steps, on_error="rollback", wait_s=50)
    after = await state()
    doc = await current()
    flags = await ui()
    title = doc.get("title")
    entry = (out.get("rollback") or {}).get("documents", {}).get(title, {})
    return {"ok": (out.get("ok") is False and after == before and entry.get("method") == "file"
                   and (out.get("rollback") or {}).get("verified") is True and doc.get("modified") is False
                   and os.path.getmtime(path) == stamp and ui_on(flags)),
            "identical": after == before, "verified": (out.get("rollback") or {}).get("verified"),
            "method": entry.get("method"), "modified_after": doc.get("modified"),
            "file_untouched": os.path.getmtime(path) == stamp, "ui": flags, "statuses": out.get("result"),
            "differences": [k for k in before if before[k] != after[k]], "total_ms": out.get("total_ms")}


async def rollback_new_documents() -> dict:
    """A plan that created a document and failed: the document is closed, the one before is current."""
    base = await base_part()
    count_before = (await must("list_documents"))["count"]
    out = await batch(steps=[{"id": "p", "tool": "new_part"},
                             {"id": "b", "tool": "add_box", "args": {"width_mm": 20, "height_mm": 20, "depth_mm": 5}},
                             {"id": "bad", "tool": "extrude_sketch", "args": {"sketch": "NoSuchSketch", "depth_mm": 5}}],
                      on_error="rollback", wait_s=50)
    docs = await must("list_documents")
    doc = await current()
    closed = (out.get("rollback") or {}).get("closed_documents") or []
    return {"ok": (out.get("ok") is False and len(closed) == 1 and docs["count"] == count_before
                   and doc.get("title") == base["title"] and ui_on(await ui())),
            "closed": len(closed), "documents_before": count_before, "documents_after": docs["count"],
            "current_is_the_one_before": doc.get("title") == base["title"]}


async def rollback_unverifiable() -> dict:
    """A deletion in a never-saved part cannot be undone: the reply says so and names the copy."""
    base = await base_part()
    out = await batch(steps=[{"id": "del", "tool": "delete_feature", "args": {"name": "HoleA"}},
                             {"id": "bad", "tool": "extrude_sketch", "args": {"sketch": "NoSuchSketch", "depth_mm": 5}}],
                      on_error="rollback", wait_s=50)
    rollback = out.get("rollback") or {}
    entry = rollback.get("documents", {}).get(base["title"], {})
    copy = entry.get("copy")
    kept = bool(copy) and os.path.isfile(copy)
    result = {"ok": rollback.get("verified") is False and bool(entry.get("differences")) and kept,
              "verified": rollback.get("verified"), "differences": entry.get("differences"), "copy_kept": kept}
    if kept:
        os.remove(copy)
    return result


async def ui_after_every_outcome() -> dict:
    """Criterion (d): the view and the feature tree are on after success, stop, continue and rollback."""
    base = await base_part()
    width = base["box"]["dimensions"]["width"]
    ok_steps = [{"id": "h", "tool": "add_hole", "args": {"diameter_mm": 3, "x_mm": 40, "y_mm": 30}},
                {"id": "d", "tool": "set_dimensions", "args": {"values": {width: 61}}}]
    bad = {"id": "bad", "tool": "extrude_sketch", "args": {"sketch": "NoSuchSketch", "depth_mm": 5}}
    seen = {}
    for label, steps, mode, defer in (("success", ok_steps, "stop", True),
                                      ("success_no_defer", [ok_steps[1] | {"args": {"values": {width: 62}}}],
                                       "stop", False),
                                      ("stop", [bad, ok_steps[0] | {"id": "h2"}], "stop", True),
                                      ("continue", [bad, {"id": "m", "tool": "get_mass_properties"}],
                                       "continue", True),
                                      ("rollback", [ok_steps[0] | {"id": "h3"}, bad], "rollback", True)):
        out = await batch(steps=steps, on_error=mode, defer_rebuild=defer, wait_s=50)
        flags = await ui()
        seen[label] = {"ui_on": ui_on(flags), "reply_ui": out.get("ui"), "ok": out.get("ok")}
    return {"ok": all(v["ui_on"] and (v["reply_ui"] or {}).get("restored") is True for v in seen.values()),
            "outcomes": seen}


async def dry_run() -> dict:
    """dry_run finds what is missing and changes nothing."""
    base = await base_part()
    before = await state()
    count = (await must("list_documents"))["count"]
    bad = await tool("sw_batch", dry_run=True, steps=[
        {"id": "a", "tool": "set_dimension", "args": {"dimension_name": "D9@NoSuchSketch", "value_mm": 5}},
        {"id": "b", "tool": "delete_feature", "args": {"name": "NoSuchFeature"}},
        {"id": "c", "tool": "delete_feature", "args": {"name": "HoleA"}},
        {"id": "d", "tool": "add_hole", "args": {"diameter_mm": 3, "x_mm": 5, "y_mm": 5, "name": "New"}},
        {"id": "e", "tool": "delete_feature", "args": {"name": "New"}}])
    good = await tool("sw_batch", dry_run=True, steps=[
        {"id": "c", "tool": "delete_feature", "args": {"name": "HoleA"}},
        {"id": "w", "tool": "set_dimension",
         "args": {"dimension_name": base["box"]["dimensions"]["width"], "value_mm": 70}}])
    refs = await tool("sw_batch", dry_run=True, steps=[
        {"id": "a", "tool": "set_dimensions", "args": {"values": {"$later.dimensions.width": 5}}},
        {"id": "later", "tool": "add_box", "args": {"width_mm": 1, "height_mm": 1, "depth_mm": 1}}])
    after = await state()
    return {"ok": (bad.get("ok") is False and len(bad.get("problems", [])) == 2 and good.get("ok") is True
                   and refs.get("ok") is False and refs.get("started") is False and after == before
                   and (await must("list_documents"))["count"] == count),
            "problems": bad.get("problems"), "good": {k: good.get(k) for k in ("ok", "problems", "looked_up")},
            "reference_to_a_later_step": refs.get("problems"), "unchanged": after == before}


async def deferred_parameters() -> dict:
    """Parameter steps one by one against one plan: the rebuilds asked for, the time, the result."""
    base = await base_part()
    dims = base["box"]["dimensions"]
    names = [dims.get("width"), dims.get("height"), dims.get("depth")]
    if not all(names):
        return {"ok": False, "error": f"add_box names no width/height/depth: {dims}"}
    changes = [(names[0], 62), (names[1], 42), (names[2], 11), (names[0], 64), (names[1], 44), (names[2], 12),
               (names[0], 66), (names[1], 46)]
    count_rebuilds()
    COUNTS["rebuilds"] = 0
    t0 = time.perf_counter()
    for name, value in changes:
        await must("set_dimension", dimension_name=name, value_mm=value)
    single_s = time.perf_counter() - t0
    single_rebuilds = COUNTS["rebuilds"]
    single_state = await state()
    await must("set_dimensions", values={names[0]: 60, names[1]: 40, names[2]: 10})
    COUNTS["rebuilds"] = 0
    t0 = time.perf_counter()
    out = await batch(steps=[{"id": f"d{i}", "tool": "set_dimension", "args": {"dimension_name": n, "value_mm": v}}
                             for i, (n, v) in enumerate(changes)], wait_s=50)
    batch_s = time.perf_counter() - t0
    batch_rebuilds = COUNTS["rebuilds"]
    batch_state = await state()
    return {"ok": out.get("ok") is True and batch_state == single_state and batch_rebuilds < single_rebuilds,
            "steps": len(changes), "one_by_one_s": round(single_s, 3), "batch_s": round(batch_s, 3),
            "ratio": round(batch_s / single_s, 3), "rebuilds_one_by_one": single_rebuilds,
            "rebuilds_batch": batch_rebuilds, "same_part": batch_state == single_state,
            "deferred": out.get("deferred"), "volume_mm3": batch_state["volume_mm3"]}


async def context() -> dict:
    """sw_context against the single tools it stands for."""
    await base_part()
    await must("set_global", name="CTX_W", value=12)
    t0 = time.perf_counter()
    single = await state()
    bodies = await must("list_bodies")
    configs = await must("list_configurations")
    single_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    snap = await must("sw_context")
    snap_s = time.perf_counter() - t0
    cut = await must("sw_context", include=["features", "mass"], max_items=2)
    same = (
        [(f["name"], f["type"], f["suppressed"]) for f in snap["features"]["items"]] == single["features"]
        and {d["name"]: round(d["value"], 6) for d in snap["dimensions"]["items"]} == single["dimensions"]
        and [e["equation"] for e in snap["equations"]["items"]] == single["equations"]
        and round(snap["mass"]["volume_mm3"], 4) == single["volume_mm3"]
        and [b["name"] for b in snap["bodies"]["items"]] == [b["name"] for b in bodies["bodies"]]
        and snap["configurations"]["active"] == configs["active"]
        and snap["equations"]["globals"].get("CTX_W") == 12)
    return {"ok": (same and snap["document"]["type"] == "part" and set(cut) >= {"features", "mass"}
                   and "dimensions" not in cut and len(cut["features"]["items"]) == 2
                   and cut.get("truncated", {}).get("features") == len(single["features"])),
            "same_as_single_tools": same, "sections": [k for k in snap if isinstance(snap[k], dict)],
            "single_tools_s": round(single_s, 3), "sw_context_s": round(snap_s, 3),
            "reply_bytes": len(json.dumps(snap, ensure_ascii=False).encode("utf-8")),
            "material": snap["mass"].get("material"), "truncated_when_cut": cut.get("truncated")}


async def code_mode() -> dict:
    """tools.<name>(...) in a script: a loop over server tools, only `result` comes back."""
    await base_part()
    before = len((await must("list_features"))["features"])
    code = ("made = []\n"
            "for x in (20, 30, 40):\n"
            "    made.append(tools.add_hole(diameter_mm=3, x_mm=x, y_mm=30).get('ok'))\n"
            "volume = tools.get_mass_properties()['mass_properties']['volume_mm3']\n"
            "refused = tools.call('extrude_sketch', check=False, sketch='NoSuchSketch', depth_mm=1)\n"
            "result = {'made': made, 'volume': round(volume, 3), 'refused_ok': refused.get('ok'),\n"
            "          'tools': len(tools.help())}\n")
    out = await tool("run_script", code=code)
    after = len((await must("list_features"))["features"])
    result = out.get("result") or {}
    failing = await tool("run_script", code="tools.add_hole(diameter_mm=2, x_mm=50, y_mm=5)\n"
                                            "tools.extrude_sketch(sketch='NoSuchSketch', depth_mm=1)\n")
    rolled = len((await must("list_features"))["features"])
    return {"ok": (out.get("ok") is True and result.get("made") == [True, True, True] and after > before
                   and result.get("refused_ok") is False and failing.get("ok") is False and rolled == after
                   and ui_on(await ui())),
            "result": result, "features_before": before, "features_after": after,
            "error": out.get("error"), "a_failing_script_is_rolled_back": rolled == after,
            "failing_error": str(failing.get("error"))[:160]}


async def heavy_goes_to_a_job() -> dict:
    """A plan with an export step answers {job_id} at once; get_job returns the reply."""
    await base_part()
    path = os.path.join(ROOT, f"job_{RUN}.step")
    t0 = time.perf_counter()
    first = await tool("sw_batch", steps=[{"id": "m", "tool": "get_mass_properties"},
                                          {"id": "out", "tool": "export", "args": {"path": path}}],
                       **{"return": {"m": "mass_properties.volume_mm3", "out": "path"}})
    answered = time.perf_counter() - t0
    record = await tool("get_job", job_id=first.get("job_id", ""), wait_s=45)
    reply = record.get("result") or {}
    return {"ok": (first.get("state") in ("queued", "running") and "result" not in first
                   and record.get("state") == "done" and reply.get("ok") is True and os.path.isfile(path)
                   and isinstance(reply.get("result", {}).get("m"), float)),
            "first_reply": {k: first.get(k) for k in ("state", "heavy_steps", "steps")},
            "answered_in_s": round(answered, 3), "job_state": record.get("state"), "result": reply.get("result"),
            "file_written": os.path.isfile(path)}


async def dialog_cancelled() -> dict:
    """A message box in a step: answered by the plan, and the step fails with its text."""
    await base_part()
    out = await batch(steps=[
        {"id": "box", "tool": "run_script",
         "args": {"code": "result = sw.SendMsgToUser2('sw_batch live test: a message box (answered by itself)', 2, 2)"}},
        {"id": "m", "tool": "get_mass_properties"}], on_error="continue", wait_s=50)
    error = out.get("errors", {}).get("box", "")
    return {"ok": ("Unexpected dialog" in error and "sw_batch live test" in error
                   and out.get("result", {}).get("m") == "ok" and bool(out.get("dialogs")) and ui_on(await ui())),
            "error": error[:300], "dialogs": out.get("dialogs"), "statuses": out.get("result"),
            "timings_ms": out.get("timings_ms")}


async def dialog_question() -> dict:
    """A Yes/No box cannot be answered by the plan: DIALOG_BLOCKING, then dialog_respond, then the reply."""
    await base_part()
    first = await tool("sw_batch", steps=[
        {"id": "ask", "tool": "run_script",
         "args": {"code": "result = sw.SendMsgToUser2('sw_batch live test: a question (answered by dialog_respond)', 3, 5)"}}],
        wait_s=30, **{"return": {"ask": "result"}})
    if not first.get("dialog_blocking"):
        return {"ok": False, "first": {k: first.get(k) for k in ("ok", "state", "error", "result", "errors")}}
    pressed = await tool("dialog_respond", button="no")
    record = await tool("get_job", job_id=first["job_id"], wait_s=45)
    reply = record.get("result") or {}
    return {"ok": (pressed.get("ok", True) and record.get("state") == "done" and reply.get("result", {}).get("ask") == 3
                   and ui_on(await ui())),
            "blocking_reply": {k: first.get(k) for k in ("ok", "step", "job_id") if k != "job_id"},
            "text_in_reply": "sw_batch live test" in json.dumps(first, ensure_ascii=False),
            "pressed": pressed.get("pressed"), "job_state": record.get("state"), "script_result": reply.get("result")}


SCENARIOS = [rollback_unsaved, rollback_saved, rollback_new_documents, rollback_unverifiable,
             ui_after_every_outcome, dry_run, deferred_parameters, context, code_mode, heavy_goes_to_a_job,
             dialog_cancelled, dialog_question]


async def main() -> dict:
    report = {}
    status = await tool("get_status")
    if not status.get("ok", True):
        return {"solidworks": {"ok": False, "error": status.get("error")}}
    for scenario in SCENARIOS:
        name = scenario.__name__
        if ONLY and name not in ONLY:
            continue
        t0 = time.perf_counter()
        try:
            report[name] = await scenario()
        except Exception as exc:  # noqa: BLE001 - the report names it; the others still run
            report[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc(limit=4)}
        finally:
            await close_all_made()
        report[name]["scenario_s"] = round(time.perf_counter() - t0, 1)
        print(f"{'ok  ' if report[name].get('ok') else 'FAIL'} {name}", flush=True)
    return report


if __name__ == "__main__":
    final = asyncio.run(main())
    server._worker.shutdown()
    print(json.dumps(final, ensure_ascii=False, default=str))
    sys.exit(0 if final and all(v.get("ok") for v in final.values()) else 1)
