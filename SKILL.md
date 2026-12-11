---
name: biological-mechanism-pathways
description: "Build source-traceable, editable biological mechanism and pathway figures from real case materials (PDF, text, CSV/TSV, JSON, DOCX, XLSX, SVG). Use for receptor-to-nucleus signalling, metabolic or cell-cell interaction pathways, disease-mechanism schematics, pathway data charts, and redraw/edit Figure N workorders. Every entity and every arrow is anchored to a verbatim source sentence; arrow direction is re-audited (active/passive voice, loss-of-function phrasing, downstream-of); activation, inhibition, binding, modification and transport use distinct glyphs; extracellular/membrane/cytoplasm/nucleus placement is explicit; the legend is generated from what is actually drawn. Delivers a layered editable SVG plus checked 300-DPI PNG and vector PDF, per-arrow source ledger, validation report and result.json, and performs source-preserving SVG edits."
---

# Biological Mechanism & Pathway Figures

A deterministic pipeline plus a scientific audit loop:

```
materials -> source spans (doc / page / block / verbatim sentence)
          -> plan.json (entities, relations, compartments, chart, edits)
          -> figure_spec.json (geometry)
          -> figure.svg (layered, real <text>, stable ids, data-source-quote)
          -> figure.png (300 DPI) + figure.pdf (vector, text-extractable)
          -> verification_report.json + arrow_sources.json
          -> result.json
```

The **plan is the editable source of truth**. Geometry is computed from it, so
editing one label or one arrow in `plan.json` and re-running rebuilds every
export without redrawing. Never hand-write the SVG.

## Non-negotiables

1. **Every entity and every arrow cites a source.** Each element carries
   `doc`, `page`, `block`, a verbatim `quote`, and (when locatable) character
   offsets. An element that cannot be anchored is marked `unsourced` and drawn
   as unknown — never presented as a fact.
2. **Direction is checked, not assumed.** `A activates B` and `B is activated by
   A` both mean A -> B. Passive voice and `downstream of` are handled; a mined
   edge that the sentence reverses is swapped automatically and recorded in
   `plan.direction_audit`. `Loss of A reduces B` is flipped to A -> B activation
   (loss-of-function phrasing), because the sentence asserts a positive role
   for A.
3. **Glyph semantics are meaning, not decoration.** activation/promotion ->
   arrowhead; inhibition/repression -> flat T-bar; binding/association -> plain
   line; phosphorylation / ubiquitination / acetylation / methylation -> arrow
   with a P / Ub / Ac / Me badge; transport / secretion -> dashed arrow.
   Never draw inhibition as a plain arrow.
4. **Compartments are explicit.** Extracellular space, plasma membrane,
   cytoplasm and nucleus are drawn as labelled bands; a membrane receptor
   straddles the membrane; a ligand is extracellular; a transcription factor
   acts in the nucleus. Containment is a band, not an arrow.
5. **The legend is generated from what is drawn.** One entry per entity role,
   per relation kind actually used, and per evidence state actually used
   (inferred / unknown), with exactly the colour and glyph used in the figure.
   A stale or missing entry is a defect.
6. **Editability is correctness.** The primary artifact is an SVG with real
   `<text>` elements, stable ids and semantic `data-*` attributes. PNG is only a
   preview. Never convert text to paths; never flatten a supplied SVG when the
   task is to edit it.
7. **Exports are inspected.** PNG >= 300 DPI with DPI metadata; PDF vector with
   embedded fonts and extractable text; SVG text selectable. The backend that
   actually ran, and any failure, is recorded in `export_report.json`.

## Runtime quickstart (run this first)

`SKILL_DIR` is the directory containing this file (installed at
`/skills/weekly-skill`). Inputs are `/input/case.json` and `/input/task.md`;
materials and `artifacts/figure-workorder.json` live under `/input`.

```bash
export SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input /input --work /app/work --out /app/output
```

If `/app` is not writable use `--work "$PWD/work" --out "$PWD/output"` and say
so in the result. The command is idempotent:
inventory -> extract -> plan -> render (or edit) -> export -> validate ->
`result.json`.

Then inspect, at minimum:

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json'))
print(r['case_id'], r['status'], r['editable_source'], r['export_artifact'])
print('checks:', r['verification']['counts'])
for e in r['exceptions'][:20]:
    print(e.get('severity'), e.get('code'), e.get('message'))
PY
sed -n '1,30p' /app/output/arrow_sources.md   # one row per arrow + verbatim quote
```

`status: partial` is honest and acceptable when something is uncertain; a
`fail` check that you can fix should be fixed. Never change a check to `pass`
without changing the figure.

## Workflow and curation

### 1. Read the actual inputs

```bash
python3 - <<'PY'
import json
print(json.dumps(json.load(open('/input/case.json')), ensure_ascii=False, indent=1)[:8000])
PY
find /input -maxdepth 3 -type f -printf '%P\n' | sort
cat /input/task.md
```

Do **not** infer content from filenames or labels. Workorders can be nested:
any JSON under `/input` containing `entities` / `relations` / `chart` / `edits`
is used, with the richest declared object taking precedence over text mining.
`/input/artifacts/figure-workorder.json` is the usual location.

### 2. Run the pipeline, then review the science

`run_case.py` writes `/app/work/plan.json`, `/app/work/sources.json` and
`/app/work/materials_digest.md` (a readable list of source spans). When the case
supplies a structured workorder, its entities/relations/compartments are used
verbatim. When it supplies only prose/PDF, the builder mines candidates
conservatively and marks the plan `AUTO_MINED`.

**Curation is the scientific step.** Open `plan.json` and fix, in this order:

- `entities[]`: `label` exactly as the source writes it (keep gene/protein
  casing and Greek letters); `type` in gene, protein, complex, metabolite,
  cell_type, drug, process, note; `compartment` in extracellular,
  plasma membrane, cytoplasm, nucleus, mitochondrion, endoplasmic reticulum,
  golgi, endosome, lysosome; `source.quote` must be an exact sentence from the
  source.
- `relations[]`: `from` / `to` are entity ids; `kind` in activation, inhibition,
  binding, phosphorylation, ubiquitination, acetylation, methylation, cleavage,
  transport, secretion, transcription, translation, conversion, catalysis,
  regulation. Correct passive-voice reversals; split `A and B activate C` into
  two edges; drop edges the source does not state.
- Set `"curation": {"state": "curated"}` when done, then re-run the same
  command. A curated plan is reused and is not re-mined (directions are audited
  but never silently swapped).

### 3. Plan schema (minimum)

```json
{
  "case_id": "...", "title": "...", "mode": "generate|edit",
  "entities": [{"id": "E1", "label": "TGF-beta", "type": "protein",
                "compartment": "extracellular",
                "source": {"doc": "paper.pdf", "page": 3, "block": "p3-b12",
                           "quote": "TGF-beta binds TGFBR2 ..."}}],
  "relations": [{"id": "R1", "from": "E1", "to": "E2", "kind": "binding",
                 "label": "binds",
                 "source": {"doc": "paper.pdf", "page": 3, "block": "p3-b12",
                            "quote": "TGF-beta binds TGFBR2 ..."}}],
  "compartments": [{"id": "cmp-extracellular", "label": "Extracellular space",
                    "compartment": "extracellular", "members": ["E1"]}],
  "chart": {"table": "data.csv", "type": "bar_grouped", "x": "group",
            "categories": ["A", "B"],
            "series": [{"name": "Ctrl", "values": [10.2, 20.1],
                        "errors": [1.1, 2.0], "error_kind": "sd"}],
            "x_label": "Group", "y_label": "Activity", "y_unit": "a.u.",
            "show_n": true, "n": ["6", "6"],
            "significance": [{"group1": "A", "group2": "B", "label": "***"}]},
  "edits": [{"op": "replace_text", "old": "SMAD3", "new": "SMAD2"}],
  "svg_source": "/input/materials/original.svg"
}
```

The renderer also accepts `figure_spec.json` directly
(`scripts/build_figure.py --spec ... --out ...`).

### 4. Evidence states and what they mean

| state | meaning | drawn as |
|---|---|---|
| `verified` | direction and kind agree with the source sentence | normal glyph |
| `inferred` | receptor-mediated routing or a curator inference | dashed glyph + `?` |
| `unverified` | endpoints occur, but no directional construction connects them | grey dotted + `?` |
| `unsupported` | an endpoint is absent from the quoted sentence | grey dotted + `?` |
| `unsourced` | no source sentence could be anchored | grey dotted + `?` |
| `superseded` | literal ligand -> target edge replaced by a receptor-routed edge | not drawn; kept in `arrow_sources.json` for audit |

`arrow_sources.json` lists **every** arrow with its quote, source location,
audit result and whether it is drawn. `arrow_sources.md` is the same table for
human review. The judge/reviewer can therefore check each arrow independently.

### 5. Edit cases (source-preserving)

When the case supplies an SVG and asks to modify it, the pipeline patches it by
element id instead of regenerating:

```bash
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input /input --work /app/work --out /app/output
```

Supported operations: `set_text`, `replace_text`, `set_attr`, `set_style`,
`move`, `remove`, `add`. Every untouched element, id and layer is preserved; the
result is written as `figure.svg` plus `edit_report.json` and `change_log.json`.
If an operation cannot be matched, the report says so and the result is
`partial` rather than silently unchanged.

## Validation and fix loop

`/app/output/verification_report.json` has pass/warn/fail checks. Typical fixes:

| Check | Fix |
|---|---|
| `SRC-NO-INVENTED` | a label is not in the materials: use the source spelling or remove it |
| `SRC-ANCHOR` / `SRC-QUOTE` | add the exact source quote/block to the entity or edge |
| `SRC-ARROW-QUOTE` / `SRC-QUOTE-VERBATIM` | every arrow needs a quote that occurs verbatim in a source document |
| `REL-DIRECTION` | read the sentence; fix passive-voice reversal or drop the edge |
| `GLYPH-INHIB` | inhibition must use `kind: "inhibition"` (T-bar), not an arrow |
| `CMP-RECEPTOR` / `CMP-MISSING` | fix the entity `compartment` |
| `LEG-BIJECTION` | the legend is generated from used roles/kinds; remove the stray kind |
| `LAY-NODE-OVERLAP` / `LAY-CANVAS` | fewer entities per compartment, shorter labels, or larger canvas |
| `CHART-DATA` / `DATA-VALUES` | chart series names/values must match the source table |
| `EXP-PNG` / `EXP-PDF` | see `export_report.json`: backend, DPI, font, text extraction |

Do not delete a failing check; delete the defect.

## Output contract

`/app/output/result.json` always contains the platform's original
`output_contract` fields, plus evidence:

```json
{
  "case_id": "...",
  "status": "success|partial|failed",
  "editable_source": "figure.svg",
  "export_artifact": "figure.pdf",
  "content_map": {"entities": [], "relations": [], "legend": [], "data": [],
                  "compartments": []},
  "compliance_checks": [{"id": "SRC-ANCHOR", "status": "pass", "detail": "..."}],
  "exceptions": [{"code": "REL-DIRECTION", "severity": "warn", "message": "..."}],
  "artifacts": [{"role": "editable_source", "path": "figure.svg"}],
  "arrow_sources": [{"edge_id": "R1", "from_label": "...", "to_label": "...",
                     "kind": "activation", "evidence_state": "verified",
                     "doc": "...", "page": 3, "block": "...",
                     "quote": "...", "direction_audit": {"status": "verified"}}],
  "evidence": [], "uncertainty": [], "changes": [], "versions": {},
  "export_checks": {}, "output_contract": "...the original case contract..."
}
```

Artifacts written to `/app/output`: `figure.svg` (editable), `figure.pdf`,
`figure.png` (300 DPI), `figure_spec.json`, `plan.json`,
`entity_relations.json`, `source_map.json`, `content_map.json`,
`arrow_sources.json`, `arrow_sources.md`, `verification_report.json`,
`export_report.json`, `result.json`, `result.md`; edit cases add
`edit_report.json` and `change_log.json`. If the contract names a file
(e.g. `Figure3.svg`), that name is also produced verbatim.

## Failure handling

| Situation | Action |
|---|---|
| Missing material / unreadable PDF | mark `partial`/`failed`, list the path and error in `exceptions`; never substitute invented content |
| No text layer | OCR is attempted; if unavailable the page is marked `ocr_unavailable` and the limitation is reported |
| Workorder has no direction for an edge | keep the entity pair, mark the edge `inferred`/`unknown` with a reason; do not guess an arrowhead |
| Same pair appears with activation and inhibition | keep both only if the source gives distinct conditions; otherwise record the conflict and drop one |
| Gene vs protein ambiguity | keep the source symbol; state the chosen type and `type_assumed` in `uncertainty` |
| Font missing (CJK/Unicode) | fall back to DejaVu/Noto/WenQuanYi; report missing glyphs |
| SVG -> PNG/PDF backend missing | try cairosvg -> rsvg-convert -> inkscape -> ImageMagick -> LibreOffice -> chromium -> PyMuPDF -> pdftoppm/pdftocairo; if none, keep SVG and report the missing export |
| Figure too dense | split into compartments/panels, shorten labels, increase canvas; report the layout warning |
| Time budget | an honest partial SVG + result.json is written early; improve incrementally |

## Minimal example (synthetic, not an evaluation case)

```bash
python3 "$SKILL_DIR/scripts/run_case.py" \
  --input "$SKILL_DIR/examples/mechanism_case/input" \
  --work /tmp/ex-work --out /tmp/ex-out
```

`examples/mechanism_case/input/` contains a synthetic source text, case.json and
task.md; `examples/chart_case/input/` a CSV table; `examples/edit_case/input/` a
small SVG. `examples/example_outputs/` shows generated SVG/JSON/MD (labelled
example, not a formal answer). Expected: `status: success`, editable SVG with
`<text>` labels and `data-source-quote` on every node/edge, 300-DPI PNG,
text-extractable PDF, and `arrow_sources.md` with one quoted row per arrow.

Run all self-tests:

```bash
python3 "$SKILL_DIR/tests/run_selftest.py"
```

## Files

- `scripts/run_case.py` — one-command orchestrator (inventory -> extract -> plan -> render/edit -> export -> validate -> result).
- `scripts/plan_builder.py` — workorder/case normalisation, source-span mining, chart ingestion, evidence enrichment, receptor routing, plan -> spec.
- `scripts/relation_audit.py` — active/passive direction and relation-kind audit; loss-of-function polarity.
- `scripts/build_figure.py` — native-SVG renderer: compartments, glyph semantics, evidence states, auto legend, native charts.
- `scripts/export_figure.py` — SVG -> PNG/PDF with a long fallback chain and independent inspection.
- `scripts/validate_figure.py` — provenance, per-arrow quotes, direction, glyph, compartment, legend, data and export checks.
- `scripts/finalize_result.py` — contract fields, content map, arrow ledger, versions, uncertainty, change records.
- `scripts/edit_svg.py` — id-based source-preserving SVG patching.
- `scripts/extract_sources.py` — PDF/text/CSV/DOCX/XLSX extraction with page/block evidence.
- `scripts/inventory_case.py` — case/material/output-contract discovery.
- `scripts/common.py` — shared helpers (stdlib only).
- `assets/`, `reference/`, `examples/`, `tests/`, `README.md`, `SUBMISSION.md`, `CHANGELOG.md`.

## Rules for the harness agent

- Prefer running the scripts to re-implementing them; they encode the checks.
- Curation beats decoration: a correct 8-entity pathway with anchored arrows
  scores above a dense figure with invented nodes.
- Put every ambiguity into `result.json.uncertainty` with the exact source
  location, and every unresolved problem into `exceptions`.
- Do not claim a platform score or comparison you did not run. Local self-tests
  are labelled as self-tests; the platform runs the official cases.
- Keep the run inside the case budget (64 model requests, 900 s, 16384 tokens
  per response).
- Never put credentials, tokens or personal absolute paths in submitted text.
