#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bp_ingest -- inventory case materials, extract their text, and surface
mechanism-sentence candidates for human/LLM confirmation.

The candidate extractor is deliberately conservative: it only proposes leads
with sentence-level locators, negation flags and confidence. It never turns a
candidate into a figure edge by itself.
"""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from bp_core import (load_json, save_json, sha256_file, now_iso, esc, slug,
                     get_any, as_list, refs_to_list)

FILE_KEYS = {
    "materials", "material", "files", "file", "inputs", "input", "attachments",
    "attachment", "resources", "resource", "sources", "source_files", "data",
    "data_files", "dataset", "datasets", "tables", "table", "figures", "figure",
    "pdf", "pdfs", "image", "images", "supplementary", "supplement", "documents",
    "document", "artifacts", "assets", "paths", "path", "file_path", "filepath",
}

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".tex", ".xml", ".html", ".htm"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".svg"}
PDF_EXTS = {".pdf"}
TABLE_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".jsonl"}


def _kind_for(path):
    ext = Path(path).suffix.lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in TABLE_EXTS:
        return "table"
    if ext in TEXT_EXTS:
        return "text"
    if ext in (".docx",):
        return "docx"
    if ext in (".zip",):
        return "archive"
    return "other"


def _walk_refs(obj, found, depth=0):
    if depth > 8:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in FILE_KEYS:
                _add_refs(value, found)
            if isinstance(value, (dict, list)):
                _walk_refs(value, found, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _walk_refs(item, found, depth + 1)


def _add_refs(value, found):
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for key in ("path", "file", "filepath", "file_path", "href", "name", "url", "local_path"):
            if isinstance(value.get(key), str):
                found.append(value[key])
                break
        for key in ("files", "materials", "items"):
            if isinstance(value.get(key), list):
                for item in value[key]:
                    _add_refs(item, found)
    elif isinstance(value, list):
        for item in value:
            _add_refs(item, found)


def _resolve(path_str, base_dirs):
    p = Path(path_str)
    if p.is_absolute() and p.exists():
        return p
    for base in base_dirs:
        cand = Path(base) / path_str
        if cand.exists():
            return cand
    return None


def collect_materials(case, case_path):
    base_dirs = [case_path.parent, Path("/input"), Path("/app/work"), Path.cwd()]
    found = []
    _walk_refs(case, found)
    # scan the input directory (actual files are the source of truth)
    for base in [case_path.parent, Path("/input")]:
        if base.exists():
            for p in sorted(base.rglob("*")):
                if p.is_file() and p.suffix.lower() not in (".pyc",):
                    found.append(str(p))
    resolved, seen = [], set()
    for item in found:
        if not isinstance(item, str) or not item.strip():
            continue
        if item.startswith(("http://", "https://")):
            continue
        p = _resolve(item.strip(), base_dirs)
        if not p or not p.is_file():
            continue
        if p.name in ("case.json", "task.md", "INSTRUCTIONS.md", "run.json", "challenge.json"):
            continue
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        resolved.append(p)
    return resolved


def _run(cmd, timeout=120):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.returncode, out.stdout or "", out.stderr or ""
    except Exception as exc:
        return 1, "", str(exc)


def pdf_text(path):
    """Return (text, page_count, method, warnings)."""
    warnings = []
    if shutil.which("pdftotext"):
        code, out, err = _run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"])
        if code == 0 and out.strip():
            pages = out.count("\f") + (0 if out.endswith("\f") else 1)
            return out, pages, "pdftotext", warnings
        if err:
            warnings.append("pdftotext: " + err.strip()[:200])
    for mod, method in (("pypdf", "pypdf"), ("PyPDF2", "PyPDF2"), ("fitz", "PyMuPDF")):
        try:
            if mod == "fitz":
                import fitz  # type: ignore
                doc = fitz.open(str(path))
                text = "\n\f\n".join(page.get_text() for page in doc)
                return text, doc.page_count, method, warnings
            module = __import__(mod)
            reader = module.PdfReader(str(path))
            chunks = []
            for page in reader.pages:
                try:
                    chunks.append(page.extract_text() or "")
                except Exception:
                    chunks.append("")
            text = "\n\f\n".join(chunks)
            if text.strip():
                return text, len(reader.pages), method, warnings
        except Exception as exc:
            warnings.append("%s: %s" % (method, str(exc)[:160]))
    if shutil.which("tesseract"):
        warnings.append("no embedded PDF text; OCR not attempted automatically at ingest "
                        "(render pages first, then run OCR on the images)")
    return "", 0, "none", warnings


def image_ocr(path):
    warnings = []
    if shutil.which("tesseract"):
        for lang in ("eng+chi_sim", "eng", "chi_sim"):
            code, out, err = _run(["tesseract", str(path), "stdout", "-l", lang], timeout=180)
            if code == 0 and out.strip():
                return out, "tesseract:" + lang, warnings
        warnings.append("tesseract produced no text")
    else:
        warnings.append("tesseract not installed; OCR unavailable - inspect the image visually")
    return "", "none", warnings


def table_text(path):
    warnings = []
    ext = path.suffix.lower()
    try:
        if ext in (".csv", ".tsv", ".txt"):
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
            try:
                dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",\t;|")
                delim = dialect.delimiter
            except Exception:
                delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
            lines = ["\t".join(r) for r in rows]
            return "\n".join(lines), "csv", warnings
        if ext == ".jsonl":
            lines = []
            for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                if line.strip():
                    try:
                        lines.append(json.dumps(json.loads(line), ensure_ascii=False))
                    except Exception:
                        lines.append(line)
            return "\n".join(lines), "jsonl", warnings
        if ext == ".xlsx":
            return xlsx_text(path)
        if ext == ".xls":
            warnings.append("legacy .xls requires external conversion (e.g. libreoffice); "
                            "values not extracted at ingest")
    except Exception as exc:
        warnings.append(str(exc)[:200])
    return "", "none", warnings


def xlsx_text(path):
    warnings = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            shared = []
            if "xl/sharedStrings.xml" in names:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                for si in root.findall(ns + "si"):
                    shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
            sheets = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
            out_lines = []
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            for sheet in sheets:
                out_lines.append("### " + sheet)
                root = ET.fromstring(zf.read(sheet))
                for row in root.iter(ns + "row"):
                    values = []
                    for cell in row.findall(ns + "c"):
                        v = cell.find(ns + "v")
                        val = v.text if v is not None else ""
                        if cell.get("t") == "s" and val:
                            try:
                                val = shared[int(val)]
                            except Exception:
                                pass
                        values.append(val or "")
                    if any(v.strip() for v in values):
                        out_lines.append("\t".join(values))
            return "\n".join(out_lines), "xlsx", warnings
    except Exception as exc:
        warnings.append("xlsx parse: " + str(exc)[:160])
    return "", "none", warnings


def docx_text(path):
    warnings = []
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        text = re.sub(r"<[^>]+>", "", xml)
        return text, "docx", warnings
    except Exception as exc:
        warnings.append(str(exc)[:160])
    return "", "none", warnings


def extract_text(path, kind):
    if kind == "pdf":
        return pdf_text(path)
    if kind == "image":
        return image_ocr(path)
    if kind == "table":
        return table_text(path)
    if kind == "docx":
        return docx_text(path)
    if kind == "text":
        try:
            return path.read_text(encoding="utf-8-sig", errors="replace"), "text", []
        except Exception as exc:
            return "", "none", [str(exc)[:160]]
    return "", "none", ["unsupported material type; not parsed at ingest"]


def case_id_from(case, case_path):
    for key in ("case_id", "id", "case", "name", "task_id"):
        value = case.get(key) if isinstance(case, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "case-" + sha256_file(case_path)[:8]


def cmd_ingest(case_path, task_path, out_path, work_dir):
    case_path = Path(case_path)
    work_dir = Path(work_dir)
    text_dir = work_dir / "text"
    text_dir.mkdir(parents=True, exist_ok=True)
    case = load_json(case_path, {})
    task_text = ""
    if task_path and Path(task_path).exists():
        task_text = Path(task_path).read_text(encoding="utf-8", errors="replace")
    materials = collect_materials(case, case_path)
    records = []
    warnings = []
    for i, path in enumerate(materials, 1):
        kind = _kind_for(path)
        ref = "M%d" % i
        text, method, warns = extract_text(path, kind)
        rel = None
        try:
            rel = str(path.relative_to(case_path.parent))
        except Exception:
            rel = str(path)
        text_path = None
        if text:
            text_path = text_dir / (ref + ".txt")
            text_path.write_text(text, encoding="utf-8")
        record = {
            "ref": ref,
            "path": str(path.resolve()),
            "rel_path": rel,
            "name": path.name,
            "kind": kind,
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
            "extraction": method,
            "text_chars": len(text),
            "text_path": str(text_path) if text_path else None,
            "preview": text[:1200] if text else "",
            "warnings": warns,
        }
        if kind == "pdf":
            record["pages"] = (text.count("\f") + 1) if text else 0
        records.append(record)
        for w in warns:
            warnings.append("%s (%s): %s" % (ref, path.name, w))
    ingest = {
        "schema": "biopath-ingest/1.0",
        "generator": "biopath-fig",
        "created_utc": now_iso(),
        "case_id": case_id_from(case, case_path),
        "case_path": str(case_path.resolve()),
        "task_path": str(Path(task_path).resolve()) if task_path and Path(task_path).exists() else None,
        "task_text": task_text,
        "case": case,
        "materials": records,
        "evidence_index": {r["ref"]: {"name": r["name"], "kind": r["kind"],
                                      "pages": r.get("pages"), "text_chars": r["text_chars"]}
                           for r in records},
        "warnings": warnings,
        "install_note": ("Only the files listed above were found. Text extraction methods are "
                         "recorded per material; empty text means the source must be inspected "
                         "visually (image/scan) or converted with an external tool."),
    }
    save_json(out_path, ingest)
    return ingest


# ----------------------------------------------------------------------------
# Candidate relation extraction (leads only, never automatic figure edges)
# ----------------------------------------------------------------------------

TRIGGERS = [
    ("activation", r"\b(activates?|activated|activation|promotes?|promoted|promotion|"
                   r"induces?|induced|induction|stimulates?|stimulated|stimulation|"
                   r"enhances?|enhanced|upregulates?|upregulated|upregulation|"
                   r"increases?|increased|drives?|positive(?:ly)? regulates?)\b"),
    ("inhibition", r"\b(inhibits?|inhibited|inhibition|suppresses?|suppressed|suppression|"
                   r"represses?|repressed|repression|reduces?|reduced|decreases?|decreased|"
                   r"blocks?|blocked|attenuates?|attenuated|downregulates?|downregulated|"
                   r"downregulation|negative(?:ly)? regulates?)\b"),
    ("binding", r"\b(binds?|bound|binding|interacts?|interacted|interaction|associates?|"
                r"associated|complex(?:es)? with|forms? a complex)\b"),
    ("phosphorylation", r"\b(phosphorylates?|phosphorylated|phosphorylation)\b"),
    ("ubiquitination", r"\b(ubiquitinates?|ubiquitinated|ubiquitination|ubiquitylates?|ubiquitylation)\b"),
    ("transport", r"\b(transports?|transported|transport|translocates?|translocated|"
                  r"translocation|imports?|imported|exports?|exported|secretes?|secreted|"
                  r"releases?|released|traffics?|trafficking)\b"),
    ("recruitment", r"\b(recruits?|recruited|recruitment)\b"),
    ("transcription", r"\b(transcribes?|transcribed|transcription|mRNA expression)\b"),
    ("translation", r"\b(translates?|translated|translation|protein synthesis)\b"),
    ("activation", r"(激活|促进|诱导|增强|上调|升高|增加)"),
    ("inhibition", r"(抑制|下调|阻断|减弱|降低|减少|拮抗)"),
    ("binding", r"(结合|相互作用|互作|形成复合物|结合于)"),
    ("phosphorylation", r"(磷酸化)"),
    ("ubiquitination", r"(泛素化)"),
    ("transport", r"(转运|易位|转位|入核|出核|分泌|释放)"),
    ("recruitment", r"(募集|招募)"),
    ("transcription", r"(转录)"),
    ("translation", r"(翻译)"),
]

NEGATION = re.compile(r"\b(not|no|never|fails? to|failed to|unable to|without|"
                      r"does not|did not|is not|are not|cannot|can't)\b|不|未|无法|没有|不能", re.I)

STOPWORDS = {"DNA", "RNA", "ATP", "GTP", "ADP", "AMP", "NAD", "FAD", "FIG", "FIGURE",
             "TABLE", "WT", "KO", "KD", "SD", "SEM", "CI", "PCR", "WB", "IP", "MRNA",
             "PBS", "BSA", "EDTA", "SDS", "PAGE", "HOUR", "MIN", "DAY", "DAYS", "ALL",
             "AND", "THE", "FOR", "WITH", "FROM", "THIS", "THAT", "CELL", "CELLS",
             "HUMAN", "MOUSE", "MICE", "RAT", "PMID", "DOI", "NS", "N", "P", "A",
             "B", "C", "D", "E", "F", "G", "H", "I", "V", "X", "Y", "Z"}


def _entities_in(text):
    found = []
    # gene/protein symbols: EGFR, TP53, MAPK1, NF-kB, IL-6
    for m in re.finditer(r"\b(?:[A-Z][A-Za-z0-9]{1,9}(?:-[A-Za-z0-9]+)?)\b", text):
        tok = m.group(0)
        if tok.upper() in STOPWORDS or len(tok) < 2:
            continue
        upper_count = sum(1 for ch in tok if ch.isupper())
        looks_symbolic = tok.isupper() or bool(re.search(r"\d", tok)) or \
            bool(re.match(r"^[A-Z][a-z]+[A-Z0-9]", tok))
        if upper_count >= 2 and looks_symbolic:
            found.append({"text": tok, "start": m.start(), "end": m.end()})
    # Chinese terms near a trigger are captured separately by the caller
    return found


def _zh_terms(text):
    terms = []
    for m in re.finditer(r"[一-鿿]{2,8}", text):
        tok = m.group(0)
        if any(x in tok for x in ("抑制", "激活", "促进", "诱导", "增强", "上调",
                                  "下调", "阻断", "结合", "磷酸化", "泛素化", "转录",
                                  "翻译", "转运", "募集", "表达", "蛋白", "基因")):
            continue
        terms.append({"text": tok, "start": m.start(), "end": m.end()})
    return terms


def _sentences(text):
    out = []
    for m in re.finditer(r"[^.!?。！？\n]+[.!?。！？]?", text):
        s = m.group(0).strip()
        if len(s) >= 12:
            out.append((m.start(), s))
    return out


def extract_candidates(ingest, max_per_material=400):
    materials = ingest.get("materials", [])
    candidates = []
    entity_hits = {}
    for mat in materials:
        text_path = mat.get("text_path")
        if not text_path or not Path(text_path).exists():
            continue
        raw = Path(text_path).read_text(encoding="utf-8", errors="replace")
        if mat.get("kind") == "pdf":
            chunks = raw.split("\f")
            locators = [("p%d" % (i + 1), chunk) for i, chunk in enumerate(chunks)]
        else:
            locators = [("text", raw)]
        count = 0
        for loc, chunk in locators:
            for offset, sentence in _sentences(chunk):
                if count >= max_per_material:
                    break
                for relation, pattern in TRIGGERS:
                    match = re.search(pattern, sentence, re.I)
                    if not match:
                        continue
                    ents = _entities_in(sentence)
                    zh = _zh_terms(sentence)
                    if zh and not ents:
                        ents = zh
                    before = [e for e in ents if e["end"] <= match.start()]
                    after = [e for e in ents if e["start"] >= match.end()]
                    src = before[-1]["text"] if before else None
                    tgt = after[0]["text"] if after else None
                    basis = "linear order around trigger"
                    passive = re.search(r"(?:is|was|are|were|be)\s+(\w+(?:ed|en))\s+by\s+([A-Za-z0-9\-]+)",
                                        sentence)
                    if passive and relation in ("activation", "inhibition", "phosphorylation",
                                                 "ubiquitination", "transport") and before:
                        # "B is activated by A" -> A activates B
                        src = passive.group(2)
                        tgt = before[-1]["text"]
                        basis = "passive construction (by-agent)"
                    if not src or not tgt or src == tgt:
                        continue
                    negated = bool(NEGATION.search(sentence[:max(0, match.start())][-40:])) or \
                        bool(NEGATION.search(sentence[max(0, match.end()):match.end() + 20]))
                    conf = "medium" if len(sentence) < 300 else "low"
                    if re.search(r"\b(directly|specifically)\b", sentence, re.I):
                        conf = "medium"
                    candidates.append({
                        "id": "cand%03d" % (len(candidates) + 1),
                        "relation": relation,
                        "relation_raw": match.group(0),
                        "source_candidate": src,
                        "target_candidate": tgt,
                        "direction_basis": basis,
                        "negated": negated,
                        "confidence": conf,
                        "review_required": True,
                        "evidence": "%s:%s" % (mat["ref"], loc),
                        "sentence": sentence[:600],
                    })
                    for ent in (src, tgt):
                        entity_hits.setdefault(ent, {"count": 0, "refs": []})
                        entity_hits[ent]["count"] += 1
                        ref = "%s:%s" % (mat["ref"], loc)
                        if ref not in entity_hits[ent]["refs"]:
                            entity_hits[ent]["refs"].append(ref)
                    count += 1
                    break  # one relation per sentence keeps candidates readable
    entity_candidates = []
    for name, info in sorted(entity_hits.items(), key=lambda kv: (-kv[1]["count"], kv[0])):
        ambiguity = []
        if name.isupper() and len(name) >= 3:
            ambiguity.append("uppercase symbol: could be gene or protein; check species and context")
        if "-" in name:
            ambiguity.append("hyphenated token: confirm whether it is an approved symbol")
        entity_candidates.append({
            "text": name,
            "mentions": info["count"],
            "evidence": info["refs"][:8],
            "ambiguity": ambiguity,
            "review_required": True,
        })
    return {
        "schema": "biopath-candidates/1.0",
        "created_utc": now_iso(),
        "case_id": ingest.get("case_id"),
        "method": ("regex trigger lexicon (EN + ZH) with clause-order direction and passive "
                   "construction handling; all candidates require confirmation against the "
                   "sentence and biological context"),
        "relation_candidates": candidates,
        "entity_candidates": entity_candidates,
        "warnings": [
            "Candidates are retrieval leads, not evidence. Confirm each one against the cited "
            "sentence; keep the evidence locator on the figure edge/entity.",
            "Negated sentences are flagged but not automatically inverted; review them manually.",
            "Direction is inferred from linear order except for passive constructions; verify "
            "against domain knowledge.",
        ],
    }
