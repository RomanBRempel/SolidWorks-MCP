"""sw_batch without SolidWorks: the plan's checks, references, the reply and its limit,
the dialog answer, the state comparison of a rollback, and a whole run on fake tools (pure)."""

import json

import pytest

from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.rbr import plan, toolbox

SPECS = {
    "add_box": toolbox.ToolSpec("add_box", ["width_mm", "height_mm", "depth_mm", "name"],
                                ["width_mm", "height_mm", "depth_mm"], {"name": "Box"}),
    "add_hole": toolbox.ToolSpec("add_hole", ["diameter_mm", "x_mm", "y_mm", "name"], ["diameter_mm", "x_mm", "y_mm"],
                                 {"name": "Hole"}),
    "set_dimensions": toolbox.ToolSpec("set_dimensions", ["values"], ["values"], {}),
    "set_dimension": toolbox.ToolSpec("set_dimension", ["dimension_name", "value"], ["dimension_name", "value"], {}),
    "get_mass_properties": toolbox.ToolSpec("get_mass_properties", [], [], {}),
    "list_features": toolbox.ToolSpec("list_features", [], [], {}),
    "delete_feature": toolbox.ToolSpec("delete_feature", ["name"], ["name"], {}),
    "extrude_sketch": toolbox.ToolSpec("extrude_sketch", ["sketch", "depth_mm", "name"], ["sketch", "depth_mm"],
                                       {"name": "Boss"}),
    "sketch_rect": toolbox.ToolSpec("sketch_rect", ["on", "width_mm", "height_mm", "name"],
                                    ["on", "width_mm", "height_mm"], {"name": None}),
    "new_part": toolbox.ToolSpec("new_part", [], [], {}),
    "open_part": toolbox.ToolSpec("open_part", ["path"], ["path"], {}),
    "save_part": toolbox.ToolSpec("save_part", ["path"], ["path"], {}),
    "export": toolbox.ToolSpec("export", ["path"], ["path"], {}),
    "rebuild": toolbox.ToolSpec("rebuild", [], [], {}),
}


def compiled(steps, **spec):
    return plan.compile_plan({"steps": steps, **spec}, SPECS.get, toolbox.BLOCKED)


def problems(steps, **spec):
    with pytest.raises(plan.PlanError) as caught:
        compiled(steps, **spec)
    return caught.value.problems


BOX = {"id": "box", "tool": "add_box", "args": {"width_mm": 60, "height_mm": 40, "depth_mm": 10}}


# --- checks before anything runs ------------------------------------------------------------------

def test_a_plan_compiles_with_defaults():
    made = compiled([BOX, {"tool": "get_mass_properties"}])
    assert [s.id for s in made.steps] == ["box", "s2"]
    assert made.on_error == "stop" and made.defer is True and made.returns == {} and made.heavy == []


def test_a_reference_to_a_later_step_is_refused_before_the_start():
    found = problems([{"id": "a", "tool": "set_dimensions", "args": {"values": {"$box.dimensions.width": 70}}}, BOX])
    assert any("'box', which is not an earlier step" in p for p in found)


def test_a_reference_to_an_unknown_step_in_when_and_return():
    found = problems([BOX, {"id": "m", "tool": "get_mass_properties", "when": "nope.ok"}],
                     **{"return": {"zz": "x", "m": "$ghost.x"}})
    assert any("when: nope.ok refers to 'nope'" in p for p in found)
    assert any("'zz' is not a step id" in p for p in found)
    assert any("$ghost is not a step id" in p for p in found)


def test_arguments_are_checked_against_the_tool():
    found = problems([{"id": "h", "tool": "add_hole", "args": {"diameter_mm": 5, "bogus": 1}}])
    assert any("unknown argument(s) bogus" in p for p in found)
    found = problems([{"id": "h", "tool": "add_hole", "args": {"diameter_mm": 5}}])
    assert any("missing argument(s) x_mm, y_mm" in p for p in found)


def test_unknown_blocked_and_duplicate_steps():
    found = problems([{"id": "a", "tool": "frobnicate"}, {"id": "a", "tool": "sw_batch"},
                      {"id": "b c", "tool": "rebuild"}, "not a step"])
    assert any("no tool 'frobnicate'" in p for p in found)
    assert any("a plan inside a plan" in p for p in found)
    assert any("used twice" in p for p in found)
    assert any("must be a name" in p for p in found)
    assert any("must be an object" in p for p in found)


def test_limits():
    assert problems([]) == ["steps must be a list of {id, tool, args}, at least one"]
    assert "at most 100" in problems([{"tool": "rebuild"}] * 101)[0]
    assert len(compiled([{"tool": "rebuild"}] * 100).steps) == 100
    assert any("on_error must be one of" in p for p in problems([BOX], on_error="undo"))


def test_rollback_refuses_a_save_in_the_middle():
    save = {"id": "save", "tool": "save_part", "args": {"path": "C:/x.sldprt"}}
    assert any("saves a file and is not the last step" in p for p in problems([BOX, save, BOX | {"id": "b2"}],
                                                                             on_error="rollback"))
    assert compiled([BOX, save], on_error="rollback").on_error == "rollback"   # as the last step it may
    assert compiled([BOX, save, BOX | {"id": "b2"}], on_error="stop")


def test_heavy_steps_are_named():
    made = compiled([BOX, {"id": "out", "tool": "export", "args": {"path": "C:/x.step"}}])
    assert made.heavy == ["out:export"]


def test_a_literal_dollar_and_a_bad_reference():
    assert compiled([BOX, {"id": "p", "tool": "save_part", "args": {"path": "$$HOME/x.sldprt"}}])
    assert any("does not parse" in p for p in problems([BOX, {"id": "p", "tool": "save_part",
                                                              "args": {"path": "$box..x"}}]))


# --- references -----------------------------------------------------------------------------------

RESULTS = {"box": {"ok": True, "dimensions": {"width": "D1@Sketch1"}, "volume": 24000.0, "names": ["a", "b"]}}
STATUS = {"box": "ok", "bad": "error", "skip": "skipped"}


def test_a_whole_string_reference_keeps_its_type():
    assert plan.resolve("$box.volume", RESULTS, STATUS) == 24000.0
    assert plan.resolve("$box.names", RESULTS, STATUS) == ["a", "b"]
    assert plan.resolve({"values": {"$box.dimensions.width": 70}}, RESULTS, STATUS) == \
        {"values": {"D1@Sketch1": 70}}


def test_a_reference_inside_text_is_put_in_as_text():
    assert plan.resolve("C:/out/${box.names[0]}_${box.volume}.step", RESULTS, STATUS) == "C:/out/a_24000.0.step"
    assert plan.resolve("cost: $$5 and ${ $box.names[1] }", RESULTS, STATUS) == "cost: $5 and b"
    assert plan.resolve("$$box.volume", RESULTS, STATUS) == "$box.volume"
    assert plan.resolve([1, None, True, "plain"], RESULTS, STATUS) == [1, None, True, "plain"]


@pytest.mark.parametrize("ref, why", [("$bad.x", "failed"), ("$skip.x", "was skipped"), ("$later.x", "did not run")])
def test_a_reference_to_a_step_without_a_result_fails_the_step(ref, why):
    with pytest.raises(plan.StepError, match=why):
        plan.resolve({"a": ref}, RESULTS, STATUS)


def test_a_reference_that_reads_nothing_names_what_there_is():
    with pytest.raises(plan.StepError, match="its result has: ok, dimensions, volume, names"):
        plan.resolve("$box.dimension.width", RESULTS, STATUS)


# --- what a dry run looks up ----------------------------------------------------------------------

def test_names_created_by_the_plan_are_not_looked_up():
    made = compiled([
        {"id": "sk", "tool": "sketch_rect", "args": {"on": "front", "width_mm": 6, "height_mm": 4, "name": "SK"}},
        {"id": "boss", "tool": "extrude_sketch", "args": {"sketch": "SK", "depth_mm": 10}},
        {"id": "old", "tool": "extrude_sketch", "args": {"sketch": "Sketch7", "depth_mm": 5, "name": "Up"}},
        {"id": "d1", "tool": "set_dimension", "args": {"dimension_name": "D1@Boss", "value": 12}},
        {"id": "d2", "tool": "set_dimensions", "args": {"values": {"D1@Sketch7": 3, "$sk.dimensions.width": 9}}},
        {"id": "del", "tool": "delete_feature", "args": {"name": "Fillet9"}},
    ])
    wanted = plan.names_to_check(made, SPECS.get)
    assert wanted["features"] == [("old", "Sketch7"), ("del", "Fillet9")]
    assert wanted["dimensions"] == [("d2", "D1@Sketch7")]   # D1@Boss: 'Boss' is extrude_sketch's default name
    assert wanted["unchecked_from"] is None


def test_after_a_document_switch_nothing_is_looked_up():
    made = compiled([
        {"id": "del", "tool": "delete_feature", "args": {"name": "Old"}},
        {"id": "open", "tool": "open_part", "args": {"path": "C:/other.sldprt"}},
        {"id": "del2", "tool": "delete_feature", "args": {"name": "Unknown"}},
    ])
    wanted = plan.names_to_check(made, SPECS.get)
    assert wanted["features"] == [("del", "Old")]
    assert wanted["files"] == [("open", "C:/other.sldprt")]
    assert wanted["unchecked_from"] == "open"


# --- dialogs --------------------------------------------------------------------------------------

def btn(text, ident, enabled=True):
    return {"text": text, "id": ident, "enabled": enabled}


def test_a_dialog_is_cancelled_when_it_can_be():
    assert plan.safe_button([btn("Yes", 6), btn("No", 7), btn("Cancel", 2)])["id"] == 2
    assert plan.safe_button([btn("OK", 1), btn("Cancel", 2)])["id"] == 2
    assert plan.safe_button([btn("Rebuild", 1001), btn("Close", 8)])["id"] == 8


def test_a_message_with_one_button_is_acknowledged():
    assert plan.safe_button([btn("OK", 1)])["id"] == 1
    assert plan.safe_button([btn("OK", 1), btn("Help", 9, enabled=False)])["id"] == 1


def test_a_real_question_is_left_to_the_user():
    assert plan.safe_button([btn("Yes", 6), btn("No", 7)]) is None
    assert plan.safe_button([btn("Cancel", 2, enabled=False), btn("Yes", 6), btn("No", 7)]) is None
    assert plan.safe_button([]) is None


def test_the_step_error_carries_the_dialog_text():
    text = plan.dialog_error({"title": "SOLIDWORKS", "text": "The sketch is open.", "buttons": ["OK"],
                              "pressed": "OK"}, "add_hole")
    assert "Unexpected dialog during 'add_hole'" in text and "The sketch is open." in text and "'OK'" in text


def watch_on(monkeypatch, buttons, closed=True):
    """A dialog watch that sees one box with these buttons while step 'cut' runs."""
    pressed = []
    monkeypatch.setattr(plan.dialogs, "respond",
                        lambda button, **kw: pressed.append(button) or {"closed": closed})
    monkeypatch.setattr(plan.journal, "record", lambda *a, **kw: None)
    st = plan.State()
    st.current = "cut"
    watch = plan.DialogWatch(st, lambda: [1], 0.1)
    watch.handle([{"hwnd": 77, "title": "SOLIDWORKS", "text": "Continue?", "buttons": buttons}])
    return st, pressed


def test_a_dialog_the_plan_dismissed_fails_its_step(monkeypatch):
    st, pressed = watch_on(monkeypatch, [btn("OK", 1), btn("Cancel", 2)])
    assert pressed == [2] and st.blocked is None
    assert st.take_dialog("cut")["pressed"] == "Cancel"
    assert st.dialogs[0]["step"] == "cut"


def test_a_question_left_to_the_user_does_not_fail_its_step(monkeypatch):
    st, pressed = watch_on(monkeypatch, [btn("Yes", 6), btn("No", 7)])
    assert pressed == [] and st.blocked is not None     # the call answers DIALOG_BLOCKING and waits
    assert st.take_dialog("cut") is None                 # the step ends with what its tool says
    assert st.dialogs[0]["pressed"] is None              # ... and the reply still lists the box


# --- the comparison a rollback is verified by ----------------------------------------------------

def state(features, equations=(), volume=1000.0, area=600.0, com=(1.0, 2.0, 3.0)):
    return {"type": 1, "features": [list(f) for f in features], "equations": list(equations),
            "mass": None if volume is None else {"volume_mm3": volume, "surface_area_mm2": area,
                                                 "center_of_mass_mm": list(com)}}


BASE = [(10, "Sketch1", "ProfileFeature", False), (11, "Boss", "Extrusion", False)]


def test_the_same_state_has_no_differences():
    assert plan.differences(state(BASE), state(BASE)) == []
    assert plan.differences(state(BASE, volume=1000.0), state(BASE, volume=1000.0 + 1e-8)) == []
    assert plan.differences(state([], volume=None), state([], volume=None)) == []


def test_differences_are_named():
    after = state(BASE + [(12, "Hole", "ICE", False)], volume=900.0)
    found = plan.differences(state(BASE), after)
    assert "features added: Hole" in found and any(p.startswith("volume_mm3: 1000.0 -> 900.0") for p in found)
    assert plan.differences(state(BASE), state(BASE[:1])) == ["features missing: Boss"]
    renamed = [BASE[0], (11, "Base", "Extrusion", True)]
    assert plan.differences(state(BASE), state(renamed)) == ["feature 'Boss' is now 'Base'",
                                                            "feature 'Boss' is now suppressed"]
    assert plan.differences(state(BASE), state(BASE[::-1])) == ["the feature order changed"]
    assert plan.differences(state(BASE), state(BASE, equations=['"a" = 1'])) == ["the equations differ"]
    assert plan.differences(state(BASE), state(BASE, com=(1.0, 2.0, 3.5)))[0].startswith("centre of mass")
    assert plan.differences(state(BASE), state(BASE, volume=None)) == ["mass properties: gone"]


# --- which tools change a document ----------------------------------------------------------------

@pytest.mark.parametrize("tool, changes", [("add_hole", True), ("set_dimensions", True), ("delete_feature", True),
                                           ("save_part", True), ("new_part", True), ("some_new_tool", True),
                                           ("get_mass_properties", False), ("list_features", False),
                                           ("find_faces", False), ("export", False), ("sw_context", False),
                                           ("measure_distance", False), ("screenshot", False)])
def test_modifies(tool, changes):
    assert plan.modifies(tool) is changes


# --- the reply ------------------------------------------------------------------------------------

def run_state(made, results, status, errors=None, timings=None):
    st = plan.State()
    st.results, st.status, st.errors = dict(results), dict(status), dict(errors or {})
    st.timings = dict(timings or {k: 5 for k in results})
    st.total_ms = 12
    return plan.shape_reply(made, st)


def test_without_return_only_the_status_of_each_step_comes_back():
    made = compiled([BOX, {"id": "m", "tool": "get_mass_properties"}, {"id": "f", "tool": "list_features"}])
    reply = run_state(made, {"box": {"ok": True, "big": "x" * 5000}, "m": {"ok": False, "error": "no"}},
                      {"box": "ok", "m": "error"}, {"m": "no"})
    assert reply["result"] == {"box": "ok", "m": "error", "f": "not_run"}
    assert reply["ok"] is False and reply["errors"] == {"m": "no"} and reply["truncated"] is False
    assert set(reply) >= {"ok", "result", "errors", "timings_ms", "rebuild_errors", "truncated"}
    assert len(json.dumps(reply)) < 400


def test_return_projects_each_named_step():
    made = compiled([BOX, {"id": "m", "tool": "get_mass_properties"}],
                    **{"return": {"m": "mass_properties.volume_mm3", "box": "{w: dimensions.width, v: $m.ok}"}})
    reply = run_state(made, {"box": {"ok": True, "dimensions": {"width": "D1@S"}},
                             "m": {"ok": True, "mass_properties": {"volume_mm3": 24000.0}}},
                      {"box": "ok", "m": "ok"})
    assert reply["result"] == {"m": 24000.0, "box": {"w": "D1@S", "v": True}}
    assert "not_ok" not in reply


def test_return_of_a_whole_result_and_of_a_step_that_did_not_run():
    made = compiled([BOX, {"id": "m", "tool": "get_mass_properties"}], **{"return": {"box": "@", "m": "ok"}})
    reply = run_state(made, {"box": {"ok": True, "n": 1}}, {"box": "ok"})
    assert reply["result"] == {"box": {"ok": True, "n": 1}, "m": None}
    assert reply["not_ok"] == {"m": "not_run"}


def test_a_reply_over_the_limit_is_cut_and_says_so():
    made = compiled([BOX, {"id": "f", "tool": "list_features"}], **{"return": {"f": "@", "box": "ok"}})
    huge = {"ok": True, "features": [{"name": f"Feature{i}", "type": "Extrusion" * 5} for i in range(2000)]}
    reply = run_state(made, {"box": {"ok": True}, "f": huge}, {"box": "ok", "f": "ok"})
    assert reply["truncated"] is True
    assert reply["result"]["box"] is True                     # the small projection stands
    assert reply["result"]["f"]["truncated"] is True and reply["result"]["f"]["bytes"] > 30_000
    assert len(json.dumps(reply, ensure_ascii=False).encode("utf-8")) <= plan.REPLY_LIMIT


def test_fit_shortens_long_errors_too():
    reply = plan.fit({"ok": False, "result": {}, "errors": {f"s{i}": "é" * 1400 for i in range(40)},
                      "timings_ms": {}, "rebuild_errors": [], "truncated": False})
    assert reply["truncated"] is True
    assert len(json.dumps(reply, ensure_ascii=False).encode("utf-8")) <= plan.REPLY_LIMIT


# --- a whole run on fake tools --------------------------------------------------------------------

class FakeModel:
    def GetTitle(self):
        return "Part1"


class FakeSession:
    """Enough of a session for execute(): no typelib module (nothing to defer), no documents."""

    def __init__(self):
        self._model = FakeModel()
        self._mod = None
        self.woken = 0

    def _wake_all(self):
        self.woken += 1

    def _failing_features(self):
        return [{"name": "Fillet1", "type": "Fillet", "error": "it fails"}]


class FakeBox:
    def __init__(self):
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args))
        if name == "add_box":
            return {"ok": True, "dimensions": {"width": "D1@Sketch1"}, "volume_mm3": 24000.0}
        if name == "add_hole":
            if args["diameter_mm"] > 50:
                return {"ok": False, "error": "The hole is wider than the part."}
            return {"ok": True, "name": args.get("name", "Hole")}
        if name == "delete_feature":
            raise SolidWorksError(f"No feature '{args['name']}'.")
        if name == "get_mass_properties":
            return {"ok": True, "mass_properties": {"volume_mm3": 23000.0}}
        return {"ok": True}


def run(steps, **spec):
    made = compiled(steps, **spec)
    box, session, st = FakeBox(), FakeSession(), plan.State()
    reply = plan.execute(session, box, made, st, pids=None, watch_s=0)
    return reply, box, session


HOLE = {"id": "hole", "tool": "add_hole", "args": {"diameter_mm": 5, "x_mm": 10, "y_mm": 10}}
MASS = {"id": "m", "tool": "get_mass_properties"}


def test_steps_run_in_order_with_references_resolved():
    reply, box, _ = run([BOX, HOLE, {"id": "dims", "tool": "set_dimensions",
                                     "args": {"values": {"$box.dimensions.width": 70}}}, MASS],
                        **{"return": {"m": "mass_properties.volume_mm3"}})
    assert [name for name, _ in box.calls] == ["add_box", "add_hole", "set_dimensions", "get_mass_properties"]
    assert box.calls[2][1] == {"values": {"D1@Sketch1": 70}}
    assert reply["ok"] is True and reply["result"] == {"m": 23000.0} and reply["errors"] == {}
    assert set(reply["timings_ms"]) == {"box", "hole", "dims", "m"}
    assert reply["rebuild_errors"] == [{"name": "Fillet1", "type": "Fillet", "error": "it fails"}]


def test_stop_ends_the_plan_at_the_first_error():
    wide = HOLE | {"args": {"diameter_mm": 99, "x_mm": 1, "y_mm": 1}}
    reply, box, _ = run([BOX, wide, MASS])
    assert [name for name, _ in box.calls] == ["add_box", "add_hole"]
    assert reply["ok"] is False and reply["errors"] == {"hole": "The hole is wider than the part."}
    assert reply["result"] == {"box": "ok", "hole": "error", "m": "not_run"}


def test_continue_runs_on_and_a_dependent_step_fails_by_itself():
    wide = HOLE | {"args": {"diameter_mm": 99, "x_mm": 1, "y_mm": 1}}
    after = {"id": "del", "tool": "delete_feature", "args": {"name": "$hole.name"}}
    reply, box, _ = run([BOX, wide, after, MASS], on_error="continue")
    assert [name for name, _ in box.calls] == ["add_box", "add_hole", "get_mass_properties"]
    assert "needs step 'hole', which failed" in reply["errors"]["del"]
    assert reply["result"] == {"box": "ok", "hole": "error", "del": "error", "m": "ok"}


def test_a_tool_that_raises_is_a_failed_step():
    reply, _, _ = run([BOX, {"id": "del", "tool": "delete_feature", "args": {"name": "Ghost"}}])
    assert reply["errors"] == {"del": "No feature 'Ghost'."}


def test_when_skips_a_step():
    reply, box, _ = run([BOX, HOLE | {"when": "box.volume_mm3 > `99999`"}, MASS | {"when": "box.ok"}])
    assert [name for name, _ in box.calls] == ["add_box", "get_mass_properties"]
    assert reply["result"] == {"box": "ok", "hole": "skipped", "m": "ok"} and reply["ok"] is True


def test_without_deferral_the_ui_is_woken_after_every_step():
    _, _, session = run([BOX, HOLE, MASS], defer_rebuild=False)
    assert session.woken == 3
    _, _, session = run([BOX, HOLE, MASS])
    assert session.woken == 0


# --- parameter steps done together ----------------------------------------------------------------

def dim(ident, name, value, **extra):
    return {"id": ident, "tool": "set_dimension", "args": {"dimension_name": name, "value": value}, **extra}


def test_consecutive_parameter_steps_of_one_family_form_a_run():
    made = compiled([BOX, dim("d1", "D1@S", 1), dim("d2", "D2@S", 2),
                     {"id": "d3", "tool": "set_dimensions", "args": {"values": {"D3@S": 3}}},
                     MASS, dim("d4", "D4@S", 4)])
    assert [[s.id for s in unit] for unit in plan.units(made.steps)] == [["box"], ["d1", "d2", "d3"], ["m"], ["d4"]]
    assert all(len(unit) == 1 for unit in plan.units(made.steps, merge=False))


def test_a_condition_or_a_reference_into_the_run_keeps_a_step_apart():
    made = compiled([BOX, dim("d1", "D1@S", 1), dim("d2", "D2@S", 2, when="box.ok"), dim("d3", "D3@S", 3),
                     dim("d4", "$d3.name", 4), dim("d5", "D5@S", 5)])
    assert [[s.id for s in unit] for unit in plan.units(made.steps)] == \
        [["box"], ["d1"], ["d2"], ["d3"], ["d4", "d5"]]


def test_the_one_call_of_a_run_takes_the_last_value_of_a_name():
    made = compiled([dim("d1", "D1@S", 1), {"id": "d2", "tool": "set_dimensions",
                                             "args": {"values": {"D2@S": 2, "D1@S": 9}}}])
    assert plan.merged_call(made.steps, [s.args for s in made.steps]) is None   # 'value' is not set_dimension's
    real = [{"dimension_name": "D1@S", "value_mm": 1}, {"values": {"D2@S": 2, "D1@S": 9}}]
    assert plan.merged_call(made.steps, real) == ("set_dimensions", {"values": {"D2@S": 2, "D1@S": 9}})


@pytest.mark.parametrize("tool, args, pairs", [
    ("set_dimension", {"dimension_name": "D1@S", "value_mm": 5}, {"D1@S": 5}),
    ("set_global", {"name": "W", "value": "H * 2"}, {"W": "H * 2"}),
    ("link_dimension", {"dimension": "D1@S", "expression": "W"}, {"D1@S": "W"}),
    ("set_globals", {"values": {"A": 1, "B": 2}}, {"A": 1, "B": 2}),
    ("link_dimensions", {"links": {"D1@S": "A"}}, {"D1@S": "A"}),
    ("set_globals", {"values": [["A", 1]]}, None),          # the list form runs by itself
    ("set_dimension", {"dimension_name": "D1@S"}, None),
    ("set_dimension", {"dimension_name": "D1@S", "value_mm": 5, "extra": 1}, None),
    ("add_hole", {"diameter_mm": 5}, None),
])
def test_pairs_of_a_parameter_step(tool, args, pairs):
    assert plan.pairs_of_step(tool, args) == pairs


class ParamBox(FakeBox):
    """set_dimension / set_dimensions with the real argument names; refuses a value of 0."""

    def call(self, name, args):
        if name == "set_dimensions":
            self.calls.append((name, args))
            if any(v == 0 for v in args["values"].values()):
                return {"ok": False, "error": "SolidWorks did not take 1 value(s). All dimensions are back."}
            return {"ok": True, "count": len(args["values"]), "rebuilds": 1}
        if name == "set_dimension":
            self.calls.append((name, args))
            if args["value_mm"] == 0:
                return {"ok": False, "error": f"'{args['dimension_name']}' takes no size of 0."}
            return {"ok": True, "rebuilds": 1}
        return super().call(name, args)


def real_dim(ident, name, value):
    return {"id": ident, "tool": "set_dimension", "args": {"dimension_name": name, "value_mm": value}}


def run_params(steps, **spec):
    specs = dict(SPECS, set_dimension=toolbox.ToolSpec("set_dimension", ["dimension_name", "value_mm"],
                                                       ["dimension_name", "value_mm"], {}))
    made = plan.compile_plan({"steps": steps, **spec}, specs.get, toolbox.BLOCKED)
    box, st = ParamBox(), plan.State()
    return plan.execute(FakeSession(), box, made, st, pids=None, watch_s=0), box


def test_a_run_of_parameter_steps_is_one_call_with_one_rebuild():
    reply, box = run_params([BOX, real_dim("d1", "D1@S", 61), real_dim("d2", "D2@S", 41), real_dim("d3", "D1@S", 62),
                             MASS], **{"return": {"d2": "@"}})
    assert [name for name, _ in box.calls] == ["add_box", "set_dimensions", "get_mass_properties"]
    assert box.calls[1][1] == {"values": {"D2@S": 41, "D1@S": 62}}
    assert reply["ok"] is True and reply["deferred"] == {"merged_steps": [["d1", "d2", "d3"]], "rebuilds_saved": 2}
    assert reply["result"]["d2"] == {"ok": True, "count": 2, "rebuilds": 1, "merged_steps": ["d1", "d2", "d3"],
                                     "ran_as": "set_dimensions"}
    assert set(reply["timings_ms"]) == {"box", "d1", "d2", "d3", "m"}


def test_a_refused_run_is_done_step_by_step_so_the_error_lands_on_its_step():
    reply, box = run_params([real_dim("d1", "D1@S", 61), real_dim("d2", "D2@S", 0), real_dim("d3", "D3@S", 5)])
    assert [name for name, _ in box.calls] == ["set_dimensions", "set_dimension", "set_dimension"]
    assert reply["result"] == {"d1": "ok", "d2": "error", "d3": "not_run"}
    assert reply["errors"] == {"d2": "'D2@S' takes no size of 0."} and "deferred" not in reply


def test_without_deferral_every_parameter_step_is_its_own_call():
    reply, box = run_params([real_dim("d1", "D1@S", 61), real_dim("d2", "D2@S", 41)], defer_rebuild=False)
    assert [name for name, _ in box.calls] == ["set_dimension", "set_dimension"] and "deferred" not in reply
