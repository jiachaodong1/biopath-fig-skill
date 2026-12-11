#!/usr/bin/env python3
"""Build a curated figure plan from case.json + workorder + extracted sources.

The plan is the semantic source of truth (entities, relations, compartments,
charts, edit operations).  This builder is deliberately conservative: it uses
declared figure/workorder structure first, then mines the actual source spans,
and it records every element's provenance and every assumption.

Usage:
  plan_builder.py --case /input/case.json --sources work/sources.json \
                  --out work/plan.json [--workorder PATH] [--task task.md]
  plan_builder.py --plan work/plan.json --spec-out work/figure_spec.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (ensure_dir, find_key_paths, guess_material_paths, norm_text,
                    read_json, write_json, now_utc_iso, safe_float, slug)
from relation_audit import audit_relation, find_mentions, label_variants

# ---------------------------------------------------------------------------
# relation vocabulary
# ---------------------------------------------------------------------------
CANON = {
    "activation": "activation", "activate": "activation", "activates": "activation",
    "activated": "activation", "promote": "activation", "promotes": "activation",
    "promotion": "activation", "induce": "activation", "induces": "activation",
    "induction": "activation", "upregulate": "activation", "upregulation": "activation",
    "enhance": "activation", "enhances": "activation", "stimulate": "activation",
    "stimulates": "activation", "increase": "activation", "increases": "activation",
    "drive": "activation", "drives": "activation", "trigger": "activation",
    "initiate": "activation", "facilitate": "activation", "required": "activation",
    "necessary": "activation", "regulate": "regulation", "regulates": "regulation",
    "regulation": "regulation", "modulate": "regulation", "modulates": "regulation",
    "control": "regulation", "controls": "regulation",
    "inhibition": "inhibition", "inhibit": "inhibition", "inhibits": "inhibition",
    "inhibited": "inhibition", "repress": "inhibition", "represses": "inhibition",
    "suppress": "inhibition", "suppresses": "inhibition", "block": "inhibition",
    "blocks": "inhibition", "attenuate": "inhibition", "attenuates": "inhibition",
    "reduce": "inhibition", "reduces": "inhibition", "decrease": "inhibition",
    "decreases": "inhibition", "prevent": "inhibition", "prevents": "inhibition",
    "impair": "inhibition", "impairs": "inhibition", "antagonize": "inhibition",
    "antagonizes": "inhibition",
    "binding": "binding", "bind": "binding", "binds": "binding", "bound": "binding",
    "interact": "binding", "interacts": "binding", "interaction": "binding",
    "associate": "binding", "associates": "binding", "association": "binding",
    "complex": "binding", "dimerize": "binding", "dimerizes": "binding",
    "phosphorylation": "phosphorylation", "phosphorylate": "phosphorylation",
    "phosphorylates": "phosphorylation", "phosphorylated": "phosphorylation",
    "ubiquitination": "ubiquitination", "ubiquitinate": "ubiquitination",
    "ubiquitinates": "ubiquitination", "ubiquitinated": "ubiquitination",
    "acetylation": "acetylation", "acetylate": "acetylation", "acetylates": "acetylation",
    "methylation": "methylation", "methylate": "methylation", "methylates": "methylation",
    "cleavage": "cleavage", "cleave": "cleavage", "cleaves": "cleavage",
    "transport": "transport", "transports": "transport", "transported": "transport",
    "translocate": "transport", "translocates": "transport", "translocation": "transport",
    "shuttle": "transport", "shuttles": "transport", "move": "transport",
    "moves": "transport", "enter": "transport", "enters": "transport",
    "export": "transport", "exports": "transport", "import": "transport",
    "imports": "transport", "secretion": "secretion", "secrete": "secretion",
    "secretes": "secretion", "secreted": "secretion", "release": "secretion",
    "releases": "secretion",
    "transcription": "transcription", "transcribes": "transcription",
    "transcribed": "transcription", "translation": "translation",
    "translates": "translation", "translated": "translation",
    "flow": "flow", "conversion": "conversion", "converts": "conversion",
    "catalysis": "catalysis", "catalyzes": "catalysis", "catalyze": "catalysis",
    "association_": "association",
}
FAMILY_BY_KIND = {
    "activation": "activation", "inhibition": "inhibition", "regulation": "regulation",
    "binding": "binding", "association": "binding",
    "phosphorylation": "modification", "ubiquitination": "modification",
    "acetylation": "modification", "methylation": "modification",
    "cleavage": "modification", "transport": "transport", "secretion": "transport",
    "transcription": "expression", "translation": "expression",
    "conversion": "flow", "catalysis": "flow", "flow": "flow",
}
SIGN = {"activation": 1, "inhibition": -1, "regulation": 0, "binding": 0,
        "association": 0, "phosphorylation": 1, "ubiquitination": -1,
        "acetylation": 0, "methylation": 0, "cleavage": 0, "transport": 1,
        "secretion": 1, "transcription": 1, "translation": 1, "conversion": 1,
        "catalysis": 1, "flow": 1}

ROLE_DEFAULT = "protein"

COMPARTMENT_ORDER = ["extracellular", "plasma membrane", "cytoplasm", "nucleus",
                     "mitochondrion", "endoplasmic reticulum", "golgi",
                     "endosome", "lysosome", "other"]
COMPARTMENT_LABEL = {
    "extracellular": "Extracellular space", "plasma membrane": "Plasma membrane",
    "cytoplasm": "Cytoplasm", "nucleus": "Nucleus",
    "mitochondrion": "Mitochondrion", "endoplasmic reticulum": "Endoplasmic reticulum",
    "golgi": "Golgi apparatus", "endosome": "Endosome", "lysosome": "Lysosome",
    "other": "Other",
}
COMPARTMENT_CUES = [
    ("plasma membrane", r"plasma membrane|cell membrane|membrane[- ]bound|transmembrane|surface receptor|at the membrane"),
    ("extracellular", r"extracellular|secreted|circulating|plasma\b|lumen|outside the cell|into the medium"),
    ("nucleus", r"nucle(?:us|ar|i)\b|nuclear|chromatin|promoter|transcription factor"),
    ("cytoplasm", r"cytoplasm|cytosol|cytosolic|intracellular"),
    ("mitochondrion", r"mitochondri"),
    ("endoplasmic reticulum", r"endoplasmic reticulum|\bER\b"),
    ("golgi", r"golgi"),
    ("endosome", r"endosom"),
    ("lysosome", r"lysosom"),
]

# common protein families / symbols (used for typing, never for invention)
PROTEIN_HINT = re.compile(
    r"\b(?:SMAD\d?|MAPK|ERK|JNK|p38|AKT|PKB|PI3K|RAS|RAF|MEK|ERK|TGF-?[βb]|BMP|WNT|"
    r"GSK3|NF-?[κk]B|STAT\d?|JAK\d?|EGFR|HER2|RTK|GPCR|TNF-?[αa]|IL-?\d+|IFN-?[γg]|"
    r"VEGF|FGF|EGF|PDGF|IGF|COL\d+A\d*|FN1|ACTA2|MMP\d+|TIMP\d?|SMURF\d?|"
    r"caspase-?\d*|BCL-?2|BAX|TP53|p53|MYC|KRAS|NRAS|BRAF|PTEN|CDK\d?|cyclin ?[A-Z]\d?|"
    r"receptor|kinase|phosphatase|protease|ligase|transcription factor)\b", re.I)
GENE_CUE = re.compile(r"\b(?:gene|mRNA|transcript|promoter|enhancer|locus|allele|"
                      r"knockout|knockdown|expression of|encodes?)\b", re.I)
PROTEIN_CUE = re.compile(r"\b(?:protein|kinase|phosphatase|receptor|ligand|enzyme|"
                         r"complex|factor|phosphorylated|ubiquitinated|cleaved)\b", re.I)
CELL_CUE = re.compile(r"\b(?:cells?|fibroblasts?|macrophages?|T cells?|B cells?|"
                      r"epithelial|endothelial|hepatocytes?|neurons?|astrocytes?|"
                      r"monocytes?|dendritic)\b", re.I)
DRUG_CUE = re.compile(r"\b(?:inhibitor|drug|compound|antibody|antagonist|agonist|"
                      r"siRNA|shRNA|oligonucleotide)\b", re.I)

STOP_SUBJECT = {"it", "they", "this", "these", "that", "which", "we", "here", "there",
                "figure", "fig", "table", "panel", "data", "results", "however",
                "together", "moreover", "furthermore", "thus", "therefore", "in",
                "the", "a", "an", "both", "either", "such", "our", "its", "their"}
TRAIL_PROCESS = re.compile(
    r"\s*(?:expression|transcription|translation|activity|levels?|signall?ing|"
    r"pathway|activation|phosphorylation|protein levels?|mRNA levels?)\s*$", re.I)


def canon_kind(raw, label=""):
    s = norm_text(raw or label)
    s = s.replace("_", " ").strip()
    if s in CANON:
        return CANON[s]
    for token in re.split(r"[\s\-]+", s):
        if token in CANON:
            return CANON[token]
    for key in sorted(CANON, key=len, reverse=True):
        if key in s:
            return CANON[key]
    return "regulation"


def clean_entity(text):
    """Trim a noun phrase to a plausible entity label."""
    if not text:
        return ""
    s = str(text).strip()
    s = s.strip(" \t\r\n\"'“”‘’()[]{}<>.,;:")
    s = re.sub(r"^(?:the|a|an|this|these|those|its|their|our|both|either|each|any|all)\s+",
               "", s, flags=re.I)
    s = re.sub(r"^(?:also|then|subsequently|further|directly|thereby|thus|therefore|"
               r"moreover|additionally|notably|specifically|conversely|instead)\s+",
               "", s, flags=re.I)
    s = re.sub(r"\s+(?:also|then|subsequently|further|directly|thereby|thus|therefore|"
               r"moreover|additionally|notably|specifically|conversely|instead)$",
               "", s, flags=re.I)
    s = re.sub(r"\s+(?:in|on|at|within|via|through|by|from|to|into|of)\s+[^,;]{0,40}$",
               "", s, flags=re.I) if len(s) > 24 else s
    s = re.sub(r"\s+", " ", s).strip(" ,;:")
    return s


def split_coord(s):
    parts = re.split(r"\s*(?:,\s*(?:and|or)\s+|\s+and/or\s+|\s+and\s+|\s+or\s+|\s*/\s*)\s*", s)
    return [p for p in (x.strip() for x in parts) if p]


def looks_entity(label):
    if not label or len(label) < 2 or len(label) > 60:
        return False
    low = norm_text(label)
    if low in STOP_SUBJECT:
        return False
    if not re.search(r"[A-Za-zͰ-Ͽ一-鿿]", label):
        return False
    words = low.split()
    if len(words) > 6:
        return False
    if re.fullmatch(r"(?:increased|decreased|reduced|enhanced|activated|inhibited|"
                    r"promoted|suppressed|induced|expressed|significant|significantly)", low):
        return False
    if re.match(r"^(?:we|our|these|those|this|that|it|they|figure|fig\.?|table)\b", low):
        return False
    # a bare lowercase common word is not an entity unless it is a known cell type
    if low.islower() and not CELL_CUE.search(label) and len(words) == 1 and len(label) < 4:
        return False
    return True


def split_sentences(text):
    out = []
    for chunk in re.split(r"(?<=[.!?。！？])(?=\s*[A-Z“\"‘’\u4e00-\u9fff])|(?<=[.!?。！？])\s+|\n+", str(text)):
        c = chunk.strip()
        if c:
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# source spans
# ---------------------------------------------------------------------------
def collect_spans(sources, task_text=""):
    spans = []
    for d in sources.get("documents", []) or []:
        name = d.get("name") or ""
        section_by_block = {}
        for sec in d.get("sections") or []:
            for bid in sec.get("block_ids") or []:
                section_by_block[bid] = sec.get("title") or ""
        for b in d.get("blocks", []) or []:
            # Caption blocks are re-emitted from d["captions"] below with
            # kind="caption"; skipping them here prevents the caption from
            # being deduped away as a duplicate body span.
            if b.get("type") in ("header", "footer", "caption", "figure_caption"):
                continue
            section = section_by_block.get(b.get("id"), "")
            btext = str(b.get("text", "") or "")
            # PDFs often merge a section heading into the first paragraph;
            # recover it so figure-focus filtering can drop Discussion text.
            if not section:
                msec = re.match(
                    r"^(abstract|introduction|results?|discussion|conclusions?|"
                    r"methods?|materials\s+and\s+methods|references|"
                    r"acknowledg\w*|supplementary\w*)\b[\s:.-]*", btext, re.I)
                if msec:
                    section = msec.group(1)
                    btext = btext[msec.end():]
            for si, sent in enumerate(split_sentences(btext), start=1):
                if len(sent) < 4:
                    continue
                spans.append({
                    "span": f"{b.get('id', 'b')}-{si}", "doc": b.get("doc") or name,
                    "page": b.get("page", 1), "block": b.get("id"),
                    "section": section,
                    "locator": f"{b.get('id')}:s{si}", "text": sent,
                    "norm": norm_text(sent), "kind": "body",
                })
        for ci, cap in enumerate(d.get("captions", []) or [], start=1):
            for si, sent in enumerate(split_sentences(cap.get("text", "")), start=1):
                if len(sent) < 4:
                    continue
                spans.append({
                    "span": f"{cap.get('id', 'cap')}-{si}", "doc": cap.get("doc") or name,
                    "page": cap.get("page", 1), "block": cap.get("id"),
                    "section": "Figure caption",
                    "locator": f"{cap.get('id')}:s{si}", "text": sent,
                    "norm": norm_text(sent), "kind": "caption",
                })
    if task_text:
        for si, sent in enumerate(split_sentences(task_text), start=1):
            if len(sent) >= 4:
                spans.append({"span": f"task-{si}", "doc": "task.md", "page": 1,
                              "block": "task", "locator": f"task:s{si}",
                              "text": sent, "norm": norm_text(sent), "kind": "task"})
    # dedupe near-identical spans (PDF text sometimes repeats)
    seen = set()
    uniq = []
    for s in spans:
        key = (s["doc"], s["norm"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    for i, s in enumerate(uniq, start=1):
        s["span_id"] = f"S{i:04d}"
    return uniq


def find_quote(spans, quote):
    q = norm_text(quote)
    if not q:
        return None
    for s in spans:
        if q and q in s["norm"]:
            return s
    # try a long fragment
    for s in spans:
        frag = q[:60]
        if len(frag) >= 24 and frag in s["norm"]:
            return s
    return None


# ---------------------------------------------------------------------------
# declared figure structures
# ---------------------------------------------------------------------------
def iter_dicts(obj, path=()):
    if isinstance(obj, dict):
        yield path, obj
        for k, v in obj.items():
            yield from iter_dicts(v, path + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from iter_dicts(v, path + (i,))


def first_present(d, names, default=None):
    if not isinstance(d, dict):
        return default
    low = {str(k).lower(): k for k in d}
    for n in names:
        if n.lower() in low:
            return d[low[n.lower()]]
    return default


def norm_type(raw, label=""):
    s = norm_text(raw or "")
    s = s.replace("_", " ").replace("-", " ")
    table = [
        ("gene", "gene"), ("mrna", "gene"), ("transcript", "gene"),
        ("protein", "protein"), ("kinase", "protein"), ("receptor", "protein"),
        ("enzyme", "protein"), ("ligand", "protein"),
        ("complex", "complex"), ("metabolite", "metabolite"),
        ("cell type", "cell_type"), ("cell", "cell_type"),
        ("compartment", "compartment"), ("organelle", "compartment"),
        ("drug", "drug"), ("inhibitor", "drug"), ("compound", "drug"),
        ("process", "process"), ("note", "note"),
    ]
    for k, v in table:
        if k in s:
            return v
    return infer_role(label)


def infer_role(label, context=""):
    ctx = f"{label} {context}"
    if DRUG_CUE.search(ctx):
        return "drug"
    if CELL_CUE.search(label):
        return "cell_type"
    if re.search(r"\bcomplex\b", label, re.I):
        return "complex"
    if PROTEIN_HINT.search(label):
        return "protein"
    if GENE_CUE.search(ctx) and re.search(r"[A-Z][A-Z0-9\-]{1,}", label):
        return "gene"
    return ROLE_DEFAULT


def declared_entities(node, spans):
    out = []
    for k in ("entities", "nodes", "molecules", "components", "items",
              "entity_list", "participants", "actors"):
        v = node.get(k)
        if not (isinstance(v, list) and v):
            continue
        if isinstance(v[0], str):
            # plain list of entity names
            for i, name in enumerate(v):
                label = str(name).strip()
                if not label:
                    continue
                out.append({
                    "id": f"E{i+1}", "label": label,
                    "type": norm_type(None, label), "type_declared": False,
                    "compartment": None, "aliases": [],
                    "source": {"doc": "", "page": None, "block": "", "quote": "",
                               "span": None, "status": "declared-unquoted"},
                    "declared": True,
                })
            break
        if not isinstance(v[0], dict):
            continue
        for i, e in enumerate(v):
            label = first_present(e, ["label", "name", "text", "symbol", "id",
                                      "display_name", "entity_name",
                                      "preferred_name", "gene_symbol",
                                      "protein_name"], "")
            if isinstance(label, dict):
                label = label.get("text") or label.get("label") or label.get("name") or ""
            label = str(label).strip()
            if not label:
                continue
            raw_type = first_present(e, ["type", "role", "kind", "class",
                                         "entity_type", "molecule_type",
                                         "entity_class"])
            role = norm_type(raw_type, label)
            comp = first_present(e, ["compartment", "location", "localization",
                                     "cellular_location", "subcellular_location",
                                     "compartment_name", "subcellular"])
            comp = normalize_compartment(comp) if comp else None
            src = e.get("source") or e.get("provenance") or {}
            quote = first_present(src, ["quote", "text", "evidence", "sentence",
                                        "excerpt", "span_text"], "") \
                if isinstance(src, dict) else ""
            span = find_quote(spans, quote) if quote else None
            out.append({
                "id": str(first_present(e, ["id", "key", "uid", "entity_id"], f"E{i+1}")),
                "label": label, "type": role,
                "type_declared": bool(raw_type),
                "compartment": comp,
                "aliases": first_present(e, ["aliases", "synonyms", "alt_labels",
                                             "alternate_names", "aka"], []) or [],
                "source": {"doc": (span or {}).get("doc", (src or {}).get("doc") if isinstance(src, dict) else ""),
                           "page": (span or {}).get("page", (src or {}).get("page") if isinstance(src, dict) else None),
                           "block": (span or {}).get("block", (src or {}).get("block") if isinstance(src, dict) else ""),
                           "quote": quote, "span": (span or {}).get("span_id"),
                           "status": "verified" if span else ("declared" if quote else "declared-unquoted")},
                "declared": True,
            })
        break
    return out


ARROW_FROM_TO = re.compile(
    r"^\s*(.+?)\s*(?:->|→|--?>|-\|>|—>|-\||--|⊣)\s*(.+?)\s*$")
ARROW_TO_FROM = re.compile(
    r"^\s*(.+?)\s*(?:<-|←|<--?)\s*(.+?)\s*$")


def _string_relation(text):
    """Parse 'A -> B', 'A -| B', 'A activates B' into (from, kind, to)."""
    s = str(text).strip()
    m = ARROW_TO_FROM.match(s)
    if m:
        return m.group(2).strip(), "regulation", m.group(1).strip()
    m = ARROW_FROM_TO.match(s)
    if m:
        a, b = m.group(1).strip(), m.group(2).strip()
        kind = "regulation"
        if "-|" in s or "⊣" in s:
            kind = "inhibition"
        elif "--" in s and "->" not in s:
            kind = "binding"
        return a, kind, b
    # "A activates B" / "A inhibits B" / "A binds B"
    m = re.match(r"^\s*(.+?)\s+([A-Za-z][A-Za-z\- ]{2,30}?)\s+(.+?)\s*$", s)
    if m:
        kind = canon_kind(m.group(2))
        if kind != "regulation" or norm_text(m.group(2)) in CANON:
            return m.group(1).strip(), kind, m.group(3).strip()
    return None


def declared_relations(node, ent_ids_by_label, spans):
    out = []
    for k in ("relations", "edges", "interactions", "links", "arrows",
              "relation_list", "connections"):
        v = node.get(k)
        if not (isinstance(v, list) and v):
            continue
        if not (isinstance(v[0], (dict, list, tuple, str))):
            continue
        for i, e in enumerate(v):
            if isinstance(e, str):
                parsed = _string_relation(e)
                if not parsed:
                    continue
                src, kind, dst = parsed
                label = ""
                raw_type = kind
                quote, confidence, rid = "", None, f"R{i+1}"
            elif isinstance(e, (list, tuple)):
                if len(e) < 2:
                    continue
                # accept [from, kind, to] or [from, to, kind]
                a, b = str(e[0]).strip(), str(e[1]).strip()
                c = str(e[2]).strip() if len(e) > 2 else ""
                kind_ab = canon_kind(b)
                kind_c = canon_kind(c) if c else "regulation"
                if c and (kind_c != "regulation" or norm_text(c) in CANON):
                    src, dst, raw_type = a, c, kind_c
                elif kind_ab != "regulation" or norm_text(b) in CANON:
                    src, dst, raw_type = a, c or b, kind_ab
                else:
                    src, dst, raw_type = a, b, "regulation"
                kind = canon_kind(raw_type)
                label = ""
                quote, confidence, rid = "", None, f"R{i+1}"
            else:
                src = first_present(e, ["from", "source", "src", "subject", "a",
                                        "parent", "upstream", "regulator",
                                        "regulates", "source_entity", "from_entity",
                                        "upstream_node"])
                dst = first_present(e, ["to", "target", "dst", "object", "b",
                                        "child", "downstream", "regulated",
                                        "target_entity", "to_entity", "downstream_node"])
                if src is None or dst is None:
                    continue
                if isinstance(src, dict):
                    src = src.get("id") or src.get("label") or src.get("name") or ""
                if isinstance(dst, dict):
                    dst = dst.get("id") or dst.get("label") or dst.get("name") or ""
                src = str(src).strip(); dst = str(dst).strip()
                raw_type = first_present(e, ["type", "kind", "interaction", "relation",
                                             "effect", "sign", "polarity",
                                             "interaction_type", "regulation"])
                label = str(first_present(e, ["label", "effect", "description",
                                              "verb", "note"], "") or "")
                kind = canon_kind(raw_type, label)
                if raw_type is not None and norm_text(str(raw_type)) in \
                        ("-", "inhibit", "inhibition", "repress", "suppress", "negative"):
                    kind = "inhibition"
                if norm_text(str(raw_type)) in ("+", "activate", "activation",
                                                "promote", "positive"):
                    kind = "activation"
                srcobj = e.get("source") or e.get("provenance") or {}
                quote = first_present(srcobj, ["quote", "text", "evidence", "sentence",
                                               "excerpt", "span_text"], "") \
                    if isinstance(srcobj, dict) else ""
                confidence = first_present(e, ["confidence", "evidence_strength"], None)
                rid = str(first_present(e, ["id", "key", "uid", "edge_id"], f"R{i+1}"))
            src_id = ent_ids_by_label.get(norm_text(src), src)
            dst_id = ent_ids_by_label.get(norm_text(dst), dst)
            span = find_quote(spans, quote) if quote else None
            out.append({
                "id": rid,
                "from": src_id, "to": dst_id, "kind": kind,
                "label": label or kind.replace("_", " "),
                "confidence": confidence,
                "source": {"doc": (span or {}).get("doc", ""), "page": (span or {}).get("page"),
                           "block": (span or {}).get("block", ""), "quote": quote,
                           "span": (span or {}).get("span_id"),
                           "status": "verified" if span else ("declared" if quote else "declared-unquoted")},
                "declared": True,
            })
        break
    return out


def declared_groups(node, ent_ids_by_label):
    out = []
    for k in ("groups", "complexes", "compartments", "regions"):
        v = node.get(k)
        if isinstance(v, list) and v:
            for i, g in enumerate(v):
                if not isinstance(g, dict):
                    continue
                members = []
                for m in first_present(g, ["members", "entities", "nodes", "contains"], []) or []:
                    members.append(ent_ids_by_label.get(norm_text(str(m)), str(m)))
                label = str(first_present(g, ["label", "name", "title", "id"], f"group{i+1}"))
                kind = str(first_present(g, ["kind", "type"], "complex") or "complex").lower()
                if "compartment" in kind or "organelle" in kind:
                    kind = "compartment"
                else:
                    kind = "complex"
                out.append({"id": str(first_present(g, ["id"], f"G{i+1}")), "label": label,
                            "kind": kind, "members": members})
            break
    return out


def normalize_compartment(raw):
    s = norm_text(raw or "")
    if not s:
        return None
    table = [
        ("extracellular", "extracellular"), ("secreted", "extracellular"),
        ("extracellular matrix", "extracellular"), ("ecm", "extracellular"),
        ("plasma membrane", "plasma membrane"), ("cell membrane", "plasma membrane"),
        ("cell surface", "plasma membrane"), ("cell periphery", "plasma membrane"),
        ("membrane", "plasma membrane"), ("nucleus", "nucleus"),
        ("nuclear", "nucleus"), ("nucleoplasm", "nucleus"),
        ("cytoplasm", "cytoplasm"), ("cytosol", "cytoplasm"), ("cytosolic", "cytoplasm"),
        ("mitochond", "mitochondrion"), ("endoplasmic", "endoplasmic reticulum"),
        ("golgi", "golgi"), ("endosom", "endosome"), ("lysosom", "lysosome"),
    ]
    for k, v in table:
        if k in s:
            return v
    return None


def _safe_id(raw, fallback="id"):
    s = re.sub(r"[^0-9A-Za-z_.:-]+", "-", str(raw or "")).strip("-")
    if not s:
        s = fallback
    if not re.match(r"[A-Za-z_]", s):
        s = "x" + s
    return s


def build_from_declared(decl, spans):
    """Build the semantic plan from the richest declared figure object.

    Handles both a flat figure object and a multi-panel figure
    (``panels: [{entities: [...], relations: [...]}, ...]``).  Panel ids are
    prefixed so relations stay unambiguous; the panel label is kept on each
    entity for the renderer/content map.
    """
    score, name, path, node = decl
    panels = node.get("panels")
    if isinstance(panels, list) and panels:
        ents, rels, groups = [], [], []
        for pi, panel in enumerate(panels, start=1):
            if not isinstance(panel, dict):
                continue
            pref = f"P{pi}-"
            plabel = str(first_present(panel, ["label", "title", "name", "id"],
                                       f"Panel {pi}"))
            pents = declared_entities(panel, spans)
            original_ids = {}
            for e in pents:
                original_ids[norm_text(e.get("id"))] = pref + str(e.get("id"))
                e["id"] = pref + str(e.get("id"))
                e["panel"] = plabel
            by_label = {}
            for e in pents:
                for v in label_variants(e.get("label", ""), e.get("aliases") or []):
                    by_label.setdefault(norm_text(v), e["id"])
                by_label[norm_text(e.get("id"))] = e["id"]
            by_label.update(original_ids)
            prels = declared_relations(panel, by_label, spans)
            for r in prels:
                r["id"] = pref + str(r.get("id"))
                r["panel"] = plabel
            pgroups = declared_groups(panel, by_label)
            for g in pgroups:
                g["id"] = pref + str(g.get("id"))
                g["panel"] = plabel
            ents.extend(pents); rels.extend(prels); groups.extend(pgroups)
        title = first_present(node, ["title", "name", "figure_title", "caption",
                                     "description"]) or ""
        if isinstance(title, dict):
            title = title.get("text") or title.get("label") or ""
        return {"entities": ents, "relations": rels, "groups": groups,
                "title": str(title),
                "source_path": f"{name}:{'/'.join(map(str, path))}:panels"}
    ents = declared_entities(node, spans)
    # unique, XML-safe ids
    used = set()
    for i, e in enumerate(ents, start=1):
        base = _safe_id(e.get("id") or f"E{i}", f"E{i}")
        eid = base
        k = 2
        while eid in used:
            eid = f"{base}-{k}"
            k += 1
        used.add(eid)
        e["id"] = eid
    by_label = {}
    for e in ents:
        for v in label_variants(e.get("label", ""), e.get("aliases") or []):
            by_label.setdefault(norm_text(v), e["id"])
        by_label[norm_text(e.get("id"))] = e["id"]
    rels = declared_relations(node, by_label, spans)
    used_rel = set()
    for i, r in enumerate(rels, start=1):
        base = _safe_id(r.get("id") or f"R{i}", f"R{i}")
        rid = base
        k = 2
        while rid in used_rel:
            rid = f"{base}-{k}"
            k += 1
        used_rel.add(rid)
        r["id"] = rid
    groups = declared_groups(node, by_label)
    title = first_present(node, ["title", "name", "figure_title", "caption",
                                 "description"]) or ""
    if isinstance(title, dict):
        title = title.get("text") or title.get("label") or ""
    return {"entities": ents, "relations": rels, "groups": groups,
            "title": str(title), "source_path": f"{name}:{'/'.join(map(str, path))}"}


def collect_declared(case, objects):
    """Find the richest declared figure object across case.json and workorder files."""
    candidates = []
    for name, obj in objects:
        for path, d in iter_dicts(obj):
            score = 0
            for k in ("entities", "nodes"):
                v = d.get(k)
                if isinstance(v, list) and v and isinstance(v[0], (dict, str)):
                    score += 3 + len(v)
            for k in ("relations", "edges", "interactions"):
                v = d.get(k)
                if isinstance(v, list) and v and isinstance(v[0], (dict, list, tuple, str)):
                    score += 3 + len(v)
            for k in ("compartments", "groups"):
                if isinstance(d.get(k), list):
                    score += 1
            pv = d.get("panels")
            if isinstance(pv, list) and pv:
                score += 3 + len(pv)
                for panel in pv:
                    if not isinstance(panel, dict):
                        continue
                    for k in ("entities", "nodes"):
                        pents = panel.get(k)
                        if isinstance(pents, list):
                            score += len(pents)
                    for k in ("relations", "edges", "interactions"):
                        prels = panel.get(k)
                        if isinstance(prels, list):
                            score += len(prels)
            if score >= 3:
                candidates.append((score, name, path, d))
    candidates.sort(key=lambda x: -x[0])
    return candidates[0] if candidates else None


# ---------------------------------------------------------------------------
# text mining (clause-based, conservative)
# ---------------------------------------------------------------------------
PARTICIPLES = ("activated|phosphorylated|ubiquitinated|acetylated|methylated|cleaved|"
               "expressed|secreted|transported|translocated|degraded|stabilized|"
               "inhibited|repressed|suppressed|induced|promoted|reduced")
GLUED = re.compile(r"\b(is|are|was|were|be|been|has|have|had|gets?|got)\s*(" + PARTICIPLES + r")\b", re.I)
GLUED2 = re.compile(r"\b(is|are|was|were|be|been|has|have|had)\s*([a-z]{4,})\b", re.I)
VERB_RE = re.compile(
    r"\b(?P<v>activates?|activated|promotes?|promoted|induces?|induced|upregulates?|"
    r"upregulated|up-regulates?|enhances?|enhanced|stimulates?|stimulated|"
    r"increases?|increased|drives?|drove|triggers?|triggered|initiates?|initiated|"
    r"facilitates?|facilitated|catalyzes?|catalyzed|phosphorylates?|phosphorylated|"
    r"ubiquitinates?|ubiquitinated|acetylates?|acetylated|methylates?|methylated|"
    r"cleaves?|cleaved|transcribes?|transcribed|translates?|translated|"
    r"secretes?|secreted|transports?|transported|translocates?|translocated|"
    r"shuttles?|shuttled|recruits?|recruited|targets?|targeted|regulates?|regulated|"
    r"inhibits?|inhibited|represses?|repressed|suppresses?|suppressed|blocks?|blocked|"
    r"attenuates?|attenuated|reduces?|reduced|decreases?|decreased|prevents?|prevented|"
    r"impairs?|impaired|antagonizes?|antagonized|binds?|bound|"
    r"interacts?\s+with|interacted\s+with|associates?\s+with|associated\s+with|"
    r"complexes?\s+with|forms?\s+(?:a\s+)?complex\s+with|"
    r"forms?\s+(?:a\s+)?complex|dimerizes?\s+with)\b", re.I)
PASSIVE_AUX = re.compile(r"\b(?:is|are|was|were|be|been|gets?|got)\s*$", re.I)
PASSIVE_BY = re.compile(r"^\s*(?:and\s+|then\s+)?by\s+", re.I)
BOUND = re.compile(
    r"(?:;\s*|,\s*(?:which|where|and|but|while|whereas|thereby|leading\s+to)\b|"
    r"\s+(?:which|where|while|whereas|thereby)\s+|\s+where\s+it\s+|\s+and\s+it\s+|"
    r"\s+(?:and|but)\s+(?=(?:also\s+)?(?:" + VERB_RE.pattern + r")\b))", re.I)

SYMBOL_RX = [
    re.compile(r"\b(?:[A-Z]{2,}[A-Z0-9]*[0-9][A-Z0-9\-]*)\b"),
    re.compile(r"\b[A-Z][a-z]{1,}[0-9][A-Za-z0-9\-]*\b"),
    re.compile(r"\b(?:TGF|IL|TNF|IFN|VEGF|FGF|EGF|PDGF|IGF|BMP|WNT|NF|MAPK|ERK|JNK|"
               r"AKT|PI3K|RAS|RAF|MEK|GSK3?|STAT|JAK|CDK|MMP|TIMP|SMURF|COL|ACTA|FN|"
               r"BAX|BCL|TP53|MYC|KRAS|NRAS|BRAF|PTEN|SMAD)[\s\-]?"
               r"(?:[βγδκα]|beta|alpha|gamma|delta|kappa|[A-Z0-9]+)\b", re.I),
    re.compile(r"\b(?:fibronectin|collagen|actin|vimentin|E-cadherin|N-cadherin|"
               r"calcium|glucose|lactate|ATP|ROS|IL-6|TNF-α|TNF-alpha)\b", re.I),
    re.compile(r"\b(?:lung\s+)?(?:myo)?fibroblasts?\b|\bmacrophages?\b|\bT\s+cells?\b|"
               r"\bB\s+cells?\b|\bepithelial\s+cells?\b|\bendothelial\s+cells?\b|"
               r"\bhepatocytes?\b|\bneurons?\b|\bastrocytes?\b|\bmonocytes?\b|"
               r"\bdendritic\s+cells?\b", re.I),
    re.compile(r"\b([A-Z0-9]{2,}(?:\s*[-–/]\s*[A-Z0-9]{2,})+)\s+complex\b"),
]
PROCESS_WORDS = {
    "activation", "expression", "transcription", "translation", "signalling",
    "signaling", "pathway", "axis", "cascade", "secretion", "degradation",
    "phosphorylation", "ubiquitination", "acetylation", "methylation", "cleavage",
    "activity", "level", "levels", "protein", "gene", "mrna", "complex",
    "interaction", "binding", "regulation", "inhibition", "promotion", "induction",
    "translocation", "transport", "localization", "accumulation", "stability",
}
LOCATION_WORDS = {
    "nucleus", "nuclear", "cytoplasm", "cytoplasmic", "cytosol", "cytosolic",
    "membrane", "plasma membrane", "extracellular", "secreted", "endosome",
    "lysosome", "mitochondrion", "mitochondria", "golgi", "er", "lumen",
    "extracellular matrix", "ecm", "cell surface",
}
LEAD_RX = re.compile(
    r"^(?:(?:activated|phosphorylated|ubiquitinated|acetylated|methylated|cleaved|"
    r"total|nuclear|cytoplasmic|endogenous|recombinant|the|a|an|this|these|those|its|"
    r"their|our|both|either|each|any|all|loss\s+of|knockdown\s+of|deletion\s+of|"
    r"depletion\s+of|silencing\s+of|overexpression\s+of|expression\s+of)\s+)+", re.I)
TRAIL_RX = re.compile(
    r"\s+(?:activation|expression|transcription|translation|signall?ing|pathway|"
    r"axis|cascade|secretion|degradation|levels?|activity|phosphorylation|"
    r"ubiquitination|acetylation|methylation|cleavage|translocation|transport)\s*$", re.I)


VERB_GLUE = re.compile(r"\b(translocates?|moves?|binds?|forms?|promotes?|activates?|"
                       r"inhibits?|enters?|induces?|increases?|reduces?|phosphorylates?|"
                       r"ubiquitinates?|secretes?|transports?)(to|into|the|a|an|with|and|in|by)\b", re.I)
FUNC_GLUE = re.compile(r"\b(of|in|to|by|from|with|and|into|at)([A-Z][A-Za-z0-9\-]{2,})\b")


GLUED_VERB = re.compile(
    r"(?<=[A-Za-z0-9])(activates?|activated|promotes?|promoted|induces?|induced|"
    r"increases?|increased|enhances?|stimulates?|inhibits?|inhibited|"
    r"represses?|suppresses?|reduces?|reduced|decreases?|decreased|"
    r"phosphorylates?|phosphorylated|ubiquitinates?|ubiquitinated|"
    r"binds?|bound|forms?|formed|translocates?|translocated|secretes?|secreted|"
    r"transcribes?|transcribed|drives?|drove|triggers?|triggered)\b", re.I)


def normalize_sentence(s):
    s = str(s)
    s = VERB_GLUE.sub(r"\1 \2", s)
    s = FUNC_GLUE.sub(r"\1 \2", s)
    s = GLUED.sub(r"\1 \2", s)
    s = GLUED_VERB.sub(r" \1", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


DOMAIN_RX = re.compile(r"^(?:(?:the\s+)?(?:extracellular|intracellular|cytoplasmic|"
                        r"transmembrane|kinase|ligand[- ]binding)\s+domain\s+of\s+|"
                        r"(?:the\s+)?(?:promoter|enhancer|gene|mRNA|transcript)\s+of\s+)", re.I)


GLUED_SUFFIX = ("transcription", "expression", "deposition", "activation",
                "signalling", "signaling", "secretion", "phosphorylation",
                "ubiquitination", "degradation", "translocation", "translation",
                "localization", "activity")


def clean_candidate(raw):
    s = str(raw).strip().strip(" ,;:.()[]{}<>\"'“”‘’")
    s = LEAD_RX.sub("", s)
    s = DOMAIN_RX.sub("", s)
    s = TRAIL_RX.sub("", s)
    # PDF extraction sometimes glues a process noun to the entity
    # ("COL1A1transcription", "collagendeposition"); split it off.
    low = s.lower()
    for suf in GLUED_SUFFIX:
        if low.endswith(suf) and len(s) > len(suf) + 2:
            s = s[:-len(suf)].strip()
            low = s.lower()
            break
    # and sometimes glues an article ("thecytoplasm")
    m = re.match(r"^(the|these|those|this)([a-z]{4,})$", s)
    if m and (m.group(2) in LOCATION_WORDS or m.group(2) in PROCESS_WORDS):
        s = m.group(2)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def candidate_ok(label):
    if not label or len(label) < 2 or len(label) > 48:
        return False
    low = norm_text(label)
    if low in PROCESS_WORDS or low in LOCATION_WORDS or low in STOP_SUBJECT:
        return False
    if re.fullmatch(r"(?:cells?|proteins?|genes?|complex(?:es)?|levels?|activity)", low):
        return False
    if re.search(r"\b(?:and|with|of|to|in|by|from|the)\b", low) and "(" not in label:
        return False
    if re.match(r"^(?:is|are|was|were|be|been|has|have|had|promotes?|activates?|"
                r"inhibits?|forms?|binds?|translocates?)\b", low):
        return False
    # sentence-subject noise: "Targeting this axis may", "These data suggest"
    if re.match(r"^(?:targeting|these|those|this|that|we|our|whether|although|"
                r"however|together|collectively|taken|given|using|based|compared|"
                r"interestingly|importantly|notably|here|there)\b", low):
        return False
    if re.search(r"\b(?:may|might|could|would|should|suggests?|suggesting|"
                 r"showed|shows?|remains?|indicate[sd]?|reveal(?:s|ed)?)\b", low):
        return False
    words = low.split()
    if len(words) >= 4 and not re.search(r"[A-Z]{2,}\d|[0-9]", label):
        return False
    if "/" in label and len(label.split("/")) > 1 and not re.search(r"[A-Z]{2,}", label):
        return False
    return True


def entity_candidates(text):
    """Entity-like spans in a sentence: (start, end, label, aliases)."""
    out = []
    seen = set()
    for rx in SYMBOL_RX:
        for m in rx.finditer(text):
            raw = m.group(1) if m.groups() else m.group(0)
            label = clean_candidate(raw)
            after_tail = text[m.end():m.end() + 10]
            if re.match(r"\s+complex\b", after_tail, re.I) and "complex" not in label.lower():
                label = label + " complex"
            if not candidate_ok(label):
                continue
            key = (m.start(), m.end())
            if key in seen:
                continue
            seen.add(key)
            aliases = []
            # "fibronectin (FN1)" -> alias FN1
            am = re.match(r"(.+?)\s*\(([A-Za-z0-9\-]+)\)$", label)
            if am:
                aliases.append(am.group(2))
            out.append({"start": m.start(), "end": m.end(), "label": label,
                        "aliases": aliases})
    out.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    # merge overlapping: prefer the longest
    merged = []
    for c in out:
        if merged and c["start"] < merged[-1]["end"]:
            if (c["end"] - c["start"]) > (merged[-1]["end"] - merged[-1]["start"]):
                merged[-1] = c
            continue
        merged.append(c)
    return merged


def clauses_of(sentence):
    """Return (start, end) clause spans."""
    spans = []
    pos = 0
    for m in BOUND.finditer(sentence):
        if m.start() > pos:
            spans.append((pos, m.start()))
        pos = m.end()
    if pos < len(sentence):
        spans.append((pos, len(sentence)))
    return spans or [(0, len(sentence))]


def noun_phrase_after(sentence, pos, limit=70):
    tail = sentence[pos:pos + limit]
    m = re.match(r"\s*(?:the\s+|a\s+|an\s+)?([A-Za-z0-9(\[][^,;:.()\[\]]{0,40}?)"
                 r"(?=\s+(?:at|in|on|to|into|by|via|through|from|and|which|that|"
                 r"during|after|before|with|for|of)\b|\s*$|[,;:.])", tail)
    if not m:
        return None
    label = clean_candidate(m.group(1))
    return label if candidate_ok(label) else None


def noun_phrase_before(sentence, pos, limit=70):
    head = sentence[max(0, pos - limit):pos]
    m = re.search(r"(?:^|\s)((?:the\s+)?[A-Za-z0-9(\[][^,;:.()\[\]]{0,38})$", head)
    if not m:
        return None
    label = clean_candidate(m.group(1))
    return label if candidate_ok(label) else None


def nearest_entity(entities, pos, side, max_dist=90):
    if side == "left":
        cands = [e for e in entities if e["end"] <= pos and pos - e["end"] <= max_dist]
        return max(cands, key=lambda e: e["end"]) if cands else None
    cands = [e for e in entities if e["start"] >= pos and e["start"] - pos <= max_dist]
    return min(cands, key=lambda e: e["start"]) if cands else None


def mine_relations(spans):
    """Clause-based relation extraction; returns relations with entity mentions."""
    rels = []
    mentions = {}          # canonical -> [ {span,text,pos} ]
    complexes = []         # complexes discovered from "X-Y complex"
    for sp in spans:
        if sp["kind"] == "task":
            continue
        sentence = normalize_sentence(sp["text"])
        cands = entity_candidates(sentence)
        for c in cands:
            key = norm_text(c["label"])
            mentions.setdefault(key, []).append({"span": sp, "sentence": sentence,
                                                  "start": c["start"], "label": c["label"]})
        # discover "A-B complex" entities
        for m in re.finditer(r"\b([A-Z0-9]{2,})\s*[-–/]\s*([A-Z0-9]{2,})\s+complex\b", sentence):
            lbl = f"{m.group(1)}-{m.group(2)} complex"
            key = norm_text(lbl)
            if key not in mentions:
                mentions[key] = [{"span": sp, "sentence": sentence,
                                  "start": m.start(), "label": lbl}]
                complexes.append({"label": lbl, "members": [m.group(1), m.group(2)]})
        prev_subject = None
        for (cstart, cend) in clauses_of(sentence):
            clause = sentence[cstart:cend]
            local = [e for e in cands if e["start"] >= cstart and e["end"] <= cend]
            verbs = list(VERB_RE.finditer(clause))
            if not verbs:
                continue
            for vi, vm in enumerate(verbs):
                v_abs_start = cstart + vm.start()
                v_abs_end = cstart + vm.end()
                vtext = vm.group("v")
                if vm.start() == 0 and re.fullmatch(
                        r"activated|phosphorylated|ubiquitinated|acetylated|methylated|"
                        r"cleaved|expressed|secreted|inhibited|repressed|suppressed|"
                        r"induced|promoted|reduced", vtext, re.I):
                    continue
                kind = canon_kind(vtext)
                before = sentence[max(0, v_abs_start - 24):v_abs_start]
                after = sentence[v_abs_end:v_abs_end + 12]
                aux_only = bool(PASSIVE_AUX.search(before))
                passive = bool(aux_only and PASSIVE_BY.match(after))
                subj = obj = None
                if passive:
                    aux_start = v_abs_start - (len(before) - PASSIVE_AUX.search(before).start())
                    left = [e for e in local if e["end"] <= aux_start]
                    obj_ent = max(left, key=lambda e: e["end"]) if left else None
                    by_m = re.compile(r"by\s+").search(sentence, v_abs_end)
                    if by_m:
                        right = [e for e in local if e["start"] >= by_m.end()]
                        subj_ent = min(right, key=lambda e: e["start"]) if right else None
                    else:
                        subj_ent = None
                    subj = subj_ent["label"] if subj_ent else None
                    obj = obj_ent["label"] if obj_ent else None
                    if obj:
                        prev_subject = obj
                else:
                    subj_ent = nearest_entity(local, v_abs_start, "left")
                    if subj_ent is None and prev_subject:
                        subj = prev_subject
                    else:
                        subj = subj_ent["label"] if subj_ent else noun_phrase_before(sentence, v_abs_start)
                    obj_ent = nearest_entity(local, v_abs_end, "right")
                    obj = obj_ent["label"] if obj_ent else noun_phrase_after(sentence, v_abs_end)
                if subj and not candidate_ok(subj):
                    subj = None
                if obj and not candidate_ok(obj):
                    obj = None
                if aux_only and not passive:
                    # "SMAD3 is phosphorylated ..." with no agent: direction unknown.
                    if obj:
                        mentions.setdefault(norm_text(obj), []).append(
                            {"span": sp, "sentence": sentence, "start": v_abs_start,
                             "label": obj})
                    continue
                if subj and obj and norm_text(subj) != norm_text(obj):
                    prev_subject = obj if passive else subj
                    # resolve "the complex" to the most recent complex entity
                    if norm_text(obj) in ("complex", "the complex") and complexes:
                        obj = complexes[-1]["label"]
                    if norm_text(subj) in ("complex", "the complex") and complexes:
                        subj = complexes[-1]["label"]
                    # expression/transcription/secretion cues refine the relation
                    tail = sentence[v_abs_end:v_abs_end + 60].lower()
                    if kind == "activation" and re.search(r"\btranscription\b|\bexpression\b|\bpromoter\b", tail):
                        kind = "transcription"
                    elif kind == "activation" and re.search(r"\bsecretion\b|\bsecreted\b", tail):
                        kind = "secretion"
                    rels.append({"from_label": subj, "to_label": obj, "kind": kind,
                                 "label": vtext, "span": sp, "mode": "clause"})
                    for lbl in (subj, obj):
                        key = norm_text(lbl)
                        mentions.setdefault(key, []).append(
                            {"span": sp, "sentence": sentence, "start": v_abs_start,
                             "label": lbl})
                elif subj and prev_subject is None:
                    prev_subject = subj
    return rels, mentions, complexes


def entity_context(spans, label):
    ctx = []
    pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(label) + r"(?![A-Za-z0-9])", re.I)
    for sp in spans:
        if pat.search(sp["text"]):
            ctx.append(sp["text"])
    return " ".join(ctx[:12])


COMPARTMENT_CUE_RX = [(c, re.compile(p, re.I)) for c, p in COMPARTMENT_CUES]


def local_compartment(sentence, entity):
    """Compartment cues in the clause around one mention."""
    best = None
    for (cstart, cend) in clauses_of(sentence):
        if entity["start"] >= cstart and entity["start"] <= cend:
            window = sentence[cstart:cend]
            for comp, rx in COMPARTMENT_CUE_RX:
                if rx.search(window):
                    best = comp
                    break
            break
    if best is None:
        eend = entity.get("end", entity["start"] + len(str(entity.get("label", ""))))
        window = sentence[max(0, entity["start"] - 40):eend + 40]
        for comp, rx in COMPARTMENT_CUE_RX:
            if rx.search(window):
                best = comp
                break
    return best


def assign_compartments(entities, spans, mentions=None, relations=None):
    mentions = mentions or {}
    relations = relations or []
    label_by_id = {e.get("id"): e.get("label", "") for e in entities}
    receptor_binding = set()
    for r in relations:
        if r.get("kind") == "binding" and re.search(r"\bbind|\bbound\b", str(r.get("label", "")), re.I):
            a = r.get("from_label") or label_by_id.get(r.get("from"), "")
            b = r.get("to_label") or label_by_id.get(r.get("to"), "")
            for x, y in ((a, b), (b, a)):
                if re.search(r"receptor|RTK|GPCR|TGFBR|EGFR|NOTCH|INTEGRIN", str(x), re.I):
                    receptor_binding.add(norm_text(y))
    for e in entities:
        if e.get("compartment"):
            e["compartment_source"] = "declared"
            continue
        label = e["label"]
        low = norm_text(label)
        if re.search(r"receptor|RTK|GPCR|TGFBR|EGFR|NOTCH|integrin", label, re.I) and \
                not re.search(r"nuclear receptor", label, re.I):
            e["compartment"] = "plasma membrane"
            e["compartment_source"] = "type-rule"
            continue
        texts = " ".join(m.get("sentence", "") for m in mentions.get(low, []))
        # secreted ligands: extracellular unless the source says otherwise
        if low in receptor_binding or re.search(
                r"\b(?:IL-?\d+|TGF-?[βb]|TNF-?[αa]?|IFN-?[γg]?|VEGF|FGF|EGF|PDGF|IGF|"
                r"chemokine|cytokine)\b", label, re.I):
            e["compartment"] = "extracellular"
            e["compartment_source"] = "ligand-rule"
            continue
        # nuclear translocation / transcription factor activity
        if re.search(r"(?:translocat\w*|enters?|moves?|shuttles?|import\w*)\s+"
                     r"(?:in)?to\s+the\s+nucleus|nuclear\s+(?:translocation|localization)",
                     texts, re.I):
            e["compartment"] = "nucleus"
            e["compartment_source"] = "context"
            continue
        if e.get("type") == "complex" and re.search(r"\bnucle(?:us|ar)\b", texts, re.I):
            e["compartment"] = "nucleus"
            e["compartment_source"] = "context"
            continue
        counts = {}
        for m in mentions.get(low, []):
            c = local_compartment(m["sentence"], m)
            if c:
                counts[c] = counts.get(c, 0) + 1
        # transcription targets are nuclear genes
        if re.search(r"transcription|promoter|expression", texts, re.I) and \
                re.search(r"\b(?:gene|transcription|promoter)\b", texts, re.I):
            counts["nucleus"] = counts.get("nucleus", 0) + 2
        if counts:
            priority = {c: i for i, c in enumerate(COMPARTMENT_ORDER)}
            best = max(counts, key=lambda c: (counts[c], -priority.get(c, 99)))
            if best == "plasma membrane" and not re.search(
                    r"receptor|channel|transporter|transmembrane|anchor|GPI|integrin",
                    label + " " + texts, re.I):
                # a membrane mention usually describes the receptor, not its substrate
                counts.pop("plasma membrane", None)
                best = max(counts, key=lambda c: (counts[c], -priority.get(c, 99))) if counts else "cytoplasm"
                e["compartment_source"] = "context-downgraded"
            else:
                e["compartment_source"] = "context"
            e["compartment"] = best
        else:
            e["compartment"] = "cytoplasm"
            e["compartment_source"] = "assumed"
            e["compartment_assumed"] = True


def type_entities(entities, spans, mentions=None):
    mentions = mentions or {}
    for e in entities:
        if e.get("type_declared"):
            e["type_source"] = "declared"
            continue
        if e.get("type_source") == "relation-rule":
            continue
        ctx = " ".join(m["sentence"] for m in mentions.get(norm_text(e["label"]), []))
        if not ctx:
            ctx = entity_context(spans, e["label"])
        role = infer_role(e["label"], ctx)
        e["type"] = role
        if role == "protein" and re.search(r"receptor|transmembrane|RTK|GPCR",
                                           ctx + " " + e["label"], re.I):
            e["role_detail"] = "receptor"
        e["type_source"] = "context" if (PROTEIN_CUE.search(ctx) or GENE_CUE.search(ctx)
                                         or CELL_CUE.search(ctx) or DRUG_CUE.search(ctx)) else "default"
        if e["type_source"] == "default":
            e["type_assumed"] = True


def refine_types_by_location(ents, rels):
    """Use the compartment and the relation graph to separate genes/proteins.

    A mechanism figure shows the *acting* molecule.  An all-caps symbol at the
    plasma membrane or in the extracellular space is the protein, not the gene;
    a nuclear entity is a gene only when it is the target of a transcription
    relation or the label explicitly says gene/mRNA.
    """
    gene_targets = set()
    for r in rels or []:
        if str(r.get("kind", "")).lower() in ("transcription", "translation"):
            gene_targets.add(r.get("to"))
    for e in ents:
        if e.get("type_declared"):
            continue
        label = e.get("label", "")
        c = str(e.get("compartment") or "").lower()
        t = str(e.get("type") or "")
        if t == "complex":
            continue
        explicit_gene = bool(re.search(r"\b(?:gene|mRNA|transcript|promoter)\b",
                                       label, re.I))
        if c == "plasma membrane" and t != "drug":
            e["type"] = "protein"
            e["role_detail"] = "membrane receptor"
            e["type_source"] = "location"
        elif t == "gene" and c and c != "nucleus":
            e["type"] = "protein"
            e["type_source"] = "location"
        elif t == "gene" and c == "nucleus" and not explicit_gene \
                and e.get("id") not in gene_targets:
            e["type"] = "protein"
            e["type_source"] = "location"
        elif c == "nucleus" and t == "protein" and e.get("id") in gene_targets \
                and explicit_gene:
            e["type"] = "gene"
            e["type_source"] = "location"
    return ents


def build_from_text(spans, max_entities=40):
    mined, mentions, complexes = mine_relations(spans)
    mined = [r for r in mined if r["span"]["kind"] != "task"]
    deg = {}
    seen = set()
    rels = []
    for r in mined:
        key = (norm_text(r["from_label"]), norm_text(r["to_label"]), r["kind"])
        if key in seen:
            continue
        seen.add(key)
        rels.append(r)
        deg[norm_text(r["from_label"])] = deg.get(norm_text(r["from_label"]), 0) + 1
        deg[norm_text(r["to_label"])] = deg.get(norm_text(r["to_label"]), 0) + 1
    # add complex entities
    for c in complexes:
        key = norm_text(c["label"])
        deg[key] = deg.get(key, 0) + 1
        mentions.setdefault(key, [])
    labels = sorted(deg, key=lambda k: -deg[k])[:max_entities]
    display = {}
    for r in rels:
        for l in (r["from_label"], r["to_label"]):
            k = norm_text(l)
            if k in labels and k not in display:
                display[k] = l
    for c in complexes:
        k = norm_text(c["label"])
        if k in labels:
            display[k] = c["label"]
    ents = []
    for i, k in enumerate(labels, start=1):
        label = display.get(k, k)
        role = "complex" if any(norm_text(c["label"]) == k for c in complexes) else ROLE_DEFAULT
        src = {}
        first = (mentions.get(k) or [{}])[0]
        sp = first.get("span") or {}
        if sp.get("span_id"):
            src = {"doc": sp.get("doc"), "page": sp.get("page"), "block": sp.get("block"),
                   "quote": sp.get("text"), "span": sp.get("span_id"), "status": "verified"}
        e = {"id": f"E{i}", "label": label, "type": role,
             "type_declared": (role == "complex"), "aliases": [], "compartment": None,
             "source": src}
        if role == "complex":
            e["members_labels"] = next(c["members"] for c in complexes
                                       if norm_text(c["label"]) == k)
        ents.append(e)
    # merge a bare "X" into "X complex" when both exist
    merge_into = {}
    by_norm = {norm_text(e["label"]): e for e in ents}
    for e in ents:
        if e["label"].lower().endswith(" complex"):
            base = e["label"][:-len(" complex")].strip()
            b = by_norm.get(norm_text(base))
            if b and b["id"] != e["id"]:
                merge_into[b["id"]] = e["id"]
    if merge_into:
        kept = []
        for e in ents:
            if e["id"] in merge_into:
                continue
            kept.append(e)
        for r in rels:
            for k in ("from_label", "to_label"):
                pass
        ents = kept
    id_by = {norm_text(e["label"]): e["id"] for e in ents}
    relations = []
    merged_labels = {norm_text(next((x["label"] for x in ents if x["id"] == v), "")): v
                     for v in merge_into.values()} if merge_into else {}
    # map old endpoints to surviving entities by label
    all_label_to_id = {norm_text(e["label"]): e["id"] for e in ents}
    for r in rels:
        for k in ("from_label", "to_label"):
            lbl = r[k]
            if norm_text(lbl) in all_label_to_id:
                continue
            # the merged entity's base label maps to "<base> complex"
            base = norm_text(lbl) + " complex"
            if base in all_label_to_id:
                r[k] = next(e["label"] for e in ents if e["id"] == all_label_to_id[base])
    for j, r in enumerate(rels, start=1):
        a = id_by.get(norm_text(r["from_label"]))
        b = id_by.get(norm_text(r["to_label"]))
        if not a or not b or a == b:
            continue
        sp = r["span"]
        relations.append({
            "id": f"R{j}", "from": a, "to": b, "kind": r["kind"],
            "label": (r["label"] or r["kind"]).strip(),
            "source": {"doc": sp["doc"], "page": sp["page"], "block": sp["block"],
                       "quote": sp["text"], "span": sp["span_id"], "status": "verified"},
            "declared": False,
        })
    seen = set(); out = []
    for r in relations:
        key = (r["from"], r["to"], r["kind"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    # type hints from relation semantics: transcription/translation targets are genes
    for r in out:
        if r["kind"] in ("transcription", "translation"):
            for e in ents:
                if e["id"] == r["to"] and e["type"] == "protein":
                    e["type"] = "gene"
                    e["type_source"] = "relation-rule"
    # complex nodes: link subunits to the complex node (kept as one node,
    # so the functional unit can be an edge target; no duplicate group box)
    groups = []
    by_label = {norm_text(e["label"]): e["id"] for e in ents}
    next_id = len(out) + 1
    for ci, c in enumerate(complexes):
        cid = by_label.get(norm_text(c["label"]))
        members = [by_label.get(norm_text(m)) for m in c["members"]]
        members = [m for m in members if m and m != cid]
        if not cid or not members:
            continue
        csrc = next((e.get("source", {}) for e in ents if e["id"] == cid), {})
        for m in members:
            out.append({
                "id": f"R{next_id}", "from": m, "to": cid, "kind": "binding",
                "label": "subunit of",
                "source": dict(csrc), "declared": False,
            })
            next_id += 1
    return ents, out, groups, mentions


# ---------------------------------------------------------------------------
# charts
# ---------------------------------------------------------------------------
NUMLIKE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
ERR_COL = re.compile(r"(?:\b(?:sd|sem|se|ci|std|stdev|std\.?\s*dev|error|err|±)\b|"
                     r"(?:±|\+/-))", re.I)
N_COL = re.compile(r"^(?:n|N|count|n_samples|sample size)$", re.I)


def parse_number(x):
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", "")
    s = re.sub(r"[^\d.eE+\-]", "", s) if re.search(r"\d", s) else ""
    return safe_float(s)


def table_from_rows(rows, name="table", source=None):
    if not rows or len(rows) < 2:
        return None
    header = [str(h).strip() for h in rows[0]]
    if not any(header):
        return None
    body = rows[1:]
    cols = {}
    for j, h in enumerate(header):
        vals = [r[j] if j < len(r) else "" for r in body]
        numeric = [parse_number(v) for v in vals]
        n_num = sum(1 for v in numeric if v is not None)
        cols[h or f"col{j+1}"] = {"values": vals, "numeric": numeric,
                                   "is_numeric": n_num >= max(1, int(0.6 * len(vals)))}
    return {"name": name, "header": header, "rows": body, "columns": cols,
            "source": source or {}}


def tables_from_sources(sources):
    tables = []
    for d in sources.get("documents", []) or []:
        for t in d.get("tables", []) or []:
            rows = t.get("rows") or []
            tt = table_from_rows(rows, name=f"{d.get('name')}:{t.get('id')}",
                                 source={"doc": d.get("name"), "page": t.get("page"),
                                         "table": t.get("id")})
            if tt:
                tables.append(tt)
        if d.get("csv_rows"):
            tt = table_from_rows(d["csv_rows"], name=d.get("name"),
                                 source={"doc": d.get("name"), "page": 1, "table": "csv"})
            if tt:
                tables.append(tt)
    return tables


def chart_from_table(table, declared=None):
    if not table:
        return None
    declared = declared or {}
    header = table["header"]
    cols = table["columns"]
    x_name = declared.get("x") or declared.get("x_column")
    if x_name not in header:
        x_name = header[0]
    series_names = declared.get("series") or declared.get("y") or []
    if isinstance(series_names, str):
        series_names = [series_names]
    series_names = [s for s in series_names if s in cols]
    if not series_names:
        series_names = [h for h in header[1:]
                        if cols[h]["is_numeric"] and not ERR_COL.search(h) and not N_COL.match(h)]
    errors = {}
    for h in header:
        if ERR_COL.search(h) and cols[h]["is_numeric"]:
            base = re.split(r"\s*(?:SD|SEM|SE|CI|±|\+/-)", h, flags=re.I)[0].strip()
            for s in series_names:
                if base and (base.lower() in s.lower() or s.lower() in base.lower()):
                    errors[s] = h
                    break
    n_col = next((h for h in header if N_COL.match(h)), None)
    categories = [str(v) for v in cols[x_name]["values"]]
    series = []
    for s in series_names:
        vals = cols[s]["numeric"]
        ser = {"name": s, "values": vals}
        if s in errors:
            ser["errors"] = cols[errors[s]]["numeric"]
            ser["error_kind"] = (re.search(r"SEM|SE\b", errors[s], re.I) and "sem") or \
                                (re.search(r"CI", errors[s], re.I) and "ci") or "sd"
        series.append(ser)
    return {
        "table": table["name"], "source": table.get("source", {}),
        "type": declared.get("type") or declared.get("chart_type") or "bar_grouped",
        "x": x_name, "categories": categories, "series": series,
        "x_label": declared.get("x_label") or x_name,
        "y_label": declared.get("y_label") or (", ".join(series_names) if series_names else ""),
        "y_unit": declared.get("y_unit") or extract_unit(series_names[0] if series_names else ""),
        "show_legend": declared.get("show_legend", True),
        "show_n": bool(declared.get("show_n")) and bool(n_col),
        "n": [str(v) for v in cols[n_col]["values"]] if (n_col and declared.get("show_n")) else None,
        "significance": declared.get("significance") or [],
    }


def extract_unit(colname):
    m = re.search(r"[\(\[]\s*([^\)\]]{1,20})\s*[\)\]]", str(colname))
    return m.group(1).strip() if m else ""


# ---------------------------------------------------------------------------
# edit cases
# ---------------------------------------------------------------------------
def find_svg_materials(case, materials):
    svgs = [m for m in materials if str(m).lower().endswith(".svg")]
    return svgs


def extract_edits(case, objects, task_text):
    ops = []
    for name, obj in objects:
        for _, d in iter_dicts(obj):
            for k in ("edits", "ops", "operations", "patch", "changes", "modifications"):
                v = d.get(k)
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    ops.extend(v)
                elif isinstance(v, dict):
                    # {"id": {"text": "..."}} legacy map
                    for eid, spec in v.items():
                        if isinstance(spec, dict):
                            op = dict(spec)
                            op.setdefault("id", eid)
                            op.setdefault("op", "set_text" if "text" in spec else "set_attr")
                            ops.append(op)
    if not ops and task_text:
        term = r"[A-Za-z0-9][\w\-\u03b1-\u03c9]*(?:\s+[A-Za-z0-9][\w\-\u03b1-\u03c9]*){0,2}"
        seen = set()
        for rx in (
            re.compile(r"(?:change|rename|set|update)\s+(?:the\s+)?(?:label|text|title|name)?"
                       r"\s*(?:of\s+)?[\"“']?(" + term + r")[\"”']?\s+(?:to|into)\s+"
                       r"[\"“']?(" + term + r")", re.I),
            re.compile(r"replace\s+[\"“']?(" + term + r")[\"”']?\s+with\s+"
                       r"[\"“']?(" + term + r")", re.I),
        ):
            for m in rx.finditer(task_text):
                old = m.group(1).strip(); new = m.group(2).strip()
                old = re.sub(r"^(?:the|a|an)\s+", "", old, flags=re.I)
                if (old.lower(), new.lower()) in seen or old.lower() == new.lower():
                    continue
                seen.add((old.lower(), new.lower()))
                ops.append({"op": "replace_text", "old": old, "new": new})
    return ops


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def discover_workorders(input_dir):
    """All JSON files under the input tree except case.json/task.json."""
    out = []
    p = Path(input_dir)
    if not p.exists():
        return out
    for f in sorted(p.rglob("*.json")):
        if f.name.lower() in ("case.json", "task.json"):
            continue
        try:
            out.append((str(f), read_json(f)))
        except Exception:
            continue
    return out


def compile_plan(case, sources, workorders, task_text, input_dir):
    spans = collect_spans(sources, task_text)
    objects = [("case.json", case)] + [(os.path.basename(n), o) for n, o in workorders]
    decl = collect_declared(case, objects)

    chart_decl = None
    for _, obj in objects:
        for _, d in iter_dicts(obj):
            for k in ("chart", "plot", "chart_spec"):
                v = d.get(k)
                if isinstance(v, dict) and (v.get("series") or v.get("type") or v.get("data")):
                    chart_decl = v
                    break
            if chart_decl:
                break
        if chart_decl:
            break

    tables = tables_from_sources(sources)
    chart = None
    if chart_decl:
        ser = chart_decl.get("series")
        inline = isinstance(ser, list) and ser and isinstance(ser[0], dict) \
            and ("values" in ser[0] or "data" in ser[0])
        if inline:
            chart = dict(chart_decl)
        elif tables:
            chart = chart_from_table(tables[0], chart_decl)
        elif isinstance(ser, list) and ser:
            chart = dict(chart_decl)
    elif tables:
        chart = chart_from_table(tables[0], None)

    mode = str(case.get("mode") or "").lower()
    svgs = find_svg_materials(case, guess_material_paths(case, Path(input_dir)))
    task_low = (task_text or "").lower()
    edit_requested = mode in ("edit", "modify", "revision") or bool(
        svgs and re.search(r"\b(edit|modify|change|replace|update|redraw the supplied|"
                           r"source-preserving)\b", task_low))
    edits = extract_edits(case, objects, task_text)

    # focus on the requested figure caption when the task names one
    fig_m = re.search(r"(?:figure|fig\.?)\s*(\d+[A-Za-z]?)", task_text or "", re.I)
    fig_no = fig_m.group(1) if fig_m else None
    cap_spans = [sp for sp in spans if sp.get("kind") == "caption"]
    focus_caps = []
    if fig_no:
        # A caption is split into sentences; "Figure 3." is only the first.
        # Include every sentence of the caption block(s) that name Figure N.
        cap_blocks = {sp.get("block") for sp in cap_spans
                      if re.search(r"(?:figure|fig\.?)\s*" + re.escape(fig_no)
                                   + r"\b", sp["text"], re.I)}
        if cap_blocks:
            focus_caps = [sp for sp in cap_spans if sp.get("block") in cap_blocks]
    elif cap_spans:
        focus_caps = list(cap_spans)

    def noisy(sp):
        t = sp.get("text", "").strip()
        if not t:
            return True
        if re.match(r"^(?:abstract|keywords?)\b", t, re.I):
            return True
        if re.search(r"signalling drives|signaling drives", t, re.I):
            return True
        return False

    mentions = {}
    if edit_requested and svgs and not decl:
        ents, rels, groups = [], [], []
        title = case.get("title") or ""
        origin = "edit"
    elif decl:
        built = build_from_declared(decl, spans)
        ents, rels, groups = built["entities"], built["relations"], built["groups"]
        title = built.get("title") or case.get("title") or ""
        origin = "declared:" + built.get("source_path", "")
        for e in ents:
            mentions.setdefault(norm_text(e["label"]), []).append(
                {"span": spans[0] if spans else {"kind": "declared"}, "sentence": "",
                 "start": 0, "label": e["label"]})
    else:
        keep = [sp for sp in spans if not noisy(sp)]
        if focus_caps:
            cap_labels = set()
            tmp, _, _, _ = build_from_text(focus_caps)
            for e in tmp:
                cap_labels.add(norm_text(e["label"]))

            def off_topic(section):
                s = (section or "").lower()
                return any(k in s for k in ("abstract", "introduction", "discussion",
                                            "conclusion", "acknowledg", "reference",
                                            "bibliograph", "supplement"))

            def relevant(sp):
                if sp in focus_caps:
                    return True
                if sp.get("kind") == "task":
                    return False
                if off_topic(sp.get("section")):
                    return False
                return any(norm_text(l) in sp["norm"] for l in cap_labels)

            focused = [sp for sp in keep if relevant(sp)]
            # if the caption/Results do not give enough material, fall back
            # rather than producing an empty figure
            if len(focused) >= 3:
                keep = focused
        ents, rels, groups, mentions = build_from_text(keep)
        title = case.get("title") or ""
        origin = "mined"

    if not ents and tables:
        origin = "chart-only"

    # enrich / type entities from source context
    type_entities(ents, spans, mentions)
    assign_compartments(ents, spans, mentions, rels)
    refine_types_by_location(ents, rels)

    # if a chart-only case also has a declared figure, keep both (composite)
    plan = {
        "schema": "biopath.plan/1.0",
        "created_at": now_utc_iso(),
        "case_id": str(case.get("case_id") or case.get("caseId") or case.get("id") or "case"),
        "title": title,
        "mode": "edit" if edit_requested and svgs else "generate",
        "origin": origin,
        "entities": ents,
        "relations": rels,
        "groups": groups,
        "compartments": compartment_groups(ents),
        "chart": chart,
        "edits": edits,
        "svg_source": svgs[0] if svgs else None,
        "spans": spans,
        "warnings": [],
        "curation": {"state": "auto" if origin.startswith("mined") else "declared"},
    }
    if not ents and not chart and origin != "edit":
        plan["warnings"].append("NO_CONTENT: no entities/relations and no chart data could be extracted")
    if origin == "mined":
        plan["warnings"].append("AUTO_MINED: entities/relations were auto-extracted; verify against the source spans")
    # assignments of declared relations referencing missing entities
    ids = {e["id"] for e in ents}
    for r in rels:
        if r["from"] not in ids or r["to"] not in ids:
            plan["warnings"].append(f"REL_ENDPOINT_MISSING: {r['id']} {r['from']}->{r['to']}")
    enrich_plan(plan)
    return plan


# ---------------------------------------------------------------------------
# evidence enrichment: every arrow cites a sentence; direction re-audited
# ---------------------------------------------------------------------------
def _span_for_pair(spans, a, b):
    fv = label_variants(a.get("label", ""), a.get("aliases") or [])
    tv = label_variants(b.get("label", ""), b.get("aliases") or [])
    best = None
    for sp in spans:
        if sp.get("kind") == "task":
            continue
        sent = sp.get("text", "")
        ma, mb = find_mentions(sent, fv), find_mentions(sent, tv)
        if ma and mb:
            dist = min(abs(x[0] - y[0]) for x in ma for y in mb)
            if best is None or dist < best[0]:
                best = (dist, sp)
    return best[1] if best else None


def _span_for_entity(spans, e):
    vv = label_variants(e.get("label", ""), e.get("aliases") or [])
    for sp in spans:
        if sp.get("kind") == "task":
            continue
        if find_mentions(sp.get("text", ""), vv):
            return sp
    return None


def _quote_offsets(span, quote):
    if not span or not quote:
        return None, None
    raw = span.get("text", "") or ""
    q = str(quote).strip()
    i = raw.lower().find(q.lower())
    if i >= 0:
        return i, i + len(q)
    nr, nq = norm_text(raw), norm_text(q)
    j = nr.find(nq)
    if j >= 0:
        return j, j + len(nq)
    return None, None


def _bind_span(src, sp):
    src["quote"] = sp.get("text", "")
    src["span"] = sp.get("span_id")
    src["doc"] = sp.get("doc")
    src["page"] = sp.get("page")
    src["block"] = sp.get("block")


def enrich_plan(plan):
    """Anchor every entity/edge to a verbatim sentence and audit every arrow.

    - a missing quote is auto-anchored to the best sentence containing the
      element (recorded as ``auto_anchored``, never silently invented);
    - every arrow is re-read against its sentence; auto-mined arrows whose
      endpoints are reversed are swapped, and loss-of-function phrasing flips
      the effective relation kind;
    - arrows with no supporting sentence are marked ``unverified``/``unsourced``
      and will be drawn as unknown, not as an unsupported claim.
    """
    spans = plan.get("spans") or []
    by_id = {s.get("span_id"): s for s in spans}
    ents = {e.get("id"): e for e in plan.get("entities", []) or []}
    curated = (plan.get("curation") or {}).get("state") == "curated"
    audit_log = []

    for e in plan.get("entities", []) or []:
        src = e.setdefault("source", {})
        if not src.get("span") and src.get("span") not in by_id:
            pass
        if not src.get("quote"):
            sp = _span_for_entity(spans, e)
            if sp:
                _bind_span(src, sp)
                src["status"] = "auto_anchored"
        sp = by_id.get(src.get("span"))
        s, en = _quote_offsets(sp, src.get("quote")) if sp else (None, None)
        if s is not None:
            src["quote_start"], src["quote_end"] = s, en
        if src.get("quote") and not src.get("status"):
            src["status"] = "verified" if sp else "declared"
        if not src.get("quote"):
            src["status"] = "unsourced"

    for r in plan.get("relations", []) or []:
        src = r.setdefault("source", {})
        a, b = ents.get(r.get("from"), {}), ents.get(r.get("to"), {})
        if not src.get("quote"):
            sp = _span_for_pair(spans, a, b)
            if sp:
                _bind_span(src, sp)
                src["status"] = "auto_anchored"
        sp = by_id.get(src.get("span"))
        s, en = _quote_offsets(sp, src.get("quote")) if sp else (None, None)
        if s is not None:
            src["quote_start"], src["quote_end"] = s, en

        rec = audit_relation(
            src.get("quote", ""), a.get("label", ""), b.get("label", ""),
            r.get("kind"), aliases=(a.get("aliases") or []) + (b.get("aliases") or []),
            from_aliases=a.get("aliases") or [], to_aliases=b.get("aliases") or [])
        rec["from"], rec["to"] = r.get("from"), r.get("to")
        rec["edge_id"] = r.get("id")

        if rec["status"] == "corrected" and not curated:
            r["from"], r["to"] = r.get("to"), r.get("from")
            rec["status"] = "corrected_applied"
            rec["notes"].append("endpoints swapped to match the source sentence")
        if rec.get("polarity_flip") and rec.get("effective_kind") \
                and rec["effective_kind"] != r.get("kind") and not curated:
            r["kind_original"] = r.get("kind")
            r["kind"] = rec["effective_kind"]
            rec["notes"].append(
                f"relation kind changed {r['kind_original']} -> {r['kind']} "
                "(loss-of-function phrasing)")
        r["direction_audit"] = rec
        st = rec["status"]
        r["evidence_state"] = {
            "verified": "verified", "corrected_applied": "verified",
            "corrected": "reversed", "unverified": "unverified",
            "not_in_quote": "unsupported", "no_quote": "unsourced",
        }.get(st, "unverified")
        if r["evidence_state"] != "verified":
            src["status"] = r["evidence_state"]
        elif not src.get("status"):
            src["status"] = "verified"
        if r["evidence_state"] != "verified":
            audit_log.append(rec)

    route_receptor_mediated(plan)

    plan["direction_audit"] = audit_log
    if audit_log:
        counts = {}
        for rec in audit_log:
            counts[rec["status"]] = counts.get(rec["status"], 0) + 1
        plan.setdefault("warnings", []).append(
            "DIRECTION_AUDIT: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            + " (see plan.direction_audit; unverified arrows are drawn as unknown)")
    return plan


def route_receptor_mediated(plan):
    """Route ligand -> intracellular activation through a bound membrane receptor.

    ``TGF-beta binds TGFBR2 ... and activates SMAD3`` is often drawn as a direct
    ligand -> SMAD3 arrow, which is topologically wrong: the receptor is the
    transducer.  When the same sentence binds a plasma-membrane receptor, the
    direct activation edge is *superseded* by an explicitly inferred
    receptor -> target edge (dashed, "?").  The literal edge is retained in the
    plan with ``superseded_by`` so the derivation stays auditable.

    Only activation edges from non-drug extracellular entities are routed, and
    only when exactly one membrane receptor is bound in the quoted sentence.
    """
    ents = {e.get("id"): e for e in plan.get("entities", []) or []}
    rels = plan.get("relations", []) or []
    membrane = {i for i, e in ents.items()
                if (e.get("compartment") or "").lower() == "plasma membrane"}
    bind = set()
    for r in rels:
        if str(r.get("kind", "")).lower() in ("binding", "association"):
            bind.add((r.get("from"), r.get("to")))
            bind.add((r.get("to"), r.get("from")))
    existing = {(r.get("from"), r.get("to"), r.get("kind")) for r in rels}
    verified_pair = {(r.get("from"), r.get("to")) for r in rels
                     if r.get("evidence_state") == "verified"
                     and str(r.get("kind", "")).lower() in
                     ("activation", "phosphorylation", "ubiquitination",
                      "regulation", "transport", "transcription")}
    additions = []
    for r in rels:
        if str(r.get("kind", "")).lower() != "activation":
            continue
        f, t = ents.get(r.get("from")), ents.get(r.get("to"))
        if not f or not t:
            continue
        if (f.get("compartment") or "") != "extracellular":
            continue
        if str(f.get("type") or "").lower() == "drug":
            continue
        if (t.get("compartment") or "") in ("extracellular", "plasma membrane"):
            continue
        quote = (r.get("source") or {}).get("quote", "") or ""
        cands = []
        for m in membrane:
            if (r.get("from"), m) not in bind:
                continue
            if not find_mentions(quote, label_variants(ents[m].get("label", ""),
                                                       ents[m].get("aliases") or [])):
                continue
            cands.append(m)
        if len(cands) != 1:
            continue
        m = cands[0]
        if (m, r.get("to"), r.get("kind")) in existing:
            continue
        if (m, r.get("to")) in verified_pair:
            # a verified mechanistic edge already connects receptor -> target
            r["superseded_by"] = None
            r["evidence_state"] = "superseded"
            r["superseded_reason"] = (
                f"literal ligand->target edge superseded by the verified "
                f"{ents[m].get('label')}->{t.get('label')} edge in the same source")
            plan.setdefault("warnings", []).append(
                f"ROUTED_VIA_RECEPTOR: {r.get('id')} superseded by verified "
                f"receptor->target edge via {ents[m].get('label')}")
            continue
        new = {
            "id": str(r.get("id")) + "r",
            "from": m, "to": r.get("to"), "kind": r.get("kind"),
            "label": r.get("label") or "activation",
            "source": dict(r.get("source") or {}),
            "declared": False,
            "evidence_state": "inferred",
            "derivation": (
                "receptor-mediated routing: the source states that "
                f"{f.get('label')} binds the membrane receptor "
                f"{ents[m].get('label')} and that {f.get('label')} "
                f"{r.get('kind')}s {t.get('label')}; the arrow is routed "
                f"through {ents[m].get('label')} and flagged as inferred"),
            "direction_audit": {"status": "inferred",
                                "notes": ["receptor-mediated routing; direct "
                                          "ligand->target edge superseded"]},
        }
        r["superseded_by"] = new["id"]
        r["evidence_state"] = "superseded"
        additions.append(new)
        plan.setdefault("warnings", []).append(
            f"ROUTED_VIA_RECEPTOR: {r.get('id')} {f.get('label')}->{t.get('label')} "
            f"routed through {ents[m].get('label')} (inferred edge {new['id']})")
    if additions:
        plan["relations"].extend(additions)
    return additions


def compartment_groups(ents):
    used = {}
    for e in ents:
        c = e.get("compartment") or "cytoplasm"
        used.setdefault(c, []).append(e["id"])
    order = [c for c in COMPARTMENT_ORDER if c in used] + \
            [c for c in used if c not in COMPARTMENT_ORDER]
    return [{"id": "cmp-" + slug(c), "label": COMPARTMENT_LABEL.get(c, c.title()),
             "compartment": c, "members": used[c], "order": i}
            for i, c in enumerate(order)]


def plan_to_spec(plan, spec_out):
    """Convert the semantic plan into the renderer's figure spec."""
    ents = plan.get("entities", [])
    rels = plan.get("relations", [])
    comps = plan.get("compartments", [])
    if plan.get("chart") and not ents:
        spec = {"schema_version": "2.0",
                "figure_id": plan.get("case_id", "figure"),
                "kind": "chart",
                "title": plan.get("title") or "",
                "canvas": {"width": 1400, "height": 900, "background": "#FFFFFF",
                           "units_per_inch": 100},
                "style": {"font_family": "DejaVu Sans, Noto Sans CJK SC, WenQuanYi Zen Hei, Liberation Sans, sans-serif", "base_font_size": 20,
                          "title_font_size": 28, "legend_font_size": 16},
                "layers": [{"id": "layer-main", "z": 1},
                           {"id": "layer-legend", "z": 9}],
                "chart": plan["chart"], "data": plan["chart"],
                "legend": [], "nodes": [], "edges": [],
                "provenance": {"origin": plan.get("origin"),
                               "spans": [s["span_id"] for s in plan.get("spans", [])][:200]}}
        write_json(spec_out, spec)
        return spec
    spec = {
        "schema_version": "2.0",
        "figure_id": plan.get("case_id", "figure"),
        "kind": "schematic",
        "title": plan.get("title") or "",
        "mode": plan.get("mode", "generate"),
        "canvas": {"width": 1500, "height": 950, "background": "#FFFFFF",
                   "units_per_inch": 100},
        "style": {"font_family": "DejaVu Sans, Noto Sans CJK SC, WenQuanYi Zen Hei, Liberation Sans, sans-serif", "base_font_size": 18,
                  "title_font_size": 26, "legend_font_size": 15},
        "layers": [{"id": "layer-compartments", "z": 1},
                   {"id": "layer-edges", "z": 3},
                   {"id": "layer-nodes", "z": 4},
                   {"id": "layer-labels", "z": 6},
                   {"id": "layer-legend", "z": 9}],
        "compartments": comps,
        "groups": plan.get("groups", []),
        "nodes": [{
            "id": e["id"], "label": e["label"], "role": e.get("type", "protein"),
            "compartment": e.get("compartment"),
            "aliases": e.get("aliases", []),
            "source": e.get("source", {}),
            "type_source": e.get("type_source"),
            "panel": e.get("panel"),
        } for e in ents],
        "edges": [{
            "id": r["id"], "from": r["from"], "to": r["to"], "kind": r["kind"],
            "label": r.get("label", ""),
            "source": r.get("source", {}),
            "evidence_state": r.get("evidence_state", "verified"),
            "direction_audit": r.get("direction_audit"),
            "kind_original": r.get("kind_original"),
            "declared": bool(r.get("declared")),
        } for r in rels if r.get("evidence_state") != "superseded"],
        "chart": plan.get("chart"),
        "legend": [],
        "provenance": {"origin": plan.get("origin"),
                       "spans": [s["span_id"] for s in plan.get("spans", [])][:200]},
    }
    if plan.get("chart") and ents:
        spec["kind"] = "composite"
    write_json(spec_out, spec)
    return spec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--spec-out")
    ap.add_argument("--task")
    ap.add_argument("--input-dir", default=None)
    ap.add_argument("--plan", default=None)
    args = ap.parse_args()
    if args.plan:
        plan = read_json(args.plan)
        if plan.get("spans"):
            enrich_plan(plan)
        spec = plan_to_spec(plan, args.spec_out or str(Path(args.out).with_suffix(".spec.json")))
        print(json.dumps({"ok": True, "spec": args.spec_out,
                          "nodes": len(spec.get("nodes", [])),
                          "edges": len(spec.get("edges", []))}, ensure_ascii=False))
        return
    case = read_json(args.case)
    sources = read_json(args.sources)
    input_dir = args.input_dir or str(Path(args.case).parent)
    task_text = Path(args.task).read_text(encoding="utf-8", errors="replace") if args.task and Path(args.task).is_file() else ""
    workorders = discover_workorders(input_dir)
    plan = compile_plan(case, sources, workorders, task_text, input_dir)
    ensure_dir(Path(args.out).parent)
    write_json(args.out, plan)
    spec = plan_to_spec(plan, args.spec_out or str(Path(args.out).with_name("figure_spec.json")))
    print(json.dumps({
        "ok": True, "plan": args.out, "spec": args.spec_out or "figure_spec.json",
        "origin": plan.get("origin"), "entities": len(plan.get("entities", [])),
        "relations": len(plan.get("relations", [])),
        "chart": bool(plan.get("chart")), "mode": plan.get("mode"),
        "warnings": plan.get("warnings", [])[:10],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
