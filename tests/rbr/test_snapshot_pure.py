"""sw_context without SolidWorks: which sections a document gets, clipping, the size limit (pure),
and toolbox: the tools as functions of a script."""

import json

import pytest

from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.rbr import snapshot, toolbox


def test_every_section_a_part_has_by_default():
    sections, absent = snapshot.pick_sections(None, "part")
    assert sections == ["document", "configurations", "features", "dimensions", "equations", "bodies", "mass",
                        "external_refs"]
    assert absent == []


def test_an_assembly_gets_components_and_no_bodies():
    sections, _ = snapshot.pick_sections(None, "assembly")
    assert "components" in sections and "bodies" not in sections and "dimensions" not in sections


def test_include_selects_and_says_what_does_not_apply():
    assert snapshot.pick_sections(["Features", "mass", "features"], "part") == (["features", "mass"], [])
    assert snapshot.pick_sections("features, bodies", "assembly") == (["features"], ["bodies"])


def test_an_unknown_section_names_the_valid_ones():
    with pytest.raises(SolidWorksError, match="no section 'sketches'.*sections: document, configurations"):
        snapshot.pick_sections(["features", "sketches"], "part")


def test_clip():
    assert snapshot.clip([1, 2, 3], 5) == ([1, 2, 3], None)
    assert snapshot.clip(range(10), 3) == ([0, 1, 2], 10)


def test_shrink_halves_the_longest_list_until_the_reply_fits():
    reply = {"ok": True,
             "features": {"count": 3000, "items": [{"name": f"Feature{i}", "type": "Extrusion"} for i in range(3000)]},
             "dimensions": {"count": 2, "items": [{"name": "D1@S", "value": 1.0}, {"name": "D2@S", "value": 2.0}]}}
    out = snapshot.shrink(reply)
    assert len(json.dumps(out, ensure_ascii=False).encode("utf-8")) <= snapshot.REPLY_LIMIT
    assert out["truncated"] == {"features": 3000}
    assert 0 < len(out["features"]["items"]) < 3000 and len(out["dimensions"]["items"]) == 2


def test_a_small_reply_is_left_alone():
    reply = {"ok": True, "features": {"count": 1, "items": [{"name": "A"}]}}
    assert snapshot.shrink(dict(reply)) == reply


class Doc:
    def GetType(self):
        return 1

    def GetTitle(self):
        return "Part1"


class Session:
    _DOC_TYPES = {1: "part", 2: "assembly"}
    _reading = 0

    def __init__(self):
        self._model = Doc()
        self.reading_seen = []

    def _current_model(self):
        return self._model

    def _document_entry(self, model):
        return {"title": "Part1", "path": "", "type": "part", "modified": True, "visible": True}

    def list_features(self):
        self.reading_seen.append(self._reading)
        feats = [{"name": f"F{i}", "type": "Extrusion", "suppressed": False} for i in range(7)]
        feats[3]["error"] = {"code": 5, "warning": False}
        return {"ok": True, "features": feats, "under_defined_sketches": ["Sketch2"]}

    def list_dimensions(self):
        raise SolidWorksError("dimensions cannot be read now")


def test_sections_are_clipped_and_a_failing_one_does_not_cost_the_others():
    session = Session()
    out = snapshot.sw_context(session, include=["document", "features", "dimensions"], max_items=4)
    assert out["ok"] is True and out["document"]["title"] == "Part1"
    assert [f["name"] for f in out["features"]["items"]] == ["F0", "F1", "F2", "F3"]
    assert out["features"]["count"] == 7 and out["truncated"] == {"features": 7}
    assert out["features"]["errors"] == [{"name": "F3", "code": 5, "warning": False}]
    assert out["features"]["under_defined_sketches"] == ["Sketch2"]
    assert out["dimensions"] == {"error": "dimensions cannot be read now"}
    assert session.reading_seen == [1] and session._reading == 0   # read in place, not activated


def test_a_section_the_document_type_lacks_is_marked():
    out = snapshot.sw_context(Session(), include=["components", "document"])
    assert out["components"] == {"not_applicable": "a part has no components"}


# --- toolbox --------------------------------------------------------------------------------------

class Box:
    def __init__(self):
        self.calls = []

    def names(self):
        return ["add_hole", "run_script", "sw_batch", "get_mass_properties"]

    def spec(self, name):
        return toolbox.ToolSpec(name, ["diameter_mm"], [], {}, summary=f"{name} summary") \
            if name in self.names() else None

    def signature(self, name):
        return f"{name}(diameter_mm: float)"

    def call(self, name, args):
        self.calls.append((name, args))
        return {"ok": name != "add_hole" or args.get("diameter_mm", 1) > 0, "error": "too small", "name": "Hole1"}


def test_tools_are_functions_of_a_script():
    box = Box()
    tools = toolbox.ScriptTools(box)
    assert tools.add_hole(diameter_mm=5)["name"] == "Hole1"
    assert box.calls == [("add_hole", {"diameter_mm": 5})]
    assert tools.add_hole.__doc__ == "add_hole summary"


def test_a_failing_tool_raises_unless_asked_not_to():
    tools = toolbox.ScriptTools(Box())
    with pytest.raises(SolidWorksError, match="add_hole: too small"):
        tools.add_hole(diameter_mm=0)
    assert tools.call("add_hole", check=False, diameter_mm=0)["ok"] is False


def test_tools_a_script_may_not_call_and_help():
    tools = toolbox.ScriptTools(Box())
    with pytest.raises(SolidWorksError, match="not available inside a script"):
        tools.run_script(code="1")
    with pytest.raises(AttributeError, match="No tool 'frobnicate'"):
        tools.frobnicate
    assert tools.help() == ["add_hole", "get_mass_properties"]
    assert tools.help("add_hole") == {"signature": "add_hole(diameter_mm: float)", "summary": "add_hole summary"}
    with pytest.raises(AttributeError):
        tools.x = 1


def test_a_tool_spec_names_what_is_wrong_with_the_arguments():
    spec = toolbox.ToolSpec("add_hole", ["diameter_mm", "x_mm"], ["diameter_mm"], {"x_mm": 0})
    assert spec.problems({"diameter_mm": 5}) == []
    assert "unknown argument(s) nope" in spec.problems({"diameter_mm": 5, "nope": 1})[0]
    assert spec.problems({}) == ["missing argument(s) diameter_mm"]


def test_reentrant_submit_runs_at_once_on_the_worker_thread():
    import concurrent.futures
    import threading

    class Worker:
        def __init__(self):
            self._thread = None
            self.queued = []

        def submit(self, fn):
            self.queued.append(fn)
            return concurrent.futures.Future()

    worker = Worker()
    toolbox.make_reentrant(worker)
    worker.submit(lambda: 1)
    assert len(worker.queued) == 1              # another thread: queued as before
    worker._thread = threading.current_thread()
    assert worker.submit(lambda: 41 + 1).result(timeout=0) == 42 and len(worker.queued) == 1
    failed = worker.submit(lambda: 1 / 0)
    assert isinstance(failed.exception(timeout=0), ZeroDivisionError)
    toolbox.make_reentrant(worker)              # twice is once
    assert worker.submit(lambda: 7).result(timeout=0) == 7
