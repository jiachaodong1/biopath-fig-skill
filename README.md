# biopath-fig

**A provenance-first skill for editable biological mechanism, pathway,
flowchart and data figures.**

Given a case (`case.json`, `task.md`, papers/figures/tables), the skill
extracts the materials, helps you express the mechanism as a structured spec,
and deterministically renders it to a layered SVG, PNG and PDF with a matching
legend, a validation report, and a per-element provenance trail.

- Version: 1.0.0 (schema 1.0)
- License: MIT
- Python: 3.8+ (standard library only for rendering)
- Optional: `cairosvg` (recommended for PNG/PDF), Pillow (PNG metadata check),
  `pdftotext`/`pypdf`/PyMuPDF (PDF text), `tesseract` (OCR). The tool reports
  what is missing and degrades honestly rather than fabricating outputs.

## Install

Copy this directory where your agent loads skills, e.g.
`/skills/weekly-skill/`. The entry point is `SKILL.md`; the CLI is
`scripts/biopath.py`.

```bash
python3 scripts/biopath.py doctor      # environment report
python3 scripts/biopath.py selfcheck   # synthetic end-to-end test
```

## Quick start

```bash
BP="python3 /skills/weekly-skill/scripts/biopath.py"
$BP ingest --case /input/case.json --task /input/task.md \
           --out /app/work/ingest.json --work /app/work
# author /app/work/spec.json (see resources/spec_guide.md)
$BP run --case /input/case.json --spec /app/work/spec.json \
        --ingest /app/work/ingest.json --out /app/output
```

Outputs: `figure.svg`, `figure.png`, `figure.pdf`, `spec.json`,
`provenance.json`, `validation.json`, `changes.json`, `result.json`.

## Method

1. **Ingest** (`bp_ingest.py`) — inventories every actual file (not just paths
   named in JSON), hashes it, extracts text by type (PDF, CSV/TSV/XLSX, DOCX,
   JSON, images via OCR when available), and writes page-level locators.
2. **Candidate extraction** — a bilingual (EN/ZH) trigger lexicon proposes
   relation sentences with direction, negation and confidence. These are
   *leads*, never automatic edges.
3. **Spec** — the agent (or a person) authors entities, edges, compartments,
   encodings and uncertainty, each with an evidence locator. The schema is
   documented in `resources/spec_guide.md` and formalised in
   `resources/spec_schema.json`.
4. **Layout** (`bp_core.py`) — compartment bands, nested nucleus, topological
   ranks from directional edges (feedback excluded), membrane-spanning
   receptors, data-driven fill colours.
5. **Render** (`bp_render.py`, `bp_chart.py`) — plain SVG: named layers,
   semantic ids (`entity:egfr`, `edge:e3`), `data-*` provenance, live `<text>`,
   one arrow marker per relation class, an auto legend drawn from the same
   style objects, and orthogonal routing scored against entity obstacles.
6. **Export** — cairosvg first, then rsvg-convert/Inkscape/ImageMagick/
   Chromium fallbacks; every attempt is recorded with converter, bytes,
   dimensions and dpi.
7. **Validate** (`bp_validate.py`) — 20+ checks covering structure, ids,
   endpoints, vocabulary, provenance, evidence resolution, containment,
   overlap, label fit, cycles, legend coverage, arrow semantics, topology,
   readability, uncertainty, encodings, legend visibility and exports.
8. **Result** — `result.json` echoes the case `output_contract`, keeps
   `case_id`, reports status/validation/limitations and never overwrites a
   failure with a success claim.

## Editing after delivery

- **SVG**: text is live, layers are named (`layer:compartments`,
  `layer:entities`, `layer:edges`, `layer:legend`). Change a label in Inkscape/
  Illustrator and export.
- **JSON spec**: change semantics or geometry and re-run `biopath.py run`.
- **Audited edits**: `biopath.py patch ... --changes changes.json` records
  before/after values; `biopath.py diff` compares two specs.

## Design choices that matter

- **Semantics are encoded twice** (colour + end glyph) so the figure survives
  greyscale printing; the legend is generated from the same vocabulary file.
- **Uncertainty is visible**: `unknown` relations are dotted with `?`,
  proposed edges are dashed, and both appear in `uncertainty`.
- **Evidence is a first-class field**, not a footnote: the validator fails
  when an element has neither a locator nor an explicit inference note.
- **No data invention**: charts render only rows from the spec; each row is
  echoed in provenance.

## Limitations

- The LLM/author decides the biology; the tool checks consistency and
  traceability, not truth.
- Very dense figures (>45 entities / >90 edges) are flagged; split into panels.
- Scanned PDFs need OCR or visual inspection; extraction quality is reported.
- Fonts are referenced by family name; PDF export embeds whatever the local
  renderer has. Use `doctor` to confirm a font exists.
- Charts support bar/grouped bar, line, scatter and dot/lollipop; no faceting,
  heatmaps or survival curves yet.
- If no SVG→PNG/PDF converter exists, only SVG is produced and the status is
  `partial` (clearly recorded).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `no SVG->png converter` | install cairosvg or rsvg-convert; SVG remains valid |
| `S05` provenance fail | add `evidence: ["M1:p3"]` or `inferred: true` + `note` |
| `S07` containment fail | set `transmembrane: true` + `compartment: "membrane"`; put nuclear entities in the nucleus |
| `S11` legend fail | remove manual legend overrides; relations/encodings are auto-added |
| Overlapping labels | reduce `edge_labels`, pin `x/y`, or split panels |
| Wrong flow order | add missing directional edges; mark back edges `feedback: true` |

## Maintenance

- Vocabulary: edit `resources/arrow_semantics.json` (keep glyphs in the five
  supported classes).
- Palette: `resources/palette.json` (Okabe-Ito groups, ColorBrewer scales).
- New checks: add to `bp_validate.py` and document the id in
  `resources/validation_rules.md`.
- Versioning: bump `VERSION` and `SCHEMA_VERSION`; keep old specs readable by
  normalisation (unknown fields are preserved).

## Repository layout

```
SKILL.md
README.md
scripts/  biopath.py bp_core.py bp_ingest.py bp_render.py bp_chart.py bp_validate.py
resources/ arrow_semantics.json palette.json compartments.json spec_guide.md
           spec_schema.json entity_naming.md validation_rules.md
examples/ example_spec.json example_chart_spec.json README.md
```
