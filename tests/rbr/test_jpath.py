"""jpath: the JMESPath subset sw_batch reads step results with (pure)."""

import pytest

from solidworks_mcp.rbr import jpath

DATA = {
    "box": {"ok": True, "dimensions": {"width": "D1@Sketch1", "depth": "D1@Boss"}, "volume": 24000.0},
    "feats": {"count": 3, "features": [
        {"name": "Sketch1", "type": "ProfileFeature", "suppressed": False},
        {"name": "Boss", "type": "Extrusion", "suppressed": False},
        {"name": "Cut", "type": "ICE", "suppressed": True, "error": {"code": 5}},
    ]},
    "nested": {"rows": [[1, 2], [3], []]},
    "odd key": {"a-b": 7},
}


@pytest.mark.parametrize("path, expected", [
    ("box.dimensions.width", "D1@Sketch1"),
    ("$box.dimensions.depth", "D1@Boss"),
    ("feats.features[0].name", "Sketch1"),
    ("feats.features[-1].name", "Cut"),
    ("feats.features[*].name", ["Sketch1", "Boss", "Cut"]),
    ("feats.features[1:].type", ["Extrusion", "ICE"]),
    ("feats.features[?suppressed].name", ["Cut"]),
    ("feats.features[?type == 'Extrusion'].name | [0]", "Boss"),
    ("feats.features[?error.code == `5`].name", ["Cut"]),
    ("nested.rows[]", [1, 2, 3]),
    ("length(feats.features)", 3),
    ("feats.features[*].error.code", [5]),
    ("\"odd key\".\"a-b\"", 7),
    ("box.volume > `1000` && box.ok", True),
    ("box.missing || 'fallback'", "fallback"),
    ("!box.missing", True),
    ("{w: box.dimensions.width, n: feats.count}", {"w": "D1@Sketch1", "n": 3}),
    ("[box.volume, feats.count]", [24000.0, 3]),
    ("box.dimensions.*", ["D1@Sketch1", "D1@Boss"]),
    ("keys(box.dimensions)", ["width", "depth"]),
    ("join(', ', feats.features[*].name)", "Sketch1, Boss, Cut"),
    ("contains(feats.features[*].name, 'Boss')", True),
    ("max(nested.rows[])", 3),
    ("to_string(feats.count)", "3"),
    ("feats.features[?name == $box.dimensions.depth].name", []),
    ("box.nothing.deeper", None),
    ("feats.features[9].name", None),
])
def test_paths(path, expected):
    assert jpath.search(path, DATA) == expected


def test_a_root_reference_inside_a_filter_reads_the_root():
    data = {"want": {"type": "ICE"}, "feats": DATA["feats"]}
    assert jpath.search("feats.features[?type == $want.type].name", data) == ["Cut"]


def test_search_with_a_separate_root():
    expr = jpath.compile("{mine: count, other: $box.volume}")
    assert expr.search(DATA["feats"], DATA) == {"mine": 3, "other": 24000.0}


@pytest.mark.parametrize("bad", ["", "box..x", "box.[", "feats.features[?", "$", "box.dimensions.width)", "nope("])
def test_a_bad_path_says_so(bad):
    with pytest.raises(jpath.PathError):
        jpath.compile(bad)


def test_an_unknown_function_is_refused():
    with pytest.raises(jpath.PathError):
        jpath.search("frobnicate(box)", DATA)


def test_root_names():
    assert jpath.root_names("box.dimensions.width") == {"box"}
    assert jpath.root_names("$box.x == feats.count") == {"box", "feats"}
    assert jpath.root_names("feats.features[?name == $box.x].name") == {"feats", "box"}
    assert jpath.root_names("length(feats.features) > `2`") == {"feats"}
    # applied to one step's result: a bare field is that result's, only `$name` reads a step
    assert jpath.root_names("mass_properties.volume_mm3", bare=False) == set()
    assert jpath.root_names("{v: volume, w: $box.volume}", bare=False) == {"box"}


@pytest.mark.parametrize("value, expected", [(None, False), (False, False), ("", False), ([], False), ({}, False),
                                             (0, True), ("x", True), ([0], True), (True, True)])
def test_truthy_is_jmespaths(value, expected):
    assert jpath.truthy(value) is expected
