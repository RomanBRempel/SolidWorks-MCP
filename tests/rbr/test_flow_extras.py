"""Pure tests of the local mesh box and the domain's face conditions (symmetry): what the
tools accept, and how both enter a case and the fingerprints."""

import pytest

from solidworks_mcp.errors import SolidWorksError
from solidworks_mcp.rbr import flow, flow_case as fc

from test_flow_case import config


def flat_of(text):
    return fc.parse_config(text)


# --- local mesh: the box and the levels ---------------------------------------------------------------


def test_a_box_takes_the_shapes_of_a_domain():
    want = {"xmin": -0.1, "xmax": 0.2, "ymin": -0.05, "ymax": 0.05, "zmin": -0.3, "zmax": 0.1}
    assert flow.local_box({"x": [-0.1, 0.2], "y": [-0.05, 0.05], "z": [-0.3, 0.1]}) == want
    assert flow.local_box([-0.1, 0.2, -0.05, 0.05, -0.3, 0.1]) == want


def test_a_box_needs_all_six_sides_in_order():
    with pytest.raises(SolidWorksError, match="all six sides"):
        flow.local_box({"x": [0, 1], "y": [0, 1]})
    with pytest.raises(SolidWorksError, match="must be below"):
        flow.local_box({"x": [1, 0], "y": [0, 1], "z": [0, 1]})
    with pytest.raises(SolidWorksError, match="all six sides"):
        flow.local_box(None)


def test_one_level_sets_fluid_and_partial_and_a_named_one_overrides():
    assert flow.local_levels(3) == {"fluid": 3, "partial": 3}
    assert flow.local_levels(3, partial=5, solid=1) == {"fluid": 3, "solid": 1, "partial": 5}
    assert flow.local_levels(fluid=2) == {"fluid": 2}


@pytest.mark.parametrize("bad", [-1, 10, 2.5, True, "3"])
def test_levels_are_whole_numbers_0_to_9(bad):
    with pytest.raises(SolidWorksError, match="0..9"):
        flow.local_levels(bad)


def test_no_level_is_refused():
    with pytest.raises(SolidWorksError, match="Give level"):
        flow.local_levels()


# --- symmetry and local meshes in the settings file ---------------------------------------------------


SIDES_DEFAULT = '<ComputationalDomainSidesBCTypes size="6"> 0 0 0 0 0 0 </ComputationalDomainSidesBCTypes>'
EMPTY_LISTS = ('<LocalSAR_LocalMeshSettLevels size="0"> </LocalSAR_LocalMeshSettLevels>\n'
               '<LocalSAR_LocalMeshSettUuids size="0"> </LocalSAR_LocalMeshSettUuids>')


def test_a_plain_project_has_no_extras_and_keeps_its_mesh_fingerprint():
    plain = flat_of(config())
    with_lists = flat_of(config(extra=SIDES_DEFAULT + "\n" + EMPTY_LISTS))
    assert fc.extras_of(with_lists) == {}
    # the default face conditions and the empty local-mesh lists every file has do not move
    # the mesh fingerprint: runs made before these tools keep theirs
    assert fc.fingerprint(with_lists, "mesh") == fc.fingerprint(plain, "mesh")


def test_a_symmetry_face_enters_the_mesh_fingerprint_and_the_case():
    plain = flat_of(config(extra=SIDES_DEFAULT))
    sym = flat_of(config(extra=SIDES_DEFAULT.replace("> 0 0", "> 2 0")))
    assert fc.has_domain_bc(sym) and not fc.has_domain_bc(plain)
    assert fc.domain_bc_of(sym)["xmin"] != "default"
    assert fc.fingerprint(sym, "mesh") != fc.fingerprint(plain, "mesh")
    case = fc.make_case(sym, "C")
    assert case["domain_bc"]["xmin"] != "default"
    assert fc.check_case(plain, case, "mesh")


def test_the_face_conditions_go_in_pairs_per_axis_and_2_is_symmetry():
    # symmetry set in the GUI on X min and X max only
    both_x = flat_of(config(extra=SIDES_DEFAULT.replace("> 0 0 0 0 0 0", "> 2 2 0 0 0 0")))
    assert fc.domain_bc_of(both_x) == {"xmin": "symmetry", "xmax": "symmetry", "ymin": "default",
                                       "ymax": "default", "zmin": "default", "zmax": "default"}


def test_local_mesh_entries_enter_the_mesh_fingerprint():
    plain = flat_of(config(extra=EMPTY_LISTS))
    local = flat_of(config(extra='<LocalSAR_LocalMeshSettLevels size="1"> 3 </LocalSAR_LocalMeshSettLevels>'))
    assert fc.local_mesh_entries(plain) == {}
    assert fc.fingerprint(local, "mesh") != fc.fingerprint(plain, "mesh")


# --- a local mesh as the solver has it (shaped like Flow 2025's settings file) -----------------------

LOCAL_MESH = """<Features_Local_Mesh index="0">
<Local_Mesh index="0">
<Name value="LM_box"/>
<FluidCellsRefinementLevel value="3"/>
<PartialCellsRefinementLevel value="4"/>
<SolidCellsRefinementLevel value="0"/>
<RefineAllFluidCells value="1"/>
<RefineAllPartialCells value="1"/>
<RefineAllSolidCells value="0"/>
<EnableThinChannelRefinement value="1"/>
<ExcelParameterCollection index="0">
""" + "".join(f"""<ExcelParameter index="{i}">
<ExcelParameterType value="{t}"/>
<ExcelParameterValue value="{v}"/>
</ExcelParameter>
""" for i, (t, v) in enumerate([(999, 0), (1260, -0.05), (1261, 0.25), (1262, -0.02), (1263, 0.08),
                                (1264, -0.02), (1265, 0.12)])) + """</ExcelParameterCollection>
</Local_Mesh>
</Features_Local_Mesh>"""

BOX = {"xmin": -0.05, "xmax": 0.25, "ymin": -0.02, "ymax": 0.08, "zmin": -0.02, "zmax": 0.12}


def test_the_solver_s_local_mesh_reads_as_box_and_levels():
    meshes = fc.local_meshes_of(flat_of(config(extra=LOCAL_MESH)))
    assert meshes == [{"name": "LM_box", "levels": {"fluid": 3, "solid": None, "partial": 4}, "channels": True,
                       "box_m": BOX}]


def test_a_local_mesh_moves_the_mesh_fingerprint_and_its_box_does_too():
    plain = flat_of(config())
    local = flat_of(config(extra=LOCAL_MESH))
    other = flat_of(config(extra=LOCAL_MESH.replace('value="0.25"', 'value="0.3"')))
    prints = {fc.fingerprint(f, "mesh") for f in (plain, local, other)}
    assert len(prints) == 3
    assert fc.make_case(local, "C")["local_meshes"][0]["box_m"] == BOX


def test_what_the_solver_did_not_take_is_named():
    meshes = fc.local_meshes_of(flat_of(config(extra=LOCAL_MESH)))
    ok = flow.local_mesh_mismatch(meshes, "LM_box", BOX, {"fluid": 3, "partial": 4})
    assert ok["differences"] == []
    bad = flow.local_mesh_mismatch(meshes, "LM_box", BOX, {"fluid": 3, "solid": 2})
    assert bad["differences"] == [{"key": "levels.solid", "have": None, "want": 2}]
    assert flow.local_mesh_mismatch(meshes, "other", BOX, {})["differences"][0]["have"] == "absent"


def test_a_project_from_a_template_gets_the_case_s_local_meshes_it_lacks():
    case = {"local_meshes": [{"name": "LM_box", "box_m": BOX, "levels": {"fluid": 3}}]}
    assert flow.missing_local_meshes(case, []) == case["local_meshes"]
    assert flow.missing_local_meshes(case, [{"name": "lm_box", "type": "local_mesh"}]) == []


# --- the global mesh's refinement and cell counts, written through the EFD API -----------------------


def test_the_curvature_criteria_is_two_one_minus_cos_of_the_angle():
    import math
    assert flow.curvature_angle(0.1499999999999999) == pytest.approx(0.3897607327974747, rel=1e-12)
    assert 2 * (1 - math.cos(flow.curvature_angle(0.2448))) == pytest.approx(0.2448)
    assert flow.curvature_angle(0) == 0.0
    with pytest.raises(SolidWorksError, match="out of range"):
        flow.curvature_angle(5)


def test_writable_refinement_and_cells_become_efd_values_and_the_rest_is_held():
    values, keys = flow.mesh_writes({"CaptureLevel": 2, "CellPerGap": 6, "EnableThinChannelRefinement": 1,
                                     "ChannelRefinementMethod": 0, "ToleranceCriteriaValue": 0.01}, [30, 20, 25])
    assert keys == ["CaptureLevel", "CellPerGap", "EnableThinChannelRefinement", "cells"]
    assert values == [[124, "int", 2], [123, "int", 6], [118, "bool", True],
                      [243, "int", 30], [244, "int", 20], [245, "int", 25]]
    assert flow.mesh_writes(None, None) == ([], [])


@pytest.mark.parametrize("refinement, cells", [({"CaptureLevel": 10}, None), ({"CaptureLevel": 1.5}, None),
                                               ({"CellPerGap": 0}, None), ({"EnableThinChannelRefinement": 2}, None),
                                               (None, [10, 10]), (None, [10, 0, 10]), (None, [10, 10.5, 10])])
def test_bad_refinement_or_cells_are_refused(refinement, cells):
    with pytest.raises(SolidWorksError):
        flow.mesh_writes(refinement, cells)


def test_a_case_s_mesh_block_is_written_when_the_mesh_is_manual():
    spec = flow.mesh_spec(fc.mesh_of(flat_of(config())))
    assert "cells" in spec["write_keys"] and spec["expect"]["refinement"]


# --- a mesh-only run: the cell counts from the mesher's report -----------------------------------------

MESHER_REPORT = """MESHER TOPOLOGY DATA:

BRICKS: Total                 2874094
BRICKS: Fluid                 2619711
BRICKS: Fluid Partial         344500
AV:     G.Total               3219174
AV:     G.Fluid               2620257
AV:     G.Solid               598917
AV:     G.Fluid Thin Profile    0.00 % (34)
"""


def test_the_mesher_report_gives_the_solve_s_cell_counts():
    # the solve of this mesh reported Total cells 2620257, Solid cells 598917
    assert flow.mesher_cells(MESHER_REPORT) == {"cells_fluid": 2620257, "cells_solid": 598917, "cells": 2620257}
    assert flow.mesher_cells("") == {}


def test_changing_a_local_mesh_needs_a_name_and_something_to_change():
    with pytest.raises(SolidWorksError, match="name"):
        flow.flow_local_mesh_set(None, "")
    with pytest.raises(SolidWorksError, match="Nothing to change"):
        flow.flow_local_mesh_set(None, "LM_box")
    with pytest.raises(SolidWorksError, match="0..9"):
        flow.flow_local_mesh_set(None, "LM_box", level=12)


def test_the_worker_knows_how_to_change_and_delete_items():
    from solidworks_mcp.rbr import flow_worker
    assert {"local_mesh_set", "delete_item"} <= set(flow_worker.OPS)


# --- finish conditions and going on from results -------------------------------------------------


FINISH_XML = '''<?xml version="1.0" encoding="UTF-8"?>
<settings product="FLOEFD" version ="1">
<ConvergenceOptions index="0">
<AnalWnd value="0.5"/>
<AnalWndUnits value="0"/>
<FinishCond value="{rule}"/>
<MaxCPUTime value="36000"/>
<MaxDV value="4"/>
<MaxIter value="100"/>
<UseConv value="1"/>
<UseManualAnalWnd value="{window}"/>
<UseManualMaxDV value="1"/>
<UseMaxCPUTime value="1"/>
<UseMaxDV value="1"/>
<UseMaxIter value="0"/>
<GoalsInfo index="0">
<GoalInfo index="0">
<Criteria value="-1"/>
<CriteriaPercentage value="3"/>
<CriteriaType value="0"/>
<Goal_Use_In_Convergence value="1"/>
<Name value="FX_body"/>
</GoalInfo>
<GoalInfo index="1">
<Criteria value="0.5"/>
<CriteriaType value="1"/>
<Goal_Use_In_Convergence value="0"/>
<Name value="FY_body"/>
</GoalInfo>
</GoalsInfo>
</ConvergenceOptions>
</settings>
'''


def test_the_finish_conditions_are_read_from_the_solver_file():
    finish = fc.finish_of(flat_of(FINISH_XML.format(rule=0, window=1)))
    assert finish["rule"] == "any" and finish["travels"] == 4 and finish["iterations"] is None
    assert finish["cpu_s"] == 36000 and finish["goals_convergence"] is True
    assert finish["analysis_window_travels"] == 0.5
    assert finish["goals"] == {"FX_body": {"in_convergence": True, "criteria": "auto 3%"},
                               "FY_body": {"in_convergence": False, "criteria": 0.5}}
    assert fc.finish_of(flat_of(FINISH_XML.format(rule=1, window=0)))["analysis_window_travels"] == "auto"
    assert fc.finish_of({}) == {}


def test_the_finish_conditions_enter_the_extras_and_the_fingerprint():
    a, b = flat_of(FINISH_XML.format(rule=0, window=1)), flat_of(FINISH_XML.format(rule=1, window=1))
    assert fc.extras_of(a)["finish"]["rule"] == "any"
    assert fc.fingerprint(a) != fc.fingerprint(b)


def test_a_finish_request_takes_only_what_is_given():
    assert flow.finish_request(rule="ALL", travels=2.2, goals={"FY_body": False}) == {
        "rule": 1, "travels": 2.2, "goals": {"FY_body": False}}
    assert flow.finish_request(iterations=150, drop=("cpu_s",), analysis_window_travels="auto") == {
        "iterations": 150, "cpu_s": None, "analysis_window_travels": None}


@pytest.mark.parametrize("kwargs", [
    {}, {"rule": "some"}, {"travels": 0}, {"travels": True}, {"iterations": 1.5}, {"cpu_s": -1},
    {"analysis_window_travels": 0}, {"goals": {"F": 1}}, {"goals": ["F"]}, {"drop": ("time",)},
])
def test_bad_finish_requests_are_refused(kwargs):
    with pytest.raises(SolidWorksError):
        flow.finish_request(**kwargs)


def test_what_the_solver_did_not_get_is_named():
    finish = fc.finish_of(flat_of(FINISH_XML.format(rule=1, window=0)))
    asked = flow.finish_request(rule="all", travels=4, analysis_window_travels="auto", drop=("iterations",),
                                goals={"FX_body": True, "FY_body": False})
    assert flow.finish_mismatch(finish, asked) == []
    asked = flow.finish_request(rule="any", travels=2.2, goals={"FY_body": True, "FZ_body": False})
    assert [d["key"] for d in flow.finish_mismatch(finish, asked)] == [
        "rule", "travels", "goals.FY_body.in_convergence", "goals.FZ_body.in_convergence"]


def test_mesh_only_and_resume_do_not_go_together():
    with pytest.raises(SolidWorksError, match="not both"):
        flow.solve_begin(None, mesh_only=True, resume=True)


def test_the_worker_sets_finish_conditions():
    from solidworks_mcp.rbr import flow_worker
    assert "finish_set" in flow_worker.OPS


def test_flow_s_adaptive_refinement_lists_written_at_meshing_leave_the_fingerprints_alone():
    before = flat_of(config(extra=EMPTY_LISTS + '\n<LocalSAR_UseLocalMeshSettLevels size="0"> </LocalSAR_UseLocalMeshSettLevels>'))
    meshed = flat_of(config(extra=(
        '<LocalSAR_LocalMeshSettLevels size="2"> 0 0 </LocalSAR_LocalMeshSettLevels>\n'
        '<LocalSAR_LocalMeshSettUuids size="2"> aaaa bbbb </LocalSAR_LocalMeshSettUuids>\n'
        '<LocalSAR_UseLocalMeshSettLevels size="2"> 0 0 </LocalSAR_UseLocalMeshSettLevels>')))
    used = flat_of(config(extra=(
        '<LocalSAR_LocalMeshSettLevels size="2"> 2 0 </LocalSAR_LocalMeshSettLevels>\n'
        '<LocalSAR_UseLocalMeshSettLevels size="2"> 1 0 </LocalSAR_UseLocalMeshSettLevels>')))
    for scope in ("all", "mesh"):
        assert fc.fingerprint(meshed, scope) == fc.fingerprint(before, scope)
    assert fc.fingerprint(used) != fc.fingerprint(before)
