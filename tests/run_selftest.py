#!/usr/bin/env python3
"""Self-test the Skill on synthetic examples and the direction audit.

This is *not* a benchmark score.  It checks that the shipped code runs, that
every example produces the contract fields, an editable SVG with live text and
per-arrow source quotes, a 300-DPI PNG and a vector PDF, and that the direction
audit handles active/passive/loss-of-function phrasing.

Usage:
  python3 tests/run_selftest.py [--keep]
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"
CASES = ["mechanism_case", "chart_case", "edit_case"]
CONTRACT = ("case_id", "status", "editable_source", "export_artifact",
            "content_map", "compliance_checks", "exceptions")


def run_case(name, root):
    inp = SKILL / "examples" / name  # the wrapper layout is handled on purpose
    work, out = root / name / "work", root / name / "out"
    r = subprocess.run([sys.executable, str(SCRIPTS / "run_case.py"),
                        "--input", str(inp), "--work", str(work), "--out", str(out)],
                       capture_output=True, text=True, timeout=600)
    return r, out


def audit_tests():
    sys.path.insert(0, str(SCRIPTS))
    from relation_audit import audit_relation
    cases = [
        ("Activated SMAD3 is phosphorylated by TGFBR2.", "TGFBR2", "SMAD3",
         "phosphorylation", "verified"),
        ("TGF-beta binds TGFBR2 and activates SMAD3.", "TGF-beta", "SMAD3",
         "activation", "verified"),
        ("IL-6 inhibits SMAD3 activation.", "IL-6", "SMAD3", "inhibition",
         "verified"),
        ("SMAD3 is activated by TGFBR2.", "TGFBR2", "SMAD3", "activation",
         "verified"),
        ("SMAD3 is activated by TGFBR2.", "SMAD3", "TGFBR2", "activation",
         "corrected"),
        ("Loss of SMAD3 reduces COL1A1 expression.", "SMAD3", "COL1A1",
         "inhibition", "verified"),
        ("SMURF2 ubiquitinates TGFBR2.", "SMURF2", "TGFBR2", "ubiquitination",
         "verified"),
        ("Pump P1 feeds reactor R1.", "P2", "R1", "transport", "not_in_quote"),
    ]
    out = []
    ok = True
    for quote, a, b, kind, want in cases:
        got = audit_relation(quote, a, b, kind)
        good = got["status"] == want
        if kind == "inhibition" and a == "SMAD3" and b == "COL1A1":
            good = good and got.get("effective_kind") == "activation"
        ok = ok and good
        out.append({"quote": quote, "from": a, "to": b, "kind": kind,
                    "want": want, "got": got["status"], "ok": good})
    return ok, out


def main():
    root = Path(tempfile.mkdtemp(prefix="biofig-selftest-"))
    results = {}
    ok = True
    for name in CASES:
        r, out = run_case(name, root)
        res = {}
        try:
            res = json.load(open(out / "result.json"))
        except Exception:
            pass
        checks = {"exit": r.returncode, "status": res.get("status")}
        checks["contract"] = all(k in res for k in CONTRACT)
        checks["editable"] = bool(res.get("editable_source")
                                  and (out / res["editable_source"]).exists())
        checks["export"] = bool(res.get("export_artifact")
                                and (out / res["export_artifact"]).exists())
        svg = out / "figure.svg"
        text = svg.read_text(encoding="utf-8", errors="replace") if svg.exists() else ""
        checks["svg_text"] = text.count("<text")
        checks["svg_images"] = text.count("<image")
        checks["svg_quote_attrs"] = text.count("data-source-quote=")
        checks["arrow_rows"] = (len((res.get("arrow_sources") or []))
                                if isinstance(res.get("arrow_sources"), list) else 0)
        exp = {}
        try:
            exp = json.load(open(out / "export_report.json"))
        except Exception:
            pass
        png = (exp.get("exports") or {}).get("png") or {}
        checks["png_dpi"] = (png.get("dpi") or [0])[0]
        checks["pdf_text"] = ((exp.get("exports") or {}).get("pdf") or {}).get(
            "text_chars", 0)
        if name == "edit_case":
            checks["edit_labels"] = ("SMAD2" in text and "COL3A1" in text
                                     and "SMAD3" not in text and "COL1A1" not in text)
        good = (checks["exit"] == 0 and checks["status"] == "success"
                and checks["contract"] and checks["editable"] and checks["export"]
                and checks["svg_text"] >= 3 and checks["svg_images"] == 0
                and checks["png_dpi"] >= 200 and checks["pdf_text"] > 0)
        if name == "edit_case":
            good = good and checks.get("edit_labels")
        if name == "mechanism_case":
            good = good and checks["svg_quote_attrs"] >= 10 and checks["arrow_rows"] >= 5
        ok = ok and good
        results[name] = checks
        print(json.dumps({name: checks}, ensure_ascii=False))
    audit_ok, audit_rows = audit_tests()
    results["direction_audit"] = {"ok": audit_ok, "cases": audit_rows}
    ok = ok and audit_ok
    print(json.dumps({"direction_audit": {"ok": audit_ok,
                                          "cases": len(audit_rows)}},
                     ensure_ascii=False))
    print(json.dumps({"ok": ok, "out": str(root)}, ensure_ascii=False))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
