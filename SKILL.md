---
name: biopath-fig
description: Build publication-grade, editable biological mechanism, pathway, flowchart and data figures from case materials. Use when a task asks for a mechanism diagram, pathway schematic, process flow or data chart and needs an editable source (layered SVG plus JSON spec), PNG/PDF exports, a legend that matches the drawing, per-element provenance back to the source material, and explicit uncertainty for unknown relations.
---

# biopath-fig

Turns `/input/case.json` + `/input/task.md` + supplied materials into a
traceable figure package under `/app/output`. The renderer is deterministic
and pure Python; SVG is the editable source, PNG/PDF are exports, and a JSON
spec records every entity, edge, legend item and geometry value.

## Non-negotiables

1. Every entity and every edge must carry an evidence locator (`M1:p3`,
   `M2:table1`) copied from `ingest.json`, or `inferred: true` plus a `note`.
   Never invent support.
2. Never invent data. Chart numbers must come from a supplied table; a
   mechanism claim that is not in the material is drawn as `unknown`
   (dotted, `?`) and listed in `uncertainty`.
3. Inhibition is a T-bar, activation a filled arrow, binding an open circle,
   transport a double chevron. Never draw a negative regulation as a plain
   arrow.
4. A transmembrane receptor sits on the membrane band; a nuclear protein sits
   inside the nucleus box. Do not put a receptor inside the cytoplasm.
5. The figure ships with a legend generated from the same style objects as
   the drawing; if you hide or hand-edit it, the legend check fails.

## Locate the skill

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
if [ ! -f "$SKILL_DIR/SKILL.md" ]; then
  SKILL_DIR="$(dirname "$(find /skills /app -maxdepth 5 -name SKILL.md 2>/dev/null | head -1)")"
fi
BP="python3 $SKILL_DIR/scripts/biopath.py"
```

## Workflow (follow in order)

### 0. Environment check

```bash
$BP doctor
```

Read `verdict`: `svg` must be ok; `png`/`pdf` should be ok. If a converter is
missing, continue — the SVG is still a valid deliverable — but record the
missing format in `result.json.limitations`.

### 1. Ingest the actual materials

```bash
$BP ingest --case /input/case.json --task /input/task.md \
           --out /app/work/ingest.json --work /app/work
```

Read `ingest.json`: `materials[]` (ref, name, kind, pages, extraction,
text_path), `warnings`, `case`, and `task_text`. Open the extracted text in
`/app/work/text/M*.txt`. For scans or figure-only PDFs the text may be empty:
inspect the actual file with the platform PDF/render/OCR tools, and cite the
page you used. Do not assume content from file names.

### 2. (Optional) Get relation candidates

```bash
$BP extract --ingest /app/work/ingest.json --out /app/work/candidates.json
```

Candidates are retrieval leads only: check the cited sentence, negation flag
and direction. They are never auto-converted into edges.

### 3. Author `/app/work/spec.json`

Use the schema in `resources/spec_guide.md`. Minimum decisions:

- `kind`: `mechanism` for a signalling/pathway schematic, `flowchart` for a
  process/decision flow, `chart` for a data plot.
- `meta.case_id`: copy the case id from `case.json` (do not rename it).
- `meta.source_refs`: the M-refs actually used.
- `compartments`: outside → membrane → cytoplasm → nucleus, only those the
  material supports. Templates: `resources/compartments.json`.
- `entities`: label, type, compartment, `canonical_id`, `species`, aliases,
  `evidence`. Naming rules: `resources/entity_naming.md`.
- `edges`: source, target, one of the controlled `relation` values
  (`activation`, `inhibition`, `binding`, `phosphorylation`,
  `ubiquitination`, `transport`, `recruitment`, `transcription`,
  `translation`, `catalysis`, `unknown`), `certainty`
  (`established`/`proposed`/`unknown`), `evidence`. Set `feedback: true` on
  every back edge. Semantics: `resources/arrow_semantics.json`.
- `encodings`: only when the material supplies values for the mapped field.
  A fill encoding colours entities by that data field and adds the scale to
  the legend.
- `uncertainty`: one entry per unknown/proposed relation or ambiguous entity.

If the task specifies an `output_contract`, read it from `case.json` and keep
its field names; `run` echoes it into `result.json`.

### 4. Render, export, validate, write result

```bash
$BP run --case /input/case.json --spec /app/work/spec.json \
        --ingest /app/work/ingest.json --out /app/output
```

This writes:

| File | Content |
|---|---|
| `figure.svg` | layered editable source (live text, named groups, `data-*` provenance) |
| `figure.png` | raster export (default 300 dpi) |
| `figure.pdf` | vector export |
| `spec.json` | laid-out editable spec (geometry + semantics) |
| `provenance.json` | per-element evidence, source hashes, data rows |
| `validation.json` | every semantic/legend/geometry/export check |
| `changes.json` | run and patch history |
| `result.json` | contract echo, status, counts, sources, uncertainty, limits |

Exit code is 0 even for a partial figure; read `result.json.status`.

### 5. Fix and re-run when a check fails

Read `validation.json`. The important failure checks are S03 (dangling edge),
S04 (relation outside vocabulary), S05 (missing provenance), S07 (compartment
placement), S11 (legend coverage), S12 (glyph semantics), E02/E03 (export).
Patch the spec instead of the SVG:

```bash
$BP patch --spec /app/work/spec.json --out /app/work/spec.v2.json \
          --edit "entity:egfr:label=EGFR" --edit "edge:e11:certainty=proposed" \
          --changes /app/work/changes.patch.json
$BP run --case /input/case.json --spec /app/work/spec.v2.json --out /app/output
```

The SVG can also be edited directly in Inkscape/Illustrator (text is live and
layers are named); re-export with `$BP export --svg figure.svg --out figure.png`.
Keep the spec as the semantic source of truth.

### 6. Self-review before finishing

- `result.json.case_id` equals the case id; every required contract field is present.
- Every `entity` and `edge` in `provenance.json` has a locator that exists in `ingest.json`.
- Legend items are exactly the relations/compartments/encodings used.
- No `unknown` edge is marked `established`; proposed edges are dashed.
- PNG opens at the required size/dpi; PDF opens and its page is non-empty.
- `limitations` lists anything not achieved (missing format, unreadable source,
  unresolved ambiguity). Never hide a failure.

## Handling difficult inputs

| Situation | Action |
|---|---|
| Material is a scanned PDF/image with no text | OCR or inspect the page visually; record the page as evidence; if unreadable, mark affected entities `inferred: true` with a note and list the limit |
| Gene vs protein ambiguous | Use the protein for signalling figures, record the ambiguity in `uncertainty`, do not italicise the protein label |
| Direction missing ("A and B interact") | `relation: binding` (no direction) or `unknown`; never guess activation direction |
| Material contradicts itself | Prefer the primary figure/table for numbers; record the contradiction in `uncertainty`; do not average or invent |
| More than ~45 entities / 90 edges | Split into panels (several specs and outputs) or omit unsupported detail; warn in `limitations` |
| Font missing | `doctor` lists available families; set `theme.font_family` to DejaVu Sans or Liberation Sans |
| PNG/PDF converter fails | Keep `figure.svg`, set status `partial`, list the missing export and error in `limitations` |
| Case has no usable materials | Write `result.json` with `status: "failed"`, explain what is missing; do not fabricate a figure |
| Chart data table is absent | Do not draw a chart; report `status: "failed"` or a `partial` mechanism figure if the task allows |

## Minimal example (synthetic, not a case result)

```bash
$BP selfcheck
# or
$BP run --spec "$SKILL_DIR/examples/example_spec.json" --out /tmp/example-out
```

`examples/example_spec.json` is a synthetic EGFR/MAPK demonstration; it is
labelled "EXAMPLE ONLY" and must not be reused as an answer.

## Resources

- `resources/spec_guide.md` — full schema with examples
- `resources/entity_naming.md` — gene/protein, species, complexes, identifiers
- `resources/arrow_semantics.json` — glyph/colour vocabulary and rules
- `resources/compartments.json` — layout templates
- `resources/palette.json` — colour-blind-aware palette
- `resources/validation_rules.md` — what each check proves
- `examples/example_spec.json`, `examples/example_chart_spec.json` — synthetic demos
- `README.md` — installation, method, limits, maintenance
