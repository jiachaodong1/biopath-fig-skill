#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""biopath-fig CLI.

Commands
  doctor    report available converters, fonts and Python modules
  ingest    inventory case materials, extract text, write ingest.json
  extract   propose mechanism-relation candidates with sentence locators
  render    layout + render a spec to layered SVG
  export    convert an existing SVG to PNG/PDF
  validate  run semantic/legend/geometry/export checks on a laid-out spec
  run       one-shot: layout -> render -> export -> validate -> provenance -> result.json
  patch     edit one or more spec fields and record a change log
  diff      compare two specs
  selfcheck run the bundled synthetic example end to end
"""
import argparse
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bp_core import (VERSION, SCHEMA_VERSION, now_iso, load_json, save_json, sha256_file,
                     sha256_text, normalize_spec, assign_layout, export_svg, build_legend_items,
                     rel_style, load_semantics, tool_report, deep_copy, num)
from bp_ingest import cmd_ingest, extract_candidates
from bp_render import render_svg
from bp_chart import render_chart
from bp_validate import validate_spec, build_provenance

RESERVED_RESULT_KEYS = {
    "case_id", "status", "schema_version", "generated_utc", "skill", "kind", "outputs",
    "output_contract", "contract", "counts", "sources", "validation", "provenance",
    "uncertainty", "change_log", "software", "limitations", "warnings", "summary",
}


def _svg_dimensions(svg_text):
    import re
    m = re.search(r'<svg[^>]*width="([\d.]+)"[^>]*height="([\d.]+)"', svg_text)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None, None


def render_to_file(spec, path):
    svg_text = render_chart(spec) if spec["kind"] == "chart" else render_svg(spec)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg_text, encoding="utf-8")
    return svg_text


def load_case(case_path):
    if case_path and Path(case_path).exists():
        return load_json(case_path, {})
    return {}


def spec_from_case(case):
    for key in ("spec", "figure_spec", "diagram", "drawing", "chart_spec"):
        if isinstance(case.get(key), dict):
            return case[key]
    return None


def prepare_spec(raw_spec, case=None):
    spec = normalize_spec(raw_spec)
    if case and not spec["meta"].get("case_id"):
        for key in ("case_id", "id", "case", "name"):
            if isinstance(case.get(key), str):
                spec["meta"]["case_id"] = case[key]
                break
    assign_layout(spec)
    return spec


def contract_info(case, paths):
    """Echo the original output contract and resolve recognised file fields."""
    contract = None
    for key in ("output_contract", "outputs", "deliverables", "required_outputs"):
        if key in case:
            contract = case[key]
            break
    if contract is None:
        return {}, None
    resolved = {}
    if isinstance(contract, dict):
        for key, value in contract.items():
            if key in RESERVED_RESULT_KEYS:
                resolved[key] = value
                continue
            lk = key.lower()
            if isinstance(value, str) and any(t in lk for t in ("svg", "diagram", "figure", "source")):
                if "svg" in lk or lk.endswith("source"):
                    resolved[key] = paths.get("svg", value)
                    continue
            if isinstance(value, str) and "png" in lk:
                resolved[key] = paths.get("png", value)
                continue
            if isinstance(value, str) and "pdf" in lk:
                resolved[key] = paths.get("pdf", value)
                continue
            if isinstance(value, str) and "result" in lk and "json" in lk:
                resolved[key] = paths.get("result", value)
                continue
            if isinstance(value, str) and ("spec" in lk or "provenance" in lk):
                resolved[key] = paths.get("spec", value)
                continue
            resolved[key] = value
    elif isinstance(contract, list):
        resolved = {"required_fields": contract}
    return resolved, contract


def required_formats(case):
    formats = set()
    for key in ("required_formats", "formats", "export_formats"):
        value = case.get(key) if isinstance(case, dict) else None
        if value:
            for v in (value if isinstance(value, list) else [value]):
                v = str(v).lower().lstrip(".")
                if v in ("svg", "png", "pdf"):
                    formats.add(v)
    blob = json.dumps(case.get("output_contract", case.get("outputs", ""))).lower() \
        if isinstance(case, dict) else ""
    for fmt in ("svg", "png", "pdf"):
        if fmt in blob:
            formats.add(fmt)
    return formats or {"svg", "png", "pdf"}


def copy_contract_named_outputs(case, out_dir, canonical):
    """If the case names concrete output filenames, honour them with copies."""
    names = []

    def walk(value):
        if isinstance(value, str):
            if value.lower().endswith((".svg", ".png", ".pdf")) and len(value) < 120:
                names.append(value)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(case.get("output_contract", {}))
    made = []
    for name in names:
        name = Path(name).name
        ext = Path(name).suffix.lower().lstrip(".")
        if ext in canonical and Path(canonical[ext]).exists():
            dest = Path(out_dir) / name
            if dest.resolve() != Path(canonical[ext]).resolve():
                shutil.copyfile(canonical[ext], dest)
                made.append(str(dest))
    return made


def build_result(case, spec, validation, provenance, paths, exports, ingest=None, warnings=None,
                 limitations=None):
    meta = spec.get("meta", {})
    case_id = meta.get("case_id")
    if not case_id and isinstance(case, dict):
        for key in ("case_id", "id", "case", "name"):
            if isinstance(case.get(key), str):
                case_id = case[key]
                break
    if not case_id:
        case_id = "case-unknown"
    contract_resolved, contract_raw = contract_info(case, paths)
    status = "success"
    if validation.get("status") == "fail":
        status = "partial"
    for fmt in ("png", "pdf"):
        info = exports.get(fmt) or {}
        if info and info.get("status") != "success":
            status = "partial"
    if not Path(paths.get("svg", "")).exists():
        status = "failed"
    counts = {
        "entities": len(spec.get("entities", [])),
        "edges": len(spec.get("edges", [])),
        "relations": {},
        "compartments": len(spec.get("compartments", [])),
        "legend_items": len(build_legend_items(spec, load_semantics(spec))),
        "data_rows": len(spec.get("data", [])),
    }
    for e in spec.get("edges", []):
        counts["relations"][e["relation"]] = counts["relations"].get(e["relation"], 0) + 1
    result = {
        "schema_version": SCHEMA_VERSION,
        "generator": "biopath-fig/" + VERSION,
        "generated_utc": now_iso(),
        "case_id": case_id,
        "status": status,
        "kind": spec.get("kind"),
        "title": meta.get("title", ""),
        "outputs": {
            "editable_svg": paths.get("svg"),
            "editable_spec": paths.get("spec"),
            "png": paths.get("png"),
            "pdf": paths.get("pdf"),
            "validation": paths.get("validation"),
            "provenance": paths.get("provenance"),
            "changes": paths.get("changes"),
            "result": paths.get("result"),
        },
        "output_contract": contract_resolved if contract_resolved else {},
        "counts": counts,
        "sources": (provenance.get("sources") or []),
        "validation": {
            "status": validation.get("status"),
            "summary": validation.get("summary"),
            "failing_checks": [c["id"] for c in validation.get("checks", []) if c["level"] == "fail"],
            "warnings": [c["id"] for c in validation.get("checks", []) if c["level"] == "warn"],
        },
        "uncertainty": spec.get("uncertainty", []),
        "change_log": [
            {"at": now_iso(), "action": "ingest", "detail": "%d materials" % len(ingest.get("materials", []))
             if ingest else "ingest.json not supplied"},
            {"at": now_iso(), "action": "layout", "detail": "deterministic compartment/topological layout"},
            {"at": now_iso(), "action": "render", "detail": "layered editable SVG"},
            {"at": now_iso(), "action": "export", "detail": ", ".join(
                "%s=%s" % (k, v.get("status")) for k, v in exports.items())},
            {"at": now_iso(), "action": "validate", "detail": validation.get("status")},
        ],
        "software": {
            "skill": "biopath-fig", "skill_version": VERSION,
            "python": sys.version.split()[0],
            "exporters": {k: (v or {}).get("converter") for k, v in exports.items()},
        },
        "limitations": limitations or [],
        "warnings": warnings or [],
    }
    if contract_raw is not None:
        result["output_contract_raw"] = contract_raw
        if isinstance(contract_raw, dict):
            for key, value in contract_resolved.items():
                if key not in RESERVED_RESULT_KEYS:
                    result.setdefault(key, value)
    if spec["meta"].get("notes"):
        result["figure_notes"] = spec["meta"]["notes"]
    return result


def command_run(args):
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    case = load_case(args.case)
    warnings, limitations = [], []
    if not case:
        warnings.append("case.json not found or empty; case_id derived from the spec only")
    # locate spec
    raw = None
    if args.spec and Path(args.spec).exists():
        raw = load_json(args.spec)
    else:
        raw = spec_from_case(case)
        if raw:
            warnings.append("spec taken from an embedded field in case.json")
    if raw is None:
        result = {
            "schema_version": SCHEMA_VERSION, "generator": "biopath-fig/" + VERSION,
            "generated_utc": now_iso(),
            "case_id": (case.get("case_id") or case.get("id") or "case-unknown"),
            "status": "failed",
            "error": "no editable spec supplied; author /app/work/spec.json from the case materials first",
            "outputs": {}, "limitations": ["Nothing was rendered."],
        }
        save_json(out_dir / "result.json", result)
        print(json.dumps({"status": "failed", "result": str(out_dir / "result.json")}))
        return 0
    spec = prepare_spec(raw, case)
    formats = required_formats(case)
    dpi = int(args.dpi or spec["canvas"].get("dpi") or 300)

    # 1) SVG
    svg_path = out_dir / "figure.svg"
    svg_text = render_to_file(spec, svg_path)
    width, height = _svg_dimensions(svg_text)
    exports = {"svg": {"status": "success", "path": str(svg_path),
                       "bytes": svg_path.stat().st_size,
                       "sha256": sha256_file(svg_path),
                       "width": width, "height": height}}
    # 2) PNG/PDF
    raster_formats = [f for f in ("png", "pdf") if f in formats or f in ("png", "pdf")]
    converted = export_svg(svg_path, out_dir, formats=tuple(raster_formats), dpi=dpi)
    exports.update(converted)
    for fmt in ("png", "pdf"):
        if fmt not in exports:
            exports[fmt] = {"status": "skipped", "reason": "not requested"}
    # 3) laid-out spec (editable geometry source)
    spec_path = out_dir / "spec.json"
    save_json(spec_path, spec)
    # 4) ingest
    ingest = None
    ingest_path = Path(args.ingest) if args.ingest else None
    if not ingest_path or not ingest_path.exists():
        for candidate in (Path("/app/work/ingest.json"), out_dir.parent / "work" / "ingest.json"):
            if candidate.exists():
                ingest_path = candidate
                break
    if ingest_path and ingest_path.exists():
        ingest = load_json(ingest_path, None)
        shutil.copyfile(ingest_path, out_dir / "ingest.json")
    # 5) validate
    validation = validate_spec(spec, ingest=ingest, exports=exports, strict=not args.no_strict)
    save_json(out_dir / "validation.json", validation)
    # 6) provenance + changes
    provenance = build_provenance(spec, ingest)
    save_json(out_dir / "provenance.json", provenance)
    changes = {
        "schema": "biopath-changes/1.0",
        "case_id": spec["meta"].get("case_id"),
        "generated_utc": now_iso(),
        "entries": [
            {"at": now_iso(), "action": "spec-loaded", "source": args.spec or "case.json",
             "spec_sha256": provenance["spec_sha256"]},
            {"at": now_iso(), "action": "layout", "detail":
             "auto compartment bands, topological ranks, membrane-spanning receptors"},
            {"at": now_iso(), "action": "render", "detail": "figure.svg (layered, live text)"},
            {"at": now_iso(), "action": "export", "detail":
             {k: (v or {}).get("status") for k, v in exports.items()}},
            {"at": now_iso(), "action": "validate", "detail": validation["status"]},
        ] + [dict(x) for x in spec.get("provenance", {}).get("change_log", [])],
    }
    save_json(out_dir / "changes.json", changes)
    # 7) result
    paths = {"svg": str(svg_path), "png": (exports.get("png") or {}).get("path"),
             "pdf": (exports.get("pdf") or {}).get("path"), "spec": str(spec_path),
             "validation": str(out_dir / "validation.json"),
             "provenance": str(out_dir / "provenance.json"),
             "changes": str(out_dir / "changes.json"), "result": str(out_dir / "result.json")}
    copies = copy_contract_named_outputs(case, out_dir, paths)
    if copies:
        warnings.append("contract-named copies written: %s" % copies)
    if not exports.get("png", {}).get("status") == "success":
        limitations.append("PNG export unavailable: %s" % exports.get("png", {}).get("error"))
    if not exports.get("pdf", {}).get("status") == "success":
        limitations.append("PDF export unavailable: %s" % exports.get("pdf", {}).get("error"))
    result = build_result(case, spec, validation, provenance, paths, exports, ingest,
                          warnings, limitations)
    save_json(out_dir / "result.json", result)
    print(json.dumps({"status": result["status"], "validation": validation["status"],
                      "case_id": result["case_id"],
                      "outputs": {k: v for k, v in result["outputs"].items() if v}},
                     ensure_ascii=False, indent=2))
    return 0


def command_render(args):
    raw = load_json(args.spec)
    case = load_case(args.case)
    spec = prepare_spec(raw, case)
    out = Path(args.out)
    render_to_file(spec, out)
    if args.spec_out:
        save_json(args.spec_out, spec)
    print(json.dumps({"status": "ok", "svg": str(out), "kind": spec["kind"]}))
    return 0


def command_export(args):
    exports = export_svg(Path(args.svg), Path(args.out).parent if args.out.endswith((".png", ".pdf"))
                         else Path(args.out),
                         formats=tuple(args.formats.split(",")), dpi=int(args.dpi))
    print(json.dumps(exports, ensure_ascii=False, indent=2))
    return 0


def command_validate(args):
    spec = load_json(args.spec)
    if not spec.get("entities") or any(e.get("_rect") is None for e in spec.get("entities", [])):
        spec = prepare_spec(spec)
    ingest = load_json(args.ingest) if args.ingest and Path(args.ingest).exists() else None
    exports = {}
    if args.svg and Path(args.svg).exists():
        exports["svg"] = {"status": "success", "path": args.svg,
                          "bytes": Path(args.svg).stat().st_size}
    for fmt in ("png", "pdf"):
        p = getattr(args, fmt)
        if p and Path(p).exists():
            from bp_core import png_info, pdf_info
            info = {"status": "success", "path": p, "bytes": Path(p).stat().st_size}
            info.update(png_info(p) if fmt == "png" else pdf_info(p))
            exports[fmt] = info
    report = validate_spec(spec, ingest=ingest, exports=exports, strict=not args.no_strict)
    if args.out:
        save_json(args.out, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def command_doctor(args):
    report = tool_report()
    report["skill"] = {"name": "biopath-fig", "version": VERSION,
                       "root": str(Path(__file__).resolve().parent.parent)}
    report["verdict"] = {
        "svg": "ok",
        "png": "ok" if (report["modules"].get("cairosvg") or report["commands"].get("rsvg-convert")
                        or report["commands"].get("inkscape") or report["commands"].get("chromium")
                        or report["commands"].get("magick") or report["commands"].get("convert"))
        else "missing converter",
        "pdf": "ok" if (report["modules"].get("cairosvg") or report["commands"].get("rsvg-convert")
                        or report["commands"].get("inkscape") or report["commands"].get("chromium"))
        else "missing converter",
        "text_pdf": "ok" if (report["commands"].get("pdftotext") or report["modules"].get("pypdf")
                             or report["modules"].get("PyPDF2") or report["modules"].get("fitz"))
        else "no PDF text extractor",
        "ocr": "ok" if report["commands"].get("tesseract") else "missing tesseract",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def command_ingest(args):
    ingest = cmd_ingest(args.case, args.task, args.out, args.work)
    summary = {
        "case_id": ingest["case_id"],
        "materials": [{"ref": m["ref"], "name": m["name"], "kind": m["kind"],
                       "chars": m["text_chars"], "pages": m.get("pages")}
                      for m in ingest["materials"]],
        "warnings": ingest["warnings"],
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def command_extract(args):
    ingest = load_json(args.ingest)
    result = extract_candidates(ingest, max_per_material=args.max_per_material)
    save_json(args.out, result)
    print(json.dumps({"out": args.out,
                      "relation_candidates": len(result["relation_candidates"]),
                      "entity_candidates": len(result["entity_candidates"])},
                     ensure_ascii=False, indent=2))
    return 0


def _parse_edit(edit):
    if "=" not in edit:
        raise ValueError("edit must be path=value: %s" % edit)
    path, value = edit.split("=", 1)
    parts = path.split(":")
    try:
        parsed = json.loads(value)
    except Exception:
        parsed = value
    return parts, parsed


def command_patch(args):
    spec = load_json(args.spec)
    changes = []
    for edit in args.edit or []:
        parts, value = _parse_edit(edit)
        if len(parts) < 2:
            raise ValueError("edit path must be collection:id:field or meta:field")
        if parts[0] == "meta":
            target = spec.setdefault("meta", {})
            field = parts[1]
            before = target.get(field)
            target[field] = value
            changes.append({"path": "meta:" + field, "before": before, "after": value})
        elif parts[0] in ("entity", "entities", "edge", "edges"):
            collection = "entities" if parts[0].startswith("entity") else "edges"
            if len(parts) < 3:
                raise ValueError("edit path must be %s:<id>:<field>" % parts[0])
            eid, field = parts[1], parts[2]
            item = next((x for x in spec.get(collection, []) if str(x.get("id")) == eid), None)
            if item is None:
                raise KeyError("no %s with id %s" % (collection, eid))
            before = item.get(field)
            item[field] = value
            changes.append({"path": "%s:%s:%s" % (collection, eid, field),
                            "before": before, "after": value})
        else:
            raise ValueError("unsupported edit path %s" % parts[0])
    log = spec.setdefault("provenance", {}).setdefault("change_log", [])
    log.append({"at": now_iso(), "action": "patch", "edits": changes})
    save_json(args.out, spec)
    if args.changes:
        save_json(args.changes, {"schema": "biopath-changes/1.0", "generated_utc": now_iso(),
                                 "entries": changes})
    print(json.dumps({"out": args.out, "edits": changes}, ensure_ascii=False, indent=2))
    return 0


def _flatten_spec(spec):
    flat = {}
    for e in spec.get("entities", []):
        for key, value in e.items():
            flat["entity:%s:%s" % (e.get("id"), key)] = value
    for e in spec.get("edges", []):
        for key, value in e.items():
            flat["edge:%s:%s" % (e.get("id"), key)] = value
    return flat


def command_diff(args):
    old = load_json(args.old)
    new = load_json(args.new)
    fo, fn = _flatten_spec(old), _flatten_spec(new)
    added = sorted(set(fn) - set(fo))
    removed = sorted(set(fo) - set(fn))
    changed = []
    for key in sorted(set(fo) & set(fn)):
        if fo[key] != fn[key]:
            changed.append({"path": key, "before": fo[key], "after": fn[key]})
    report = {"schema": "biopath-diff/1.0", "old": args.old, "new": args.new,
              "added": added, "removed": removed, "changed": changed,
              "summary": {"added": len(added), "removed": len(removed), "changed": len(changed)}}
    if args.out:
        save_json(args.out, report)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    return 0


def command_selfcheck(args):
    root = Path(__file__).resolve().parent.parent
    example = root / "examples" / "example_spec.json"
    if not example.exists():
        print(json.dumps({"status": "failed", "error": "example_spec.json missing"}))
        return 0
    with tempfile.TemporaryDirectory(prefix="biopath-selfcheck-") as tmp:
        raw = load_json(example)
        spec = prepare_spec(raw)
        svg_path = Path(tmp) / "figure.svg"
        render_to_file(spec, svg_path)
        exports = {"svg": {"status": "success", "path": str(svg_path),
                           "bytes": svg_path.stat().st_size}}
        exports.update(export_svg(svg_path, Path(tmp), formats=("png", "pdf"), dpi=150))
        report = validate_spec(spec, ingest=None, exports=exports)
        print(json.dumps({"status": report["status"], "summary": report["summary"],
                          "exports": {k: (v or {}).get("status") for k, v in exports.items()},
                          "checks": [{"id": c["id"], "level": c["level"]} for c in report["checks"]]},
                         ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="biopath.py",
                                     description="biopath-fig: editable biological mechanism/pathway/chart figures")
    parser.add_argument("--version", action="version", version="biopath-fig " + VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor"); p.set_defaults(func=command_doctor)

    p = sub.add_parser("ingest")
    p.add_argument("--case", default="/input/case.json")
    p.add_argument("--task", default="/input/task.md")
    p.add_argument("--out", default="/app/work/ingest.json")
    p.add_argument("--work", default="/app/work")
    p.set_defaults(func=command_ingest)

    p = sub.add_parser("extract")
    p.add_argument("--ingest", default="/app/work/ingest.json")
    p.add_argument("--out", default="/app/work/candidates.json")
    p.add_argument("--max-per-material", type=int, default=400)
    p.set_defaults(func=command_extract)

    p = sub.add_parser("render")
    p.add_argument("--spec", required=True)
    p.add_argument("--case", default="/input/case.json")
    p.add_argument("--out", required=True)
    p.add_argument("--spec-out", default=None)
    p.set_defaults(func=command_render)

    p = sub.add_parser("export")
    p.add_argument("--svg", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--formats", default="png,pdf")
    p.add_argument("--dpi", default="300")
    p.set_defaults(func=command_export)

    p = sub.add_parser("validate")
    p.add_argument("--spec", required=True)
    p.add_argument("--ingest", default=None)
    p.add_argument("--svg", default=None)
    p.add_argument("--png", default=None)
    p.add_argument("--pdf", default=None)
    p.add_argument("--out", default=None)
    p.add_argument("--no-strict", action="store_true")
    p.set_defaults(func=command_validate)

    p = sub.add_parser("run")
    p.add_argument("--case", default="/input/case.json")
    p.add_argument("--spec", default="/app/work/spec.json")
    p.add_argument("--out", default="/app/output")
    p.add_argument("--ingest", default="/app/work/ingest.json")
    p.add_argument("--dpi", default=None)
    p.add_argument("--no-strict", action="store_true")
    p.set_defaults(func=command_run)

    p = sub.add_parser("patch")
    p.add_argument("--spec", required=True)
    p.add_argument("--edit", action="append", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--changes", default=None)
    p.set_defaults(func=command_patch)

    p = sub.add_parser("diff")
    p.add_argument("--old", required=True)
    p.add_argument("--new", required=True)
    p.add_argument("--out", default=None)
    p.set_defaults(func=command_diff)

    p = sub.add_parser("selfcheck"); p.set_defaults(func=command_selfcheck)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": "%s: %s" % (type(exc).__name__, exc)}),
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
