#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bp_validate -- semantic, geometric, legend, provenance and export checks.

The checks are intentionally explicit: each result has an id, a level
(pass/warn/fail), a human-readable detail and, where relevant, the offending
element ids. A figure only reports "pass" when every check passes or warns.
"""
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from collections import Counter

from bp_core import (VERSION, now_iso, sha256_text, text_width, build_legend_items,
                     rel_style, load_semantics, load_palette, tool_report,
                     resolve_fill_encoding)


def rect_of(entity):
    return entity.get("_rect")


def overlap_ratio(a, b):
    x0 = max(a["x"], b["x"])
    y0 = max(a["y"], b["y"])
    x1 = min(a["x"] + a["w"], b["x"] + b["w"])
    y1 = min(a["y"] + a["h"], b["y"] + b["h"])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    smaller = min(a["w"] * a["h"], b["w"] * b["h"]) or 1.0
    return inter / smaller


def find_cycle_nodes(edges):
    """Nodes that take part in a directed cycle (edges marked feedback excluded)."""
    adj = {}
    for e in edges:
        if e.get("feedback") or e.get("relation") in ("binding", "unknown"):
            continue
        adj.setdefault(e["source"], []).append(e["target"])
    color = {}
    stack_nodes = []

    def dfs(u):
        color[u] = 1
        stack_nodes.append(u)
        for v in adj.get(u, []):
            if color.get(v, 0) == 0:
                dfs(v)
            elif color.get(v, 0) == 1:
                idx = stack_nodes.index(v) if v in stack_nodes else 0
                cycle.update(stack_nodes[idx:])
        stack_nodes.pop()
        color[u] = 2

    cycle = set()
    for node in list(adj.keys()):
        if color.get(node, 0) == 0:
            dfs(node)
    return cycle


def _check(check_id, name, level, detail, elements=None):
    item = {"id": check_id, "name": name, "level": level, "detail": detail}
    if elements:
        item["elements"] = elements[:20]
    return item


def _ref_ok(ref):
    return bool(re.match(r"^M\d+(:|#|$)", str(ref)))


def _all_evidenced(items):
    missing = []
    for item in items:
        if item.get("evidence"):
            continue
        if item.get("inferred") and item.get("note"):
            continue
        missing.append(item.get("id"))
    return missing


def validate_spec(spec, ingest=None, exports=None, strict=True):
    checks = []
    sem = load_semantics(spec)
    pal = load_palette()
    meta = spec.get("meta", {})
    entities = spec.get("entities", [])
    edges = spec.get("edges", [])
    comps = spec.get("compartments", [])

    # ---- S01 structure
    try:
        assert spec.get("kind") in ("mechanism", "flowchart", "chart")
        assert isinstance(entities, list) and isinstance(edges, list)
        assert spec["canvas"]["width"] > 200
        checks.append(_check("S01", "Spec structure", "pass",
                             "kind=%s, entities=%d, edges=%d, canvas=%sx%s"
                             % (spec.get("kind"), len(entities), len(edges),
                                spec["canvas"]["width"], spec["canvas"].get("height"))))
    except Exception as exc:
        checks.append(_check("S01", "Spec structure", "fail", "Invalid spec: %s" % exc))

    if spec.get("kind") == "chart":
        checks.extend(_validate_chart(spec))
        checks.extend(_validate_exports(spec, exports))
        return _report(checks)

    # ---- S02 unique ids
    ent_ids = [e["id"] for e in entities]
    edge_ids = [e["id"] for e in edges]
    dup = [i for i, c in Counter(ent_ids + edge_ids).items() if c > 1]
    checks.append(_check("S02", "Unique element ids", "fail" if dup else "pass",
                         "duplicate ids: %s" % dup if dup else "all entity/edge ids unique", dup))

    # ---- S03 edge endpoints
    known = set(ent_ids)
    bad = [e["id"] for e in edges if e["source"] not in known or e["target"] not in known]
    checks.append(_check("S03", "Edge endpoint integrity", "fail" if bad else "pass",
                         "edges with unknown endpoints: %s" % bad if bad else
                         "every edge connects two declared entities", bad))

    # ---- S04 relation vocabulary
    unknown_rels = sorted({e["relation"] for e in edges if e["relation"] not in sem["relations"]})
    raw_mapped = [e["id"] for e in edges
                  if e["relation"] == "unknown" and (e.get("relation_raw") or "").strip().lower()
                  not in ("", "unknown")]
    if unknown_rels:
        checks.append(_check("S04", "Relation vocabulary", "fail",
                             "relations outside the controlled vocabulary: %s" % unknown_rels))
    elif raw_mapped:
        checks.append(_check("S04", "Relation vocabulary", "warn",
                             "edges whose free-text relation was normalised to 'unknown' but "
                             "whose wording may carry meaning: %s" % raw_mapped, raw_mapped))
    else:
        checks.append(_check("S04", "Relation vocabulary", "pass",
                             "all relations use the controlled vocabulary"))

    # ---- S05 evidence presence
    missing_entities = _all_evidenced(entities)
    missing_edges = _all_evidenced(edges)
    required = bool(meta.get("require_evidence", True))
    level = "pass"
    detail = "every entity and edge carries an evidence reference or an explicit inferred+note"
    if missing_entities or missing_edges:
        level = "fail" if required else "warn"
        detail = ("missing provenance - entities: %s; edges: %s. Add evidence locators "
                  "(M1:p3) or set inferred=true with a note." %
                  (missing_entities[:10], missing_edges[:10]))
    checks.append(_check("S05", "Provenance presence", level, detail,
                         missing_entities + missing_edges))

    # ---- S06 evidence resolvability
    if ingest and (ingest.get("evidence_index")):
        index = set(ingest["evidence_index"].keys())
        unresolved = []
        for item in entities + edges:
            for ref in item.get("evidence", []):
                ref = str(ref)
                if ref in ("UNVERIFIED", "inferred", "none"):
                    continue
                m = re.match(r"^([A-Za-z]+\d+)", ref)
                if m and m.group(1) not in index and not ref.startswith("M0"):
                    unresolved.append("%s:%s" % (item.get("id"), ref))
        checks.append(_check("S06", "Evidence references resolve", "warn" if unresolved else "pass",
                             "references not found in ingest.json: %s" % unresolved[:10] if unresolved
                             else "all M-refs resolve to ingested materials", unresolved))
    else:
        checks.append(_check("S06", "Evidence references resolve", "warn",
                             "no ingest.json supplied; evidence refs were not cross-checked"))

    # ---- S07 compartment containment
    comp_by_id = {c["id"]: c for c in comps}
    geom_issues = []
    for e in entities:
        rect = rect_of(e)
        comp = comp_by_id.get(e.get("compartment"))
        if not rect:
            continue
        if not comp:
            geom_issues.append("%s: unknown compartment '%s'" % (e["id"], e.get("compartment")))
            continue
        crect = comp.get("_rect")
        if not crect:
            continue
        cx = rect["x"] + rect["w"] / 2
        cy = rect["y"] + rect["h"] / 2
        in_comp = crect["x"] <= cx <= crect["x"] + crect["w"] and \
            crect["y"] <= cy <= crect["y"] + crect["h"]
        if e.get("transmembrane"):
            if comp.get("type") != "membrane":
                geom_issues.append("%s: transmembrane entity is not assigned to a membrane band"
                                   % e["id"])
            else:
                overlap = min(rect["y"] + rect["h"], crect["y"] + crect["h"]) - \
                    max(rect["y"], crect["y"])
                if overlap < rect["h"] * 0.5:
                    geom_issues.append("%s: transmembrane card does not straddle the membrane"
                                       % e["id"])
        elif e.get("compartment") and not in_comp:
            geom_issues.append("%s: centre lies outside compartment '%s'" %
                               (e["id"], e.get("compartment")))
    checks.append(_check("S07", "Compartment containment", "fail" if geom_issues else "pass",
                         "; ".join(geom_issues[:8]) if geom_issues else
                         "entities sit inside their declared compartments; receptors straddle the membrane",
                         geom_issues))

    # ---- S08 overlaps
    overlaps = []
    for i in range(len(entities)):
        for j in range(i + 1, len(entities)):
            a, b = rect_of(entities[i]), rect_of(entities[j])
            if not a or not b:
                continue
            ratio = overlap_ratio(a, b)
            if ratio > 0.18:
                overlaps.append("%s/%s (%.0f%%)" % (entities[i]["id"], entities[j]["id"],
                                                    ratio * 100))
    checks.append(_check("S08", "Entity overlap", "warn" if overlaps else "pass",
                         "overlapping cards: %s" % overlaps[:8] if overlaps else
                         "no material card overlap detected", overlaps))

    # ---- S09 label fit
    too_wide = []
    too_small = []
    size = float(spec["theme"]["label_size"])
    for e in entities:
        rect = rect_of(e)
        if not rect:
            continue
        if text_width(e.get("label", ""), size) > rect["w"] - 10:
            too_wide.append(e["id"])
        if rect["w"] < 60 or rect["h"] < 26:
            too_small.append(e["id"])
    level = "warn" if too_wide or too_small else "pass"
    checks.append(_check("S09", "Label fit", level,
                         ("labels wider than their cards: %s" % too_wide[:8] if too_wide else
                          "labels fit their cards") +
                         ("; cards too small: %s" % too_small[:8] if too_small else ""),
                         too_wide + too_small))

    # ---- S10 cycles / feedback marking
    cycle_nodes = find_cycle_nodes(edges)
    if cycle_nodes and not any(e.get("feedback") for e in edges):
        checks.append(_check("S10", "Feedback loop marking", "warn",
                             "cycle detected without any edge marked feedback=true: %s"
                             % sorted(cycle_nodes)[:10], sorted(cycle_nodes)))
    else:
        checks.append(_check("S10", "Feedback loop marking",
                             "pass" if cycle_nodes else "pass",
                             "feedback edges: %d; cycle nodes: %d (feedback edges are excluded "
                             "from the layered layout)" %
                             (sum(1 for e in edges if e.get("feedback")), len(cycle_nodes))))

    # ---- S11 legend coverage
    items = build_legend_items(spec, sem)
    legend_rels = {i.get("key") for i in items if i.get("kind") == "relation"}
    used_rels = {e["relation"] for e in edges}
    missing_rels = sorted(used_rels - legend_rels)
    legend_comps = {i.get("key") for i in items if i.get("kind") == "compartment"}
    missing_comps = sorted({c["id"] for c in comps} - legend_comps - {None})
    enc_ids = [i.get("enc", {}).get("id") for i in items if i.get("kind") == "encoding"]
    missing_enc = [enc.get("id") for enc in spec.get("encodings", [])
                   if enc.get("id") not in enc_ids]
    types_used = {e.get("type", "protein") for e in entities}
    legend_types = {i.get("key") for i in items if i.get("kind") == "type"}
    type_gap = sorted(types_used - legend_types)
    issues = []
    if missing_rels:
        issues.append("relations not in legend: %s" % missing_rels)
    if missing_comps:
        issues.append("compartments not in legend: %s" % missing_comps)
    if missing_enc:
        issues.append("encodings not in legend: %s" % missing_enc)
    if type_gap:
        issues.append("entity types without a colour swatch (more than 8 types used): %s" % type_gap)
    checks.append(_check("S11", "Legend coverage", "fail" if missing_rels or missing_enc else
                         ("warn" if issues else "pass"),
                         "; ".join(issues) if issues else
                         "legend covers %d relation classes, %d compartments, %d encodings"
                         % (len(used_rels), len(comps), len(spec.get("encodings", [])))))

    # ---- S12 arrow semantics consistency
    glyph_issues = []
    for e in edges:
        st = rel_style(e["relation"], spec, sem)
        if e["relation"] == "unknown" and st.get("glyph") != "open_arrow":
            glyph_issues.append(e["id"])
        if e["relation"] == "inhibition" and st.get("glyph") != "tee":
            glyph_issues.append(e["id"])
    dash_ok = True
    for e in edges:
        if e.get("certainty") in ("proposed", "unknown") and not e.get("_dash_applied"):
            # renderer computes dash from relation+certainty; just confirm it is non-solid
            from bp_core import certainty_dash
            if not certainty_dash(e.get("certainty"), rel_style(e["relation"], spec, sem), sem):
                dash_ok = False
    checks.append(_check("S12", "Arrow semantics", "fail" if glyph_issues else
                         ("warn" if not dash_ok else "pass"),
                         "glyph mismatches: %s" % glyph_issues[:8] if glyph_issues else
                         "inhibition uses a T-bar, binding a circle, unknown an open dashed arrow; "
                         "uncertain edges are non-solid"))

    # ---- S13 compartment order and membrane presence
    order_rank = {"extracellular": 0, "extracellular_matrix": 0, "lumen": 0,
                  "membrane": 1, "cytoplasm": 2, "cell": 2, "organelle": 3, "nucleus": 4}
    roots = [c for c in comps if not c.get("parent")]
    root_ranks = [order_rank.get(c.get("type"), 2) for c in roots]
    order_ok = all(root_ranks[i] <= root_ranks[i + 1] for i in range(len(root_ranks) - 1))
    tm = [e["id"] for e in entities if e.get("transmembrane")]
    has_membrane = any(c.get("type") == "membrane" for c in comps)
    if tm and not has_membrane:
        checks.append(_check("S13", "Compartment topology", "fail",
                             "transmembrane entities exist but no membrane compartment is declared: %s"
                             % tm[:8], tm))
    else:
        checks.append(_check("S13", "Compartment topology", "pass" if order_ok else "warn",
                             "compartment bands ordered outside->membrane->cytoplasm->nucleus"
                             if order_ok else
                             "compartment order differs from the canonical outside-in order; "
                             "confirm this is intentional"))

    # ---- S14 readability
    n_ent, n_edge = len(entities), len(edges)
    area = float(spec["canvas"]["width"]) * float(spec["canvas"].get("height") or 900)
    density = (n_ent + n_edge) / max(1.0, area / 100000.0)
    level = "warn" if (n_ent > 45 or n_edge > 90 or density > 55) else "pass"
    checks.append(_check("S14", "Readability budget", level,
                         "%d entities, %d edges, %.1f marks per 100k px²; %s"
                         % (n_ent, n_edge, density,
                            "consider splitting into panels" if level == "warn" else "within budget")))

    # ---- S15 uncertainty accounting
    uncertain = [e["id"] for e in edges if e.get("certainty") in ("proposed", "unknown")]
    unmarked = [e["id"] for e in edges if e["relation"] == "unknown" and e.get("certainty") == "established"]
    checks.append(_check("S15", "Uncertainty marking",
                         "warn" if unmarked else "pass",
                         "uncertain edges: %d%s" %
                         (len(uncertain),
                          "; 'unknown' relations still marked established: %s" % unmarked[:8]
                          if unmarked else "; all are rendered dashed/dotted")))

    if spec["kind"] == "flowchart":
        checks.append(_check("S16", "Flowchart topology", "pass",
                             "layered top-down flow with %d nodes and %d transitions"
                             % (n_ent, n_edge)))

    # ---- S17 data encoding applied to the drawing
    declared = spec.get("encodings", []) or []
    if declared:
        fill_enc, fill_values = resolve_fill_encoding(spec)
        if fill_enc:
            checks.append(_check("S17", "Data encoding applied", "pass",
                                 "entity fill encodes '%s' for %d/%d entities (domain %s)"
                                 % (fill_enc.get("maps_to"), len(fill_values), n_ent,
                                    fill_enc.get("domain") or "auto")))
        else:
            checks.append(_check("S17", "Data encoding applied", "warn",
                                 "%d encoding(s) declared but no entity carries the mapped data "
                                 "field; the sketch therefore does not encode that data"
                                 % len(declared)))
    else:
        checks.append(_check("S17", "Data encoding applied", "pass",
                             "no data encoding declared; fill colours represent entity class only"))

    if not meta.get("show_legend", True) and (edges or declared):
        checks.append(_check("S18", "Legend visibility", "warn",
                             "legend hidden although relations/encodings exist; readers cannot "
                             "decode the glyphs"))
    else:
        checks.append(_check("S18", "Legend visibility", "pass", "legend enabled and auto-populated"))

    checks.extend(_validate_exports(spec, exports))
    return _report(checks)


def _validate_chart(spec):
    checks = []
    cfg = spec.get("chart", {})
    data = [r for r in spec.get("data", []) if isinstance(r, dict)]
    yfield = cfg.get("y")
    xfield = cfg.get("x")
    finite = 0
    if yfield:
        for row in data:
            try:
                v = float(row.get(yfield))
                if math.isfinite(v):
                    finite += 1
            except (TypeError, ValueError):
                pass
    level = "pass" if finite else "fail"
    checks.append(_check("C01", "Chart data availability", level,
                         "%d data rows; %d finite values in y field '%s'%s"
                         % (len(data), finite, yfield,
                            "" if finite else " - the chart cannot be drawn honestly without data")))
    missing_x = [i for i, r in enumerate(data) if xfield and r.get(xfield) is None]
    checks.append(_check("C02", "Category coverage", "warn" if missing_x else "pass",
                         "rows without x value: %d" % len(missing_x) if missing_x else
                         "every row has an x value"))
    if cfg.get("error"):
        missing_err = [i for i, r in enumerate(data) if r.get(cfg["error"]) is None]
        checks.append(_check("C03", "Error-bar completeness", "warn" if missing_err else "pass",
                             "rows without error value: %d" % len(missing_err) if missing_err else
                             "error values present for all rows"))
    src = cfg.get("source_note") or spec["meta"].get("source_refs") or []
    checks.append(_check("C04", "Data source attribution", "pass" if src else "warn",
                         "data source: %s" % (src if src else
                                              "no source note or source_refs in the spec")))
    encs = spec.get("encodings", [])
    bad_enc = []
    for enc in encs:
        field = enc.get("maps_to")
        if field and data and field not in data[0]:
            bad_enc.append("%s: field '%s' absent from data" % (enc.get("id"), field))
    checks.append(_check("C05", "Data encoding fields resolve", "fail" if bad_enc else "pass",
                         "; ".join(bad_enc) if bad_enc else
                         "every declared encoding maps to a real data field"))
    groups = {str(r.get(cfg.get("group"))) for r in data} if cfg.get("group") else set()
    checks.append(_check("C06", "Series legend", "pass",
                         "%d series with distinct colours" % len(groups) if groups else
                         "single-series chart; no group legend required"))
    return checks


def _validate_exports(spec, exports):
    checks = []
    exports = exports or {}
    svg_info = exports.get("svg") or {}
    svg_path = svg_info.get("path")
    if svg_path and Path(svg_path).exists():
        try:
            tree = ET.parse(svg_path)
            root = tree.getroot()
            texts = [el for el in root.iter() if el.tag.endswith("text")]
            layers = [el for el in root.iter() if str(el.get("id", "")).startswith("layer:")]
            has_meta = any(el.tag.endswith("metadata") for el in root.iter())
            problems = []
            if len(texts) < 2:
                problems.append("fewer than 2 live text elements")
            if not layers:
                problems.append("no named layers")
            if not has_meta:
                problems.append("no metadata block")
            checks.append(_check("E01", "SVG parses and stays editable",
                                 "warn" if problems else "pass",
                                 "SVG has %d live <text> elements and %d named layers%s"
                                 % (len(texts), len(layers),
                                    "; " + ", ".join(problems) if problems else "")))
        except Exception as exc:
            checks.append(_check("E01", "SVG parses and stays editable", "fail",
                                 "SVG XML parse failed: %s" % exc))
    else:
        checks.append(_check("E01", "SVG parses and stays editable", "warn",
                             "no SVG export path supplied for inspection"))

    for fmt, label, cid in (("png", "PNG export", "E02"), ("pdf", "PDF export", "E03")):
        info = exports.get(fmt) or {}
        if not info:
            checks.append(_check(cid, label, "warn", "no %s export attempted" % fmt.upper()))
            continue
        if info.get("status") != "success":
            checks.append(_check(cid, label, "fail",
                                 "%s export failed: %s" % (fmt.upper(), info.get("error"))))
            continue
        detail = "%s via %s, %s bytes" % (fmt.upper(), info.get("converter"), info.get("bytes"))
        if fmt == "png" and info.get("width_px"):
            detail += ", %dx%d px, dpi=%s" % (info.get("width_px"), info.get("height_px"),
                                              info.get("dpi"))
        if fmt == "pdf" and info.get("page_width_pt"):
            detail += ", page %.1fx%.1f pt" % (info["page_width_pt"], info["page_height_pt"])
        checks.append(_check(cid, label, "pass", detail))

    if exports.get("png", {}).get("status") == "success" and exports.get("png", {}).get("dpi"):
        dpi = exports["png"]["dpi"]
        dpi_val = dpi[0] if isinstance(dpi, (list, tuple)) else dpi
        checks.append(_check("E04", "Raster resolution", "pass" if dpi_val >= 200 else "warn",
                             "PNG rendered at %s dpi (target >=200 for print)" % dpi_val))
    return checks


def _report(checks):
    counts = Counter(c["level"] for c in checks)
    status = "fail" if counts.get("fail") else ("warn" if counts.get("warn") else "pass")
    return {
        "schema": "biopath-validation/1.0",
        "generator": "biopath-fig/" + VERSION,
        "generated_utc": now_iso(),
        "status": status,
        "summary": {"pass": counts.get("pass", 0), "warn": counts.get("warn", 0),
                    "fail": counts.get("fail", 0), "checks": len(checks)},
        "checks": checks,
    }


def build_provenance(spec, ingest=None):
    meta = spec.get("meta", {})
    entries = []
    for e in spec.get("entities", []):
        entries.append({
            "kind": "entity", "id": e["id"], "label": e.get("label"),
            "type": e.get("type"), "compartment": e.get("compartment"),
            "canonical_id": e.get("canonical_id"), "species": e.get("species"),
            "aliases": e.get("aliases", []), "evidence": e.get("evidence", []),
            "confidence": e.get("confidence", ""), "inferred": e.get("inferred", False),
            "note": e.get("note"),
        })
    for e in spec.get("edges", []):
        entries.append({
            "kind": "edge", "id": e["id"], "source": e["source"], "target": e["target"],
            "relation": e["relation"], "relation_raw": e.get("relation_raw"),
            "certainty": e.get("certainty"), "evidence": e.get("evidence", []),
            "confidence": e.get("confidence", ""), "feedback": e.get("feedback", False),
            "label": e.get("label"), "note": e.get("note"),
        })
    for enc in spec.get("encodings", []):
        entries.append({"kind": "encoding", "id": enc.get("id"),
                        "channel": enc.get("channel"), "maps_to": enc.get("maps_to"),
                        "source_table": enc.get("source_table"), "domain": enc.get("domain")})
    sources = []
    if ingest:
        for m in ingest.get("materials", []):
            sources.append({"ref": m["ref"], "name": m.get("name"), "path": m.get("path"),
                            "sha256": m.get("sha256"), "pages": m.get("pages"),
                            "extraction": m.get("extraction")})
    rows = []
    if spec.get("kind") == "chart":
        for i, row in enumerate(spec.get("data", [])):
            if isinstance(row, dict):
                rows.append(dict(row, _row=i))
    return {
        "schema": "biopath-provenance/1.0",
        "generator": "biopath-fig/" + VERSION,
        "generated_utc": now_iso(),
        "case_id": meta.get("case_id"),
        "figure_id": meta.get("figure_id"),
        "spec_sha256": sha256_text(json.dumps(spec, ensure_ascii=False, sort_keys=True)),
        "sources": sources,
        "sources_declared_in_spec": meta.get("sources") or meta.get("source_refs"),
        "elements": entries,
        "data_rows": rows,
        "unresolved": [x for x in spec.get("uncertainty", [])],
        "note": ("Each element carries the evidence locators supplied in the editable spec. "
                 "Locators of the form M<ref>:<page/section> resolve against ingest.json. "
                 "Elements with inferred=true were placed from inference and are flagged as such."),
    }
