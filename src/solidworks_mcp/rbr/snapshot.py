"""sw_context: the current document in ONE read.

Getting to know a document used to take a call per question - list_features, list_dimensions,
list_equations, list_bodies, get_mass_properties, list_configurations, list_external_refs -
each with its own round trip and its own walk of the tree. This answers them together, from
the same session functions (so every number is the one the single tools give), without making
the document SolidWorks' active one, and clipped: `max_items` per section, 30 KB in all.
"""

import json

from ..errors import SolidWorksError

# section -> the document types it exists for (None: every type)
SECTIONS = {
    "document": None,
    "configurations": None,
    "features": None,
    "dimensions": ("part",),
    "equations": ("part", "assembly"),
    "bodies": ("part",),
    "mass": ("part", "assembly"),
    "components": ("assembly",),
    "external_refs": ("part", "assembly"),
}
MAX_ITEMS = 500
REPLY_LIMIT = 30_000   # bytes of the reply as JSON (UTF-8)
# the list a section is clipped by
LISTS = {"configurations": "names", "features": "items", "dimensions": "items", "equations": "items",
         "bodies": "items", "components": "items", "external_refs": "items"}


def pick_sections(include, kind: str) -> tuple:
    """(sections to read, sections asked for that this document type has not); pure.
    include None: every section the type has."""
    if include is None or include == []:
        return [name for name, kinds in SECTIONS.items() if kinds is None or kind in kinds], []
    if isinstance(include, str):
        include = [part.strip() for part in include.split(",") if part.strip()]
    wanted = [str(name).lower() for name in include]
    unknown = [name for name in wanted if name not in SECTIONS]
    if unknown:
        raise SolidWorksError(f"include: no section {', '.join(repr(n) for n in unknown)}; "
                              f"sections: {', '.join(SECTIONS)}.")
    wanted = list(dict.fromkeys(wanted))
    absent = [name for name in wanted if SECTIONS[name] is not None and kind not in SECTIONS[name]]
    return [name for name in wanted if name not in absent], absent


def clip(items: list, limit: int) -> tuple:
    """(the first `limit` items, how many there are when that is more - else None); pure."""
    items = list(items)
    return (items, None) if len(items) <= limit else (items[:limit], len(items))


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def shrink(reply: dict, limit: int = REPLY_LIMIT) -> dict:
    """The reply within `limit` bytes: the longest list is halved until it fits, and
    `truncated` names each clipped section with its full count. Pure."""
    guard = 0
    while _size(reply) > limit and guard < 40:
        guard += 1
        biggest, size = None, 0
        for name, key in LISTS.items():
            section = reply.get(name)
            if isinstance(section, dict) and isinstance(section.get(key), list) and len(section[key]) > 1:
                weight = _size(section[key])
                if weight > size:
                    biggest, size = name, weight
        if biggest is None:
            break
        key = LISTS[biggest]
        items = reply[biggest][key]
        reply.setdefault("truncated", {}).setdefault(biggest, reply[biggest].get("count", len(items)))
        reply[biggest][key] = items[:max(1, len(items) // 2)]
    return reply


def sw_context(session, include=None, max_items: int = 50) -> dict:
    """The snapshot (see the module doc). Sections that fail say so in place; the others stand."""
    model = session._current_model()
    kind = session._DOC_TYPES.get(int(model.GetType()), "other")
    sections, absent = pick_sections(include, kind)
    try:
        limit = max(1, min(int(max_items), MAX_ITEMS))
    except (TypeError, ValueError):
        raise SolidWorksError("max_items is a number of items per section (1..500).") from None
    reply = {"ok": True}
    truncated = {}
    session._reading += 1   # read where it is: the document is not brought to the front
    try:
        for name in sections:
            try:
                section = READERS[name](session, model, kind)
            except SolidWorksError as exc:
                section = {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - one section must not cost the others
                section = {"error": f"{type(exc).__name__}: {exc}"}
            key = LISTS.get(name)
            if key and isinstance(section.get(key), list):
                section[key], total = clip(section[key], limit)
                if total is not None:
                    truncated[name] = total
            reply[name] = section
    finally:
        session._reading -= 1
    for name in absent:
        reply[name] = {"not_applicable": f"a {kind} has no {name}"}
    if truncated:
        reply["truncated"] = truncated
        reply["hint"] = ("truncated: sections cut to max_items, with their full counts; raise max_items, or "
                         "read one section alone (include=[...]).")
    return shrink(reply)


# --- the sections ---------------------------------------------------------------------------------


def _document(session, model, kind) -> dict:
    return session._document_entry(model)


def _configurations(session, model, kind) -> dict:
    from . import tools
    found = tools.list_configurations(session)
    return {"active": found.get("active"), "count": found.get("count"), "names": found.get("configurations")}


def _features(session, model, kind) -> dict:
    if kind == "part":
        found = session.list_features()
        items = found["features"]
    else:   # an assembly's or a drawing's tree: the same entry per feature (mates, components, views)
        found, items = {}, []
        for feat in session._iter_features():
            entry = {"name": feat.Name, "type": feat.GetTypeName2()}
            try:
                entry["suppressed"] = bool(session._is_suppressed(feat))
                code, warning = feat.GetErrorCode2()
                if code:
                    entry["error"] = session._error_entry(code, warning)
            except Exception:  # noqa: BLE001 - a tree item that is no feature proper
                pass
            items.append(entry)
    out = {"count": len(items), "items": items}
    errors = [{"name": f["name"], **f["error"]} for f in items if f.get("error")]
    if errors:
        out["errors"] = errors[:50]
    loose = found.get("under_defined_sketches")
    if loose:
        out["under_defined_sketches"] = loose[:50]
    return out


def _dimensions(session, model, kind) -> dict:
    items = []
    for entry in session.list_dimensions()["dimensions"]:
        item = {"name": entry["name"], "value": entry["value"], "unit": entry["unit"]}
        if not entry["driving"]:
            item["driven"] = True
        items.append(item)
    return {"count": len(items), "items": items}


def _equations(session, model, kind) -> dict:
    entries = session._equation_entries()
    variables = {e["name"]: e["value"] for e in entries if e["global"] and e["name"]}
    items = []
    for entry in entries:
        item = {"equation": entry["equation"], "value": entry["value"]}
        if entry.get("broken"):
            item["broken"] = True
        items.append(item)
    return {"count": len(items), "globals": variables, "items": items}


def _bodies(session, model, kind) -> dict:
    found = session.list_bodies()
    return {"count": found["count"], "items": found["bodies"]}


def _mass(session, model, kind) -> dict:
    out = dict(session.get_mass_properties()["mass_properties"])
    if kind == "part":
        try:
            from .. import binding
            out["material"] = session._material_name(binding.wrap(model, session._mod.IPartDoc)) or None
        except Exception:  # noqa: BLE001 - the numbers stand without the name
            pass
    return out


def _components(session, model, kind) -> dict:
    items = []
    for comp in session._components(session._require_assembly()):
        item = {"name": comp.Name2, "path": comp.GetPathName()}
        try:
            if comp.IsSuppressed():
                item["suppressed"] = True
        except Exception:  # noqa: BLE001
            pass
        items.append(item)
    return {"count": len(items), "items": items}


def _external_refs(session, model, kind) -> dict:
    from . import derive
    found = derive.list_external_refs(session)
    out = {"count": found["count"], "items": found["references"]}
    if found.get("warning"):
        out["warning"] = found["warning"]
    return out


READERS = {"document": _document, "configurations": _configurations, "features": _features,
           "dimensions": _dimensions, "equations": _equations, "bodies": _bodies, "mass": _mass,
           "components": _components, "external_refs": _external_refs}
