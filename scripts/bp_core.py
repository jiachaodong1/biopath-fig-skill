#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bp_core -- shared model utilities for biopath-fig.

Pure standard library. Holds resource loading, spec normalisation, topological
ranking, compartment/entity layout and SVG->raster/vector export helpers.
"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"
SCHEMA_VERSION = "1.0"
SKILL_ROOT = Path(__file__).resolve().parent.parent
RES_DIR = SKILL_ROOT / "resources"

# ----------------------------------------------------------------------------
# Small utilities
# ----------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        if default is not None:
            return default
        raise


def save_json(path, obj, indent=2):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def num(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return "0"
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return ("%.2f" % f).rstrip("0").rstrip(".")


def text_width(text, size):
    """Conservative width estimate in SVG user units (no font metrics needed)."""
    w = 0.0
    for ch in str(text):
        o = ord(ch)
        if o >= 0x2E80:
            w += size * 1.02
        elif ch in "MW@%&":
            w += size * 0.84
        elif ch in "il.,:;'|!`":
            w += size * 0.29
        elif ch == " ":
            w += size * 0.30
        elif ch.isupper():
            w += size * 0.66
        else:
            w += size * 0.55
    return w


def wrap_text(text, max_width, size, max_lines=2):
    words = str(text).split()
    if not words:
        return [""]
    lines, cur = [], words[0]
    for word in words[1:]:
        trial = cur + " " + word
        if text_width(trial, size) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
            if len(lines) >= max_lines - 1:
                break
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip() + "…"
    # If a single long word still overflows, truncate it
    out = []
    for ln in lines:
        if text_width(ln, size) > max_width and len(ln) > 4:
            cut = ln
            while cut and text_width(cut + "…", size) > max_width:
                cut = cut[:-1]
            ln = cut + "…"
        out.append(ln)
    return out


def slug(value):
    s = re.sub(r"[^A-Za-z0-9_.:-]+", "_", str(value)).strip("_")
    return s or "x"


def get_any(d, keys, default=None):
    if isinstance(d, dict):
        for key in keys:
            if key in d and d[key] not in (None, ""):
                return d[key]
    return default


def deep_copy(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False))


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def refs_to_list(value):
    """Normalise evidence refs to a list of short strings."""
    out = []
    for item in as_list(value):
        if isinstance(item, str):
            if item.strip():
                out.append(item.strip())
        elif isinstance(item, dict):
            ref = get_any(item, ["ref", "id", "source", "path", "locator", "citation"])
            if ref:
                out.append(str(ref))
        else:
            out.append(str(item))
    return out


# ----------------------------------------------------------------------------
# Resources (embedded defaults; JSON resources may override)
# ----------------------------------------------------------------------------

DEFAULT_SEMANTICS = {
    "version": "1.0",
    "relations": {
        "activation": {"glyph": "arrow", "color": "#1b7f3b", "legend_label": "Activation / positive regulation", "dash": None, "badge": None},
        "inhibition": {"glyph": "tee", "color": "#b3261e", "legend_label": "Inhibition / negative regulation", "dash": None, "badge": None},
        "binding": {"glyph": "circle", "color": "#1f4e79", "legend_label": "Binding / physical interaction", "dash": None, "badge": None},
        "phosphorylation": {"glyph": "arrow", "color": "#8a5a00", "legend_label": "Phosphorylation", "dash": None, "badge": "P"},
        "ubiquitination": {"glyph": "arrow", "color": "#6b21a8", "legend_label": "Ubiquitination", "dash": None, "badge": "Ub"},
        "transport": {"glyph": "double_arrow", "color": "#0f766e", "legend_label": "Transport / translocation", "dash": None, "badge": None},
        "recruitment": {"glyph": "arrow", "color": "#1f4e79", "legend_label": "Recruitment", "dash": "5 3", "badge": None},
        "transcription": {"glyph": "arrow", "color": "#334155", "legend_label": "Transcription", "dash": None, "badge": "T"},
        "translation": {"glyph": "arrow", "color": "#334155", "legend_label": "Translation", "dash": None, "badge": "TL"},
        "catalysis": {"glyph": "arrow", "color": "#0f766e", "legend_label": "Catalysis", "dash": None, "badge": None},
        "unknown": {"glyph": "open_arrow", "color": "#6b7280", "legend_label": "Relation unclear / not stated", "dash": "2 4", "badge": "?"},
    },
    "certainty_styles": {
        "established": {"dash": None, "note": "solid"},
        "proposed": {"dash": "6 4", "note": "dashed"},
        "unknown": {"dash": "2 4", "note": "dotted"},
    },
}

DEFAULT_PALETTE = {
    "version": "1.0",
    "type_colors": {
        "protein": {"fill": "#dbeafe", "stroke": "#1d4ed8", "text": "#0f172a"},
        "receptor": {"fill": "#e0f2fe", "stroke": "#0369a1", "text": "#0c1a2b"},
        "kinase": {"fill": "#ede9fe", "stroke": "#6d28d9", "text": "#1f1235"},
        "phosphatase": {"fill": "#fae8ff", "stroke": "#a21caf", "text": "#2a0a2e"},
        "gene": {"fill": "#fef3c7", "stroke": "#b45309", "text": "#231303"},
        "transcription_factor": {"fill": "#ffe4e6", "stroke": "#be123c", "text": "#2b0710"},
        "complex": {"fill": "#dcfce7", "stroke": "#15803d", "text": "#06210f"},
        "small_molecule": {"fill": "#f3f4f6", "stroke": "#4b5563", "text": "#111827"},
        "drug": {"fill": "#f1f5f9", "stroke": "#64748b", "text": "#0f172a"},
        "ion": {"fill": "#fce7f3", "stroke": "#be185d", "text": "#2b0714"},
        "metabolite": {"fill": "#f5f5f4", "stroke": "#57534e", "text": "#1c1917"},
        "cell": {"fill": "#fef2f2", "stroke": "#b91c1c", "text": "#2b0b0b"},
        "organelle": {"fill": "#ecfdf5", "stroke": "#047857", "text": "#052e22"},
        "phenotype": {"fill": "#f5f3ff", "stroke": "#6d28d9", "text": "#1e1b4b"},
        "other": {"fill": "#eef2f7", "stroke": "#475569", "text": "#0f172a"},
    },
    "compartment_fills": {
        "extracellular": "#f8fafc", "membrane": "#e9d8a6", "cytoplasm": "#f7fbf7",
        "nucleus": "#eef2ff", "organelle": "#f0fdfa", "lumen": "#f8fafc",
        "extracellular_matrix": "#f5f3ef", "cell": "#fbfbfd",
    },
    "group_palette": ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00",
                      "#56B4E9", "#7F6000", "#000000"],
    "diverging": ["#2166AC", "#67A9CF", "#D1E5F0", "#F7F7F7", "#FDDBC7",
                  "#EF8A62", "#B2182B"],
    "sequential": ["#F7FBFF", "#C6DBEF", "#6BAED6", "#2171B5", "#08306B"],
}

REL_SYNONYMS = {
    "activate": "activation", "activates": "activation", "activated": "activation",
    "activation": "activation", "promote": "activation", "promotes": "activation",
    "promotion": "activation", "induce": "activation", "induces": "activation",
    "induction": "activation", "stimulate": "activation", "stimulates": "activation",
    "stimulation": "activation", "enhance": "activation", "enhances": "activation",
    "upregulate": "activation", "upregulates": "activation", "upregulation": "activation",
    "increase": "activation", "increases": "activation", "drive": "activation",
    "drives": "activation", "positive": "activation", "positive_regulation": "activation",
    "inhibit": "inhibition", "inhibits": "inhibition", "inhibition": "inhibition",
    "suppress": "inhibition", "suppresses": "inhibition", "suppression": "inhibition",
    "repress": "inhibition", "represses": "inhibition", "repression": "inhibition",
    "reduce": "inhibition", "reduces": "inhibition", "decrease": "inhibition",
    "decreases": "inhibition", "block": "inhibition", "blocks": "inhibition",
    "attenuate": "inhibition", "attenuates": "inhibition", "downregulate": "inhibition",
    "downregulates": "inhibition", "downregulation": "inhibition", "negative": "inhibition",
    "negative_regulation": "inhibition", "phosphorylate": "phosphorylation",
    "phosphorylates": "phosphorylation", "phosphorylation": "phosphorylation",
    "ubiquitinate": "ubiquitination", "ubiquitinates": "ubiquitination",
    "ubiquitination": "ubiquitination", "ubiquitylation": "ubiquitination",
    "bind": "binding", "binds": "binding", "binding": "binding", "bound": "binding",
    "interact": "binding", "interacts": "binding", "interaction": "binding",
    "associate": "binding", "associates": "binding", "complex": "binding",
    "transport": "transport", "transports": "transport", "translocate": "transport",
    "translocates": "transport", "translocation": "transport", "import": "transport",
    "imports": "transport", "export": "transport", "exports": "transport",
    "secretion": "transport", "release": "transport", "trafficking": "transport",
    "recruit": "recruitment", "recruits": "recruitment", "recruitment": "recruitment",
    "transcribe": "transcription", "transcribes": "transcription",
    "transcription": "transcription", "mrna": "transcription",
    "translate": "translation", "translates": "translation", "translation": "translation",
    "catalyze": "catalysis", "catalyzes": "catalysis", "catalysis": "catalysis",
    "unknown": "unknown", "unclear": "unknown", "putative": "unknown",
    "association": "binding",
}


def _read_resource(name, default):
    path = RES_DIR / name
    if path.exists():
        try:
            data = load_json(path)
            if isinstance(data, dict):
                merged = deep_copy(default)
                for key, value in data.items():
                    if isinstance(value, dict) and isinstance(merged.get(key), dict):
                        merged[key].update(value)
                    else:
                        merged[key] = value
                return merged
        except Exception:
            pass
    return deep_copy(default)


def load_semantics(spec=None):
    sem = _read_resource("arrow_semantics.json", DEFAULT_SEMANTICS)
    if isinstance(spec, dict):
        custom = spec.get("relation_semantics")
        if isinstance(custom, dict):
            for key, value in custom.items():
                if isinstance(value, dict):
                    base = sem["relations"].get(key, {})
                    base = dict(base)
                    base.update(value)
                    sem["relations"][key] = base
    return sem


def load_palette():
    return _read_resource("palette.json", DEFAULT_PALETTE)


def canon_relation(value, semantics=None):
    """Map a free-text relation to the controlled vocabulary; keeps raw text."""
    raw = "" if value is None else str(value).strip()
    if not raw:
        return "unknown", raw
    key = re.sub(r"[\s\-]+", "_", raw.lower())
    key = re.sub(r"[^a-z0-9_]", "", key)
    rels = (semantics or load_semantics())["relations"]
    if key in rels:
        return key, raw
    if key in REL_SYNONYMS:
        return REL_SYNONYMS[key], raw
    # substring fallback: "directly activates" -> activation
    for token, canon in sorted(REL_SYNONYMS.items(), key=lambda kv: -len(kv[0])):
        if token and token in key:
            return canon, raw
    return "unknown", raw


def rel_style(relation, spec=None, semantics=None):
    sem = semantics or load_semantics(spec)
    rels = sem["relations"]
    if relation in rels:
        st = dict(rels[relation])
        st.setdefault("legend_label", relation.replace("_", " ").title())
        st.setdefault("color", "#475569")
        st.setdefault("glyph", "arrow")
        return st
    # custom relation not in vocabulary: deterministic colour, flagged by validation
    palette = ["#0f766e", "#9333ea", "#b45309", "#0369a1", "#be185d", "#4d7c0f"]
    idx = int(hashlib.sha1(relation.encode("utf-8")).hexdigest()[:6], 16) % len(palette)
    return {"glyph": "arrow", "color": palette[idx],
            "legend_label": str(relation).replace("_", " "),
            "dash": "4 3", "badge": None, "custom": True}


def certainty_dash(certainty, relation_style, semantics=None):
    sem = semantics or load_semantics()
    styles = sem.get("certainty_styles", {})
    cert = (certainty or "established").lower()
    if cert in ("proposed", "tentative", "hypothesis", "predicted"):
        return styles.get("proposed", {}).get("dash", "6 4")
    if cert in ("unknown", "unclear", "unspecified"):
        return styles.get("unknown", {}).get("dash", "2 4")
    return relation_style.get("dash")


# ----------------------------------------------------------------------------
# Spec normalisation
# ----------------------------------------------------------------------------

COMPARTMENT_TYPE_HINTS = [
    ("extracellular", ("extracellular", "extracellular_space", "lumen", "secreted", "plasma")),
    ("membrane", ("membrane", "plasma_membrane", "cell_membrane", "bilayer")),
    ("nucleus", ("nucleus", "nuclear", "nucleoplasm")),
    ("organelle", ("mitochond", "er_", "endoplasmic", "golgi", "endosome", "lysosome",
                   "peroxisome", "chloroplast", "organelle", "vesicle")),
    ("cytoplasm", ("cytoplasm", "cytosol", "intracellular", "cell")),
]


def guess_compartment_type(cid, label=""):
    key = (str(cid) + " " + str(label)).lower()
    for typ, hints in COMPARTMENT_TYPE_HINTS:
        if any(h in key for h in hints):
            return typ
    return "cytoplasm"


def _norm_compartment(item, index):
    if isinstance(item, str):
        item = {"id": item, "label": item}
    if not isinstance(item, dict):
        return None
    cid = str(get_any(item, ["id", "key", "name"], "comp%d" % index))
    label = str(get_any(item, ["label", "title", "name"], cid))
    ctype = str(get_any(item, ["type", "kind", "class"], guess_compartment_type(cid, label))).lower()
    if ctype in ("plasma_membrane", "cell_membrane"):
        ctype = "membrane"
    c = {
        "id": cid,
        "label": label,
        "type": ctype,
        "order": get_any(item, ["order", "rank", "z"], index),
        "parent": get_any(item, ["parent", "inside", "host"]),
        "fill": get_any(item, ["fill", "color", "background"]),
        "stroke": get_any(item, ["stroke", "border"]),
        "note": get_any(item, ["note", "description"]),
    }
    for key in ("x", "y", "w", "h", "width", "height", "weight"):
        if item.get(key) is not None:
            c[key] = item[key]
    if c.get("width") and not c.get("w"):
        c["w"] = c.pop("width")
    if c.get("height") and not c.get("h"):
        c["h"] = c.pop("height")
    return c


def _norm_entity(item, index):
    if isinstance(item, str):
        item = {"id": item, "label": item}
    if not isinstance(item, dict):
        return None
    eid = str(get_any(item, ["id", "uid", "key", "node_id"], "") or "")
    label = get_any(item, ["label", "name", "title", "text", "display_name"])
    if not eid:
        eid = slug(label or ("entity%d" % index))
    if label is None:
        label = eid
    etype = str(get_any(item, ["type", "entity_type", "kind", "class", "molecule_type"],
                        "protein")).lower().replace(" ", "_")
    comp = get_any(item, ["compartment", "comp", "region", "space", "location", "localization"])
    if isinstance(comp, dict):
        comp = get_any(comp, ["id", "name", "label"])
    e = {
        "id": slug(eid),
        "label": str(label),
        "type": etype,
        "compartment": str(comp) if comp else None,
        "shape": get_any(item, ["shape", "form"]),
        "transmembrane": bool(get_any(item, ["transmembrane", "tm", "spans_membrane"], False)),
        "aliases": [str(a) for a in as_list(get_any(item, ["aliases", "synonyms", "alt_names"], []))],
        "canonical_id": get_any(item, ["canonical_id", "curie", "accession", "uniprot", "hgnc", "mgi"]),
        "species": get_any(item, ["species", "organism"]),
        "sublabel": get_any(item, ["sublabel", "subtitle", "detail", "description"]),
        "label_style": get_any(item, ["label_style", "font_style"]),
        "evidence": refs_to_list(get_any(item, ["evidence", "source", "sources", "refs",
                                                "citations", "reference", "provenance"], [])),
        "confidence": str(get_any(item, ["confidence", "evidence_strength"], "") or "").lower(),
        "inferred": bool(get_any(item, ["inferred", "inferred_from_text"], False)),
        "note": get_any(item, ["note", "notes", "comment"]),
        "data": get_any(item, ["data", "values", "measurements"], {}) or {},
        "x": get_any(item, ["x", "cx"]),
        "y": get_any(item, ["y", "cy"]),
        "w": get_any(item, ["w", "width"]),
        "h": get_any(item, ["h", "height"]),
    }
    if e["transmembrane"] and not e["compartment"]:
        e["compartment"] = "membrane"
    if isinstance(e["data"], list):
        e["data"] = {"values": e["data"]}
    return e


def _norm_edge(item, index, label_to_id):
    if not isinstance(item, dict):
        return None
    src = get_any(item, ["source", "from", "src", "source_id", "tail", "parent", "cause"])
    tgt = get_any(item, ["target", "to", "dst", "target_id", "head", "child", "effect"])
    if isinstance(src, dict):
        src = get_any(src, ["id", "name", "label"])
    if isinstance(tgt, dict):
        tgt = get_any(tgt, ["id", "name", "label"])

    def resolve(value):
        if value is None:
            return None
        value = str(value)
        if value in label_to_id:
            return label_to_id[value]
        low = value.lower()
        if low in label_to_id:
            return label_to_id[low]
        return slug(value)

    src_id, tgt_id = resolve(src), resolve(tgt)
    if not src_id or not tgt_id:
        return None
    raw_rel = get_any(item, ["relation", "type", "interaction", "effect", "action", "verb",
                             "semantics", "regulates"], "unknown")
    rel, raw = canon_relation(raw_rel)
    effect = str(get_any(item, ["effect", "sign", "polarity"], "")).lower()
    if rel == "unknown" and effect:
        if effect in ("positive", "+", "activation", "activate", "up"):
            rel = "activation"
        elif effect in ("negative", "-", "inhibition", "inhibit", "down"):
            rel = "inhibition"
    eid = str(get_any(item, ["id", "uid", "edge_id"], "e%d" % index))
    e = {
        "id": slug(eid),
        "source": src_id,
        "target": tgt_id,
        "relation": rel,
        "relation_raw": raw,
        "label": get_any(item, ["label", "text", "verb_label"]),
        "certainty": str(get_any(item, ["certainty", "status", "evidence_level", "confidence_level"],
                                 "established")).lower(),
        "confidence": str(get_any(item, ["confidence", "evidence_strength"], "") or "").lower(),
        "evidence": refs_to_list(get_any(item, ["evidence", "source", "sources", "refs",
                                                "citations", "reference", "provenance"], [])),
        "feedback": bool(get_any(item, ["feedback", "loop", "cyclic", "back_edge"], False)),
        "route": get_any(item, ["route", "routing"]),
        "points": item.get("points"),
        "weight": get_any(item, ["weight", "stroke_width", "line_width"]),
        "color": get_any(item, ["color", "stroke"]),
        "inferred": bool(get_any(item, ["inferred", "inferred_from_text"], False)),
        "note": get_any(item, ["note", "notes", "comment"]),
    }
    if e["certainty"] in ("proposed", "putative", "hypothesis", "predicted", "tentative"):
        e["certainty"] = "proposed"
    elif e["certainty"] in ("unknown", "unclear", "unspecified", "na", ""):
        e["certainty"] = "unknown" if e["certainty"] else "established"
    return e


def _norm_encoding(item, index):
    if not isinstance(item, dict):
        return None
    enc = {
        "id": str(get_any(item, ["id"], "enc%d" % index)),
        "channel": str(get_any(item, ["channel", "encode", "encoding", "visual_channel"], "fill")).lower(),
        "maps_to": get_any(item, ["maps_to", "data", "field", "measure", "variable", "metric"]),
        "legend_title": get_any(item, ["legend_title", "title", "label"]),
        "domain": get_any(item, ["domain", "range", "values"]),
        "palette": get_any(item, ["palette", "colors", "color_scale"]),
        "levels": get_any(item, ["levels", "mapping"]),
        "unit": get_any(item, ["unit", "units"], ""),
        "source_table": get_any(item, ["source_table", "table", "source"]),
        "note": get_any(item, ["note", "notes"]),
    }
    if isinstance(enc["levels"], list):
        levels = {}
        for i, value in enumerate(enc["levels"]):
            levels[str(value)] = i
        enc["levels"] = levels
    return enc


def normalize_spec(spec, strict=False):
    """Accept tolerant input and return a canonical, defaulted spec."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    s = deep_copy(spec)
    kind = str(get_any(s, ["kind", "diagram_type", "figure_type", "mode"], "mechanism")).lower()
    kind = {"pathway": "mechanism", "schematic": "mechanism", "network": "mechanism",
            "mechanism_diagram": "mechanism", "chart": "chart", "plot": "chart",
            "bar_chart": "chart", "line_chart": "chart", "scatter": "chart",
            "flow": "flowchart", "process": "flowchart", "flow_chart": "flowchart",
            "decision": "flowchart"}.get(kind, kind)
    if kind not in ("mechanism", "flowchart", "chart"):
        kind = "mechanism"
    s["kind"] = kind

    meta_in = get_any(s, ["meta", "metadata"], {}) or {}
    meta = {
        "title": get_any(meta_in, ["title", "name"], get_any(s, ["title", "name"], "")),
        "subtitle": get_any(meta_in, ["subtitle", "description"], get_any(s, ["subtitle"], "")),
        "case_id": get_any(meta_in, ["case_id", "case"], get_any(s, ["case_id"], "")),
        "figure_id": get_any(meta_in, ["figure_id", "figure"], get_any(s, ["figure_id"], "")),
        "sources": get_any(meta_in, ["sources", "source_list"], []),
        "source_refs": refs_to_list(get_any(meta_in, ["source_refs", "refs", "citations"], [])),
        "require_evidence": bool(get_any(meta_in, ["require_evidence"], True)),
        "edge_labels": bool(get_any(meta_in, ["edge_labels", "show_relation_labels"], True)),
        "show_legend": bool(get_any(meta_in, ["show_legend"], True)),
        "notes": get_any(meta_in, ["notes", "note", "caption"], ""),
    }
    s["meta"] = meta

    cv_in = get_any(s, ["canvas", "layout"], {}) or {}
    default_w, default_h = (1200, 700) if kind == "chart" else (1400, 900)
    s["canvas"] = {
        "width": int(float(get_any(cv_in, ["width", "w"], default_w))),
        "height": get_any(cv_in, ["height", "h"]),
        "margin": float(get_any(cv_in, ["margin"], 36)),
        "background": get_any(cv_in, ["background", "bg"], "#ffffff"),
        "dpi": int(float(get_any(cv_in, ["dpi"], 300))),
    }
    if s["canvas"]["height"] is not None:
        s["canvas"]["height"] = int(float(s["canvas"]["height"]))

    s.setdefault("theme", {})
    s["theme"] = {
        "font_family": get_any(s["theme"], ["font_family", "font"], "DejaVu Sans"),
        "font_fallback": get_any(s["theme"], ["font_fallback"], "Arial, Helvetica, Liberation Sans, Noto Sans, sans-serif"),
        "title_size": float(get_any(s["theme"], ["title_size"], 19)),
        "label_size": float(get_any(s["theme"], ["label_size"], 12)),
        "small_size": float(get_any(s["theme"], ["small_size"], 9.5)),
        "edge_width": float(get_any(s["theme"], ["edge_width"], 1.8)),
        "text_color": get_any(s["theme"], ["text_color"], "#111827"),
        "muted_color": get_any(s["theme"], ["muted_color"], "#475569"),
    }

    # entities
    raw_entities = get_any(s, ["entities", "nodes", "boxes", "elements", "components"], [])
    if isinstance(raw_entities, dict):
        raw_entities = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "label": v}
                        for k, v in raw_entities.items()]
    entities = []
    seen_ids = set()
    for i, item in enumerate(raw_entities or []):
        e = _norm_entity(item, i)
        if not e:
            continue
        base = e["id"]
        n = 2
        while e["id"] in seen_ids:
            e["id"] = "%s_%d" % (base, n)
            n += 1
        seen_ids.add(e["id"])
        entities.append(e)
    s["entities"] = entities

    # compartments
    raw_comps = get_any(s, ["compartments", "regions", "spaces", "zones"], [])
    if isinstance(raw_comps, dict):
        raw_comps = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "label": v}
                     for k, v in raw_comps.items()]
    comps = []
    for i, item in enumerate(raw_comps or []):
        c = _norm_compartment(item, i)
        if c:
            comps.append(c)
    comp_ids = {c["id"] for c in comps}

    # infer missing compartments from entities, preserving first-appearance order
    for e in entities:
        cid = e.get("compartment")
        if not cid and kind == "mechanism":
            e["compartment"] = "cytosol"
            cid = e["compartment"]
        if kind == "mechanism" and cid and cid not in comp_ids:
            comps.append({
                "id": cid, "label": cid.replace("_", " ").replace("-", " ").title(),
                "type": guess_compartment_type(cid), "order": len(comps),
                "parent": None, "fill": None, "stroke": None, "note": None,
            })
            comp_ids.add(cid)
    if kind == "mechanism" and not comps:
        comps = [{"id": "cell", "label": "Cell", "type": "cell", "order": 0,
                  "parent": None, "fill": None, "stroke": None, "note": None}]
    comps.sort(key=lambda c: (float(c.get("order", 0)), c["id"]))
    for i, c in enumerate(comps):
        c["order"] = i
        if not c.get("type"):
            c["type"] = guess_compartment_type(c["id"], c.get("label", ""))
        if c["type"] == "membrane" and not any(e.get("compartment") == c["id"] for e in entities):
            for e in entities:
                if e.get("transmembrane"):
                    e["compartment"] = c["id"]
    s["compartments"] = comps
    if not s["entities"] and kind != "chart":
        pass  # validation will flag empty figure honestly

    # edges
    label_to_id = {}
    for e in s["entities"]:
        label_to_id[e["id"]] = e["id"]
        label_to_id[e["label"]] = e["id"]
        label_to_id[e["label"].lower()] = e["id"]
        for alias in e.get("aliases", []):
            label_to_id.setdefault(alias, e["id"])
            label_to_id.setdefault(alias.lower(), e["id"])
    raw_edges = get_any(s, ["edges", "links", "relations", "connections", "interactions", "arrows"], [])
    if isinstance(raw_edges, dict):
        raw_edges = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "source": k.split("->")[0],
                                                                "target": k.split("->")[1]}
                     for k, v in raw_edges.items()]
    edges = []
    seen_edges = set()
    for i, item in enumerate(raw_edges or []):
        e = _norm_edge(item, i, label_to_id)
        if not e:
            continue
        base = e["id"]
        n = 2
        while e["id"] in seen_edges:
            e["id"] = "%s_%d" % (base, n)
            n += 1
        seen_edges.add(e["id"])
        edges.append(e)
    s["edges"] = edges

    # encodings / legend / annotations / chart
    s["encodings"] = [x for x in (_norm_encoding(i, n) for n, i in enumerate(
        get_any(s, ["encodings", "data_encodings", "mappings"], []) or [])) if x]
    legend_in = get_any(s, ["legend"], {}) or {}
    if isinstance(legend_in, str):
        legend_in = {"position": legend_in}
    s["legend"] = {
        "mode": get_any(legend_in, ["mode"], "auto"),
        "position": get_any(legend_in, ["position"], "bottom"),
        "title": get_any(legend_in, ["title"], "Legend"),
        "items": get_any(legend_in, ["items"], []),
        "note": get_any(legend_in, ["note"], ""),
    }
    s["annotations"] = get_any(s, ["annotations", "callouts", "notes"], []) or []

    # chart config / inline data
    chart_in = get_any(s, ["chart", "plot"], {}) or {}
    data = get_any(s, ["data", "rows", "table"], None)
    if data is None:
        tables = get_any(s, ["data_tables", "tables"], [])
        if isinstance(tables, list) and tables and isinstance(tables[0], dict):
            data = get_any(tables[0], ["rows", "data", "values"])
    if isinstance(data, dict) and isinstance(data.get("rows"), list):
        data = data["rows"]
    s["data"] = data if isinstance(data, list) else []
    s["chart"] = {
        "type": str(get_any(chart_in, ["type", "chart_type", "mark"], "bar")).lower(),
        "x": get_any(chart_in, ["x", "x_field", "category", "categories"]),
        "y": get_any(chart_in, ["y", "y_field", "value", "values"]),
        "group": get_any(chart_in, ["group", "series", "color", "fill"]),
        "error": get_any(chart_in, ["error", "error_field", "err", "sd", "sem"]),
        "size": get_any(chart_in, ["size", "size_field", "bubble"]),
        "xlabel": get_any(chart_in, ["xlabel", "x_label", "x_title"]),
        "ylabel": get_any(chart_in, ["ylabel", "y_label", "y_title"]),
        "xscale": get_any(chart_in, ["xscale", "x_scale"], "linear"),
        "yscale": get_any(chart_in, ["yscale", "y_scale"], "linear"),
        "show_values": bool(get_any(chart_in, ["show_values", "value_labels"], False)),
        "show_legend": bool(get_any(chart_in, ["show_legend", "legend"], True)),
        "zero_line": bool(get_any(chart_in, ["zero_line"], True)),
        "significance": get_any(chart_in, ["significance", "brackets", "comparisons"], []),
        "bar_gap": float(get_any(chart_in, ["bar_gap"], 0.18)),
        "dot": bool(get_any(chart_in, ["dot", "lollipop"], False)),
        "annotations": get_any(chart_in, ["annotations", "notes"], []),
        "source_note": get_any(chart_in, ["source_note", "source", "data_source"], ""),
    }
    s["uncertainty"] = get_any(s, ["uncertainty", "uncertainties", "open_questions"], []) or []
    s.setdefault("provenance", {})
    if not isinstance(s["provenance"], dict):
        s["provenance"] = {"note": str(s["provenance"])}
    s["schema_version"] = SCHEMA_VERSION
    return s


def spec_uses_membrane(spec):
    for e in spec.get("entities", []):
        if e.get("transmembrane"):
            return True
        comp = next((c for c in spec.get("compartments", []) if c["id"] == e.get("compartment")), None)
        if comp and comp.get("type") == "membrane":
            return True
    return False


# ----------------------------------------------------------------------------
# Topological rank
# ----------------------------------------------------------------------------

def compute_ranks(entities, edges):
    ids = [e["id"] for e in entities]
    idset = set(ids)
    rank = {i: 0 for i in ids}
    directional = [e for e in edges
                   if e.get("relation") not in ("binding", "unknown")
                   and not e.get("feedback")
                   and e.get("source") in idset and e.get("target") in idset]
    for _ in range(len(ids) + 1):
        changed = False
        for e in directional:
            want = rank[e["source"]] + 1
            if rank[e["target"]] < want:
                rank[e["target"]] = want
                changed = True
        if not changed:
            break
    vals = sorted(set(rank.values()))
    compress = {v: i for i, v in enumerate(vals)}
    return {k: compress[v] for k, v in rank.items()}


# ----------------------------------------------------------------------------
# Layout
# ----------------------------------------------------------------------------

def resolve_fill_encoding(spec, palette=None):
    """Return (encoding, {entity_id: value}) for the first fill/colour data mapping."""
    pal = palette or load_palette()
    for enc in spec.get("encodings", []) or []:
        channel = str(enc.get("channel", "")).lower()
        if channel not in ("fill", "color", "colour", "node_fill"):
            continue
        field = enc.get("maps_to")
        if not field:
            continue
        values = {}
        for e in spec.get("entities", []):
            raw = (e.get("data") or {}).get(field)
            if raw is None:
                continue
            try:
                values[e["id"]] = float(raw)
            except (TypeError, ValueError):
                levels = enc.get("levels") or {}
                if isinstance(levels, dict) and str(raw) in levels:
                    try:
                        values[e["id"]] = float(levels[str(raw)])
                    except (TypeError, ValueError):
                        values[e["id"]] = float(list(levels.keys()).index(str(raw)))
        if values:
            return enc, values
    return None, {}


def encoding_colors(enc, palette=None):
    pal = palette or load_palette()
    colors = enc.get("palette")
    if isinstance(colors, list) and colors:
        return colors
    domain = enc.get("domain") or []
    if domain and len(domain) >= 2:
        try:
            if float(domain[0]) < 0 < float(domain[-1]):
                return pal["diverging"]
        except (TypeError, ValueError):
            pass
    return pal["sequential"]


def encoding_value_color(enc, value, values, palette=None):
    """Map a numeric value to a palette colour using bins (or levels)."""
    colors = encoding_colors(enc, palette)
    domain = enc.get("domain")
    if not domain or len(domain) < 2:
        domain = [min(values.values()), max(values.values())] if values else [0, 1]
    try:
        lo, hi = float(domain[0]), float(domain[-1])
    except (TypeError, ValueError):
        return colors[len(colors) // 2]
    if hi == lo:
        return colors[len(colors) // 2]
    t = max(0.0, min(1.0, (float(value) - lo) / (hi - lo)))
    idx = int(round(t * (len(colors) - 1)))
    return colors[max(0, min(len(colors) - 1, idx))]


def build_legend_items(spec, semantics=None):
    items = []
    seen_rel = []
    for edge in spec.get("edges", []):
        if edge["relation"] not in seen_rel:
            seen_rel.append(edge["relation"])
    for rel in seen_rel:
        st = rel_style(rel, spec, semantics)
        items.append({"kind": "relation", "key": rel, "label": st.get("legend_label", rel),
                      "color": st.get("color"), "glyph": st.get("glyph"),
                      "dash": st.get("dash"), "badge": st.get("badge")})
    for enc in spec.get("encodings", []):
        items.append({"kind": "encoding", "enc": enc})
    types_used = []
    for e in spec.get("entities", []):
        t = e.get("type", "protein")
        if t not in types_used:
            types_used.append(t)
    if 1 < len(types_used) <= 8:
        for t in types_used:
            items.append({"kind": "type", "key": t, "label": t.replace("_", " ").title()})
    comps = spec.get("compartments", [])
    for comp in comps:
        items.append({"kind": "compartment", "key": comp["id"], "label": comp["label"],
                      "type": comp.get("type")})
    for item in (spec.get("legend", {}) or {}).get("items", []) or []:
        if isinstance(item, dict):
            items.append(dict(item, kind=item.get("kind", "custom")))
        elif isinstance(item, str):
            items.append({"kind": "custom", "label": item})
    return items


def estimate_legend_height(items, width, margin, item_w=196):
    if not items:
        return 0
    usable = max(120, width - 2 * margin - 28)
    per_row = max(1, int(usable // item_w))
    rows = math.ceil(len(items) / per_row)
    return 30 + rows * 24 + 26


def flowchart_layout(spec, semantics=None, palette=None):
    cv = spec["canvas"]
    W = float(cv["width"])
    margin = float(cv["margin"])
    meta = spec["meta"]
    title_h = 74 if meta.get("title") else 14
    legend_h = estimate_legend_height(build_legend_items(spec, semantics), W, margin) \
        if meta.get("show_legend", True) else 0
    ranks = compute_ranks(spec["entities"], spec["edges"])
    layers = {}
    for e in spec["entities"]:
        layers.setdefault(ranks.get(e["id"], 0), []).append(e)
    top = margin + title_h + 6
    layer_h = 104.0
    node_h = 54.0
    for rank in sorted(layers):
        group = sorted(layers[rank], key=lambda e: e.get("label", "").lower())
        n = len(group)
        usable = W - 2 * margin - 44
        slot = usable / max(1, n)
        for i, e in enumerate(group):
            shape = (e.get("shape") or "").lower()
            is_decision = shape in ("diamond", "decision") or e.get("type") == "decision"
            w = float(e.get("w") or (156.0 if is_decision else min(210.0, max(120.0, slot - 28))))
            h = float(e.get("h") or (84.0 if is_decision else node_h))
            x = float(e.get("x") if e.get("x") is not None else
                      margin + 22 + i * slot + (slot - w) / 2)
            cy = top + rank * layer_h + layer_h / 2
            y = float(e.get("y") if e.get("y") is not None else cy - h / 2)
            e["_rect"] = {"x": x, "y": y, "w": w, "h": h}
    bottoms = [e["_rect"]["y"] + e["_rect"]["h"] for e in spec["entities"] if e.get("_rect")]
    content_bottom = max(bottoms or [top])
    needed = int(content_bottom + 18 + legend_h + 34 + margin)
    cv["height"] = int(max(float(cv.get("height") or 0), needed))
    return spec


def assign_layout(spec, semantics=None, palette=None):
    """Compute compartment and entity geometry in-place; returns the spec."""
    if spec["kind"] == "chart":
        return spec
    sem = semantics or load_semantics(spec)
    pal = palette or load_palette()
    if spec["kind"] == "flowchart":
        return flowchart_layout(spec, sem, pal)
    cv = spec["canvas"]
    W = float(cv["width"])
    margin = float(cv["margin"])
    meta = spec["meta"]
    title_h = 74 if meta.get("title") else 14
    legend_items = build_legend_items(spec, sem)
    legend_h = estimate_legend_height(legend_items, W, margin) if meta.get("show_legend", True) else 0
    footer_h = 34
    top = margin + title_h

    comps = spec["compartments"]
    ents_by_comp = {}
    for e in spec["entities"]:
        ents_by_comp.setdefault(e.get("compartment"), []).append(e)
    ranks = compute_ranks(spec["entities"], spec["edges"])

    inner = 20.0
    card_h_default = 46.0

    def per_row_for(width_avail):
        return max(1, int((width_avail - 2 * inner + 24) // 174))

    def base_band_height(comp):
        if comp.get("height") or comp.get("h"):
            return float(comp.get("height") or comp.get("h"))
        if comp.get("type") == "membrane":
            return 56.0
        n = len(ents_by_comp.get(comp["id"], []))
        width_avail = W - 2 * margin - 2 * inner
        if comp.get("parent"):
            width_avail *= 0.34
        elif any(c2.get("parent") == comp["id"] for c2 in comps):
            width_avail *= 0.62
        rows = max(1, math.ceil(n / per_row_for(width_avail))) if n else 1
        h = 32 + rows * (card_h_default + 18) + 10
        return max(104.0, h)

    comp_by_id = {c["id"]: c for c in comps}
    nested = [c for c in comps if c.get("parent") in comp_by_id]
    roots = [c for c in comps if c.get("parent") not in comp_by_id]

    heights = {}
    for comp in roots:
        heights[comp["id"]] = base_band_height(comp)
    for comp in nested:
        heights[comp["id"]] = base_band_height(comp)
    # parents must contain children
    for comp in sorted(nested, key=lambda c: comps.index(c)):
        parent = comp_by_id[comp["parent"]]
        if parent["id"] in heights:
            heights[parent["id"]] = max(heights[parent["id"]], heights[comp["id"]] + 24)

    y = top
    rects = {}
    for comp in sorted(roots, key=lambda c: (float(c.get("order", 0)), c["id"])):
        h = heights[comp["id"]]
        if comp.get("y") is not None:
            y = float(comp["y"])
        x = float(comp.get("x", margin))
        w = float(comp.get("w") or (W - 2 * margin))
        if comp.get("height") or comp.get("h"):
            h = float(comp.get("height") or comp.get("h"))
        rect = {"x": x, "y": y, "w": w, "h": h}
        comp["_rect"] = rect
        rects[comp["id"]] = rect
        y += h + 14

    # nested compartments inside their parent
    for comp in nested:
        parent = comp_by_id[comp["parent"]]
        pr = rects.get(parent["id"])
        if not pr:
            continue
        cw = float(comp.get("w") or max(300.0, 0.34 * pr["w"]))
        ch = float(comp.get("height") or comp.get("h") or heights.get(comp["id"], 120))
        ch = min(ch, pr["h"] - 24) if pr["h"] > ch + 24 else max(80.0, pr["h"] - 24)
        cx = float(comp.get("x", pr["x"] + pr["w"] - cw - 14))
        cy = float(comp.get("y", pr["y"] + 12))
        rect = {"x": cx, "y": cy, "w": cw, "h": ch}
        comp["_rect"] = rect
        rects[comp["id"]] = rect

    # vertical bias: entities fed from higher compartments or earlier ranks sit on top
    comp_order = {c["id"]: float(c.get("order", 0)) for c in comps}
    ent_by_id = {e["id"]: e for e in spec["entities"]}
    bias = {}
    for edge in spec["edges"]:
        if edge.get("feedback"):
            continue
        src = ent_by_id.get(edge["source"])
        tgt = ent_by_id.get(edge["target"])
        if not src or not tgt:
            continue
        b = 0
        if comp_order.get(src.get("compartment"), 0) < comp_order.get(tgt.get("compartment"), 0):
            b = 2
        elif ranks.get(src["id"], 0) < ranks.get(tgt["id"], 0):
            b = 1
        bias[tgt["id"]] = bias.get(tgt["id"], 0) + b

    # place entities
    for comp in comps:
        rect = rects.get(comp["id"])
        if not rect:
            continue
        place_entities(spec, comp, rect, ents_by_comp.get(comp["id"], []), ranks, pal, bias)

    content_bottom = max([r["y"] + r["h"] for r in rects.values()] or [top])
    for e in spec["entities"]:
        if e.get("_rect"):
            content_bottom = max(content_bottom, e["_rect"]["y"] + e["_rect"]["h"])
    for a in spec.get("annotations", []) or []:
        if isinstance(a, dict) and a.get("y") is not None:
            content_bottom = max(content_bottom, float(a["y"]) + float(a.get("h", 20)))
    needed_h = int(content_bottom + 18 + legend_h + footer_h + margin)
    cv["height"] = int(max(float(cv.get("height") or 0), needed_h))
    return spec


def _columnise(entities, ranks, max_cols, max_rows):
    cols = {}
    for e in entities:
        cols.setdefault(ranks.get(e["id"], 0), []).append(e)
    ordered = [cols[k] for k in sorted(cols)]
    for col in ordered:
        col.sort(key=lambda e: e.get("label", "").lower())
    # merge smallest adjacent columns until width fits
    while len(ordered) > max_cols and len(ordered) > 1:
        sizes = [len(c) for c in ordered]
        best = min(range(len(ordered) - 1), key=lambda i: sizes[i] + sizes[i + 1])
        ordered[best] = ordered[best] + ordered[best + 1]
        ordered.pop(best + 1)
    # split columns that exceed the vertical capacity
    split = []
    for col in ordered:
        if len(col) <= max_rows:
            split.append(col)
        else:
            for i in range(0, len(col), max_rows):
                split.append(col[i:i + max_rows])
    while len(split) > max_cols and len(split) > 1:
        sizes = [len(c) for c in split]
        best = min(range(len(split) - 1), key=lambda i: sizes[i] + sizes[i + 1])
        split[best] = split[best] + split[best + 1]
        split.pop(best + 1)
    return split


def place_entities(spec, comp, rect, entities, ranks, palette, bias=None):
    if not entities:
        return
    theme = spec["theme"]
    card_w = 152.0
    pad = 18.0
    gap_x, gap_y = 20.0, 14.0
    is_membrane = comp.get("type") == "membrane"

    # available rectangle excludes nested children drawn on the right
    avail = {"x": rect["x"] + pad, "y": rect["y"] + pad,
             "w": rect["w"] - 2 * pad, "h": rect["h"] - 2 * pad}
    for other in spec["compartments"]:
        if other.get("parent") == comp["id"] and other.get("_rect"):
            child = other["_rect"]
            right_limit = child["x"] - 12
            if right_limit > avail["x"] + 160:
                avail["w"] = max(160.0, right_limit - avail["x"])

    explicit = [e for e in entities if e.get("x") is not None and e.get("y") is not None]
    auto = [e for e in entities if e not in explicit]

    for e in explicit:
        w = float(e.get("w") or card_w)
        h = float(e.get("h") or (card_h_default_for(e)))
        e["_rect"] = {"x": float(e["x"]), "y": float(e["y"]), "w": w, "h": h}

    if not auto:
        return

    if is_membrane:
        n = len(auto)
        total_w = avail["w"]
        slot = total_w / max(1, n)
        card_w = min(card_w, max(96.0, slot - 16))
        for i, e in enumerate(auto):
            h = card_h_default_for(e)
            x = avail["x"] + slot * i + (slot - card_w) / 2
            y = rect["y"] + (rect["h"] - h) / 2
            e["_rect"] = {"x": x, "y": y, "w": card_w, "h": h}
        return

    max_rows = max(1, int((avail["h"] + gap_y) // (46.0 + gap_y)))
    max_cols = max(1, int((avail["w"] + gap_x) // (100.0 + gap_x)))
    cols = _columnise(auto, ranks, max_cols, max_rows)
    if bias:
        for col in cols:
            col.sort(key=lambda e: (-bias.get(e["id"], 0), e.get("label", "").lower()))
    ncols = max(1, len(cols))
    col_w = (avail["w"] - gap_x * (ncols - 1)) / ncols
    cw = min(card_w, max(88.0, col_w - 8))
    for ci, col in enumerate(cols):
        cx = avail["x"] + ci * (col_w + gap_x) + (col_w - cw) / 2
        n = len(col)
        for j, e in enumerate(col):
            h = card_h_default_for(e)
            if n == 1:
                cy = avail["y"] + (avail["h"] - h) / 2
            else:
                cy = avail["y"] + j * (avail["h"] - h) / (n - 1)
            e["_rect"] = {"x": cx, "y": cy, "w": cw, "h": h}


def card_h_default_for(entity):
    if entity.get("sublabel"):
        return 54.0
    return 46.0


# ----------------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------------

def _which(cmd):
    return shutil.which(cmd)


def tool_report():
    modules = {}
    for name in ("cairosvg", "PIL", "pypdf", "PyPDF2", "pdfminer", "openpyxl", "fitz"):
        try:
            __import__(name)
            modules[name] = True
        except Exception:
            modules[name] = False
    commands = {}
    for cmd in ("pdftotext", "pdfinfo", "tesseract", "rsvg-convert", "inkscape",
                "convert", "magick", "chromium", "chromium-browser", "google-chrome",
                "soffice", "libreoffice", "fc-list"):
        commands[cmd] = _which(cmd)
    fonts = []
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=15)
        families = set()
        for line in out.stdout.splitlines():
            for fam in line.split(","):
                fam = fam.strip()
                if fam:
                    families.add(fam)
        wanted = ["DejaVu Sans", "Liberation Sans", "Arial", "Helvetica", "Noto Sans",
                  "Ubuntu", "Nimbus Sans", "FreeSans"]
        fonts = [f for f in wanted if any(f.lower() in x.lower() for x in families)]
        font_count = len(families)
    except Exception:
        font_count = 0
    return {"python": sys.version.split()[0], "modules": modules, "commands": commands,
            "fonts_available": fonts, "font_family_count": font_count}


def pick_font(candidates):
    report = tool_report()
    available = [f.lower() for f in report.get("fonts_available", [])]
    for cand in candidates:
        if any(cand.lower() in a for a in available):
            return cand
    return None


def export_svg(svg_path, out_dir=None, formats=("png", "pdf"), dpi=300, width=None, height=None):
    """Convert an SVG to PNG/PDF using the best available tool.

    Returns a dict of results per format with honest status and the converter used.
    """
    svg_path = Path(svg_path)
    out_dir = Path(out_dir or svg_path.parent)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    stem = svg_path.stem
    py = sys.executable or "python3"

    def try_cairosvg(fmt, dest):
        try:
            import cairosvg  # noqa
        except Exception:
            return None
        if fmt == "png":
            scale = float(dpi) / 96.0
            cairosvg.svg2png(url=str(svg_path), write_to=str(dest), scale=scale)
        else:
            cairosvg.svg2pdf(url=str(svg_path), write_to=str(dest))
        return "cairosvg"

    def try_cli(fmt, dest):
        if fmt == "png":
            chain = []
            if _which("rsvg-convert"):
                chain.append(([_which("rsvg-convert"), "-d", str(dpi), "-p", str(dpi),
                               "-o", str(dest), str(svg_path)], "rsvg-convert"))
            if _which("inkscape"):
                chain.append(([_which("inkscape"), str(svg_path), "--export-type=png",
                               "--export-dpi=%s" % dpi, "--export-filename=%s" % dest], "inkscape"))
            if _which("magick") or _which("convert"):
                exe = _which("magick") or _which("convert")
                chain.append(([exe, "-density", str(dpi), str(svg_path), str(dest)], exe))
            for cmd in chain:
                try:
                    subprocess.run(cmd[0], check=True, capture_output=True, timeout=120)
                    if dest.exists() and dest.stat().st_size > 0:
                        return cmd[1]
                except Exception:
                    continue
        else:
            chain = []
            if _which("rsvg-convert"):
                chain.append(([_which("rsvg-convert"), "-f", "pdf", "-o", str(dest), str(svg_path)],
                              "rsvg-convert"))
            if _which("inkscape"):
                chain.append(([_which("inkscape"), str(svg_path), "--export-type=pdf",
                               "--export-filename=%s" % dest], "inkscape"))
            if _which("chromium") or _which("chromium-browser") or _which("google-chrome"):
                exe = _which("chromium") or _which("chromium-browser") or _which("google-chrome")
                chain.append(([exe, "--headless", "--disable-gpu", "--no-sandbox",
                               "--print-to-pdf=%s" % dest, "file://" + str(svg_path.resolve())],
                              "chromium"))
            for cmd in chain:
                try:
                    subprocess.run(cmd[0], check=True, capture_output=True, timeout=120)
                    if dest.exists() and dest.stat().st_size > 0:
                        return cmd[1]
                except Exception:
                    continue
        return None

    for fmt in formats:
        dest = out_dir / (stem + "." + fmt)
        converter = None
        try:
            converter = try_cairosvg(fmt, dest)
        except Exception as exc:
            results[fmt] = {"status": "failed", "path": str(dest), "error": str(exc)}
            continue
        if not converter:
            converter = try_cli(fmt, dest)
        if converter and dest.exists() and dest.stat().st_size > 0:
            info = {"status": "success", "path": str(dest), "converter": converter,
                    "bytes": dest.stat().st_size, "sha256": sha256_file(dest)}
            if fmt == "png":
                info.update(png_info(dest, dpi))
            elif fmt == "pdf":
                info.update(pdf_info(dest))
            results[fmt] = info
        else:
            results[fmt] = {"status": "failed", "path": str(dest),
                            "error": "no SVG->%s converter available or conversion produced no file" % fmt}
    return results


def png_info(path, expected_dpi=None):
    info = {}
    try:
        from PIL import Image
        with Image.open(path) as img:
            w, h = img.size
            info.update({"width_px": w, "height_px": h, "mode": img.mode})
            dpi = img.info.get("dpi")
            if dpi:
                info["dpi"] = [round(float(dpi[0]), 1), round(float(dpi[1]), 1)]
            elif expected_dpi:
                info["dpi"] = [expected_dpi, expected_dpi]
                info["dpi_note"] = "inferred from requested render scale; not stored in PNG metadata"
    except Exception:
        try:
            with open(path, "rb") as fh:
                head = fh.read(33)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w = int.from_bytes(head[16:20], "big")
                h = int.from_bytes(head[20:24], "big")
                info.update({"width_px": w, "height_px": h})
        except Exception:
            pass
    return info


def pdf_info(path):
    info = {}
    try:
        data = Path(path).read_bytes()
        if not data.startswith(b"%PDF"):
            info["error"] = "missing %PDF header"
            return info
        text = data[:2_000_000].decode("latin-1", "ignore")
        m = re.search(r"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\]", text)
        if m:
            w = float(m.group(3)) - float(m.group(1))
            h = float(m.group(4)) - float(m.group(2))
            info.update({"page_width_pt": round(w, 2), "page_height_pt": round(h, 2),
                         "page_width_mm": round(w * 25.4 / 72, 1),
                         "page_height_mm": round(h * 25.4 / 72, 1)})
        info["pages"] = len(re.findall(rb"/Type\s*/Page[^s]", data))
        info["pdf_version"] = data[1:8].decode("latin-1", "ignore") if len(data) > 8 else ""
    except Exception as exc:
        info["error"] = str(exc)
    return info
