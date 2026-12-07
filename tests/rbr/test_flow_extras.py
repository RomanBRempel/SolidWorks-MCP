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
