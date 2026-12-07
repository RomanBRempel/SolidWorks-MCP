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


def test_one_level_sets_all_three_and_a_named_one_overrides():
    assert flow.local_levels(3) == {"fluid": 3, "solid": 3, "partial": 3}
    assert flow.local_levels(3, partial=5) == {"fluid": 3, "solid": 3, "partial": 5}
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


def test_local_mesh_entries_enter_the_mesh_fingerprint_and_the_case():
    plain = flat_of(config(extra=EMPTY_LISTS))
    local = flat_of(config(extra='<LocalSAR_LocalMeshSettLevels size="1"> 3 </LocalSAR_LocalMeshSettLevels>'))
    assert fc.local_meshes_of(plain) == {}
    assert fc.local_meshes_of(local) == {"LocalSAR_LocalMeshSettLevels": "3",
                                         "LocalSAR_LocalMeshSettLevels@size": "1"}
    assert fc.fingerprint(local, "mesh") != fc.fingerprint(plain, "mesh")
    assert "local_meshes" in fc.make_case(local, "C")
