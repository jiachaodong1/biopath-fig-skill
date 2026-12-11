# Validation rules (what the checker actually enforces)

`biopath.py run` writes `validation.json` with one entry per check. `fail`
blocks a "success" status; `warn` is recorded and surfaced in `result.json`.
Status is `pass` only when every check passes, `warn` when any warning exists,
`fail` when any check fails.

| ID | Check | Severity when triggered | What it proves |
|---|---|---|---|
| S01 | Spec structure | fail | The spec has a supported kind, canvas and element lists |
| S02 | Unique ids | fail | No two entities/edges share an id |
| S03 | Edge endpoints | fail | Every edge connects declared entities |
| S04 | Relation vocabulary | fail / warn | Relations are in `arrow_semantics.json`; free text mapped to `unknown` is reported |
| S05 | Provenance presence | fail (strict) | Every entity and edge has an evidence locator, or is explicitly inferred with a note |
| S06 | Evidence references resolve | warn | `M1:p3`-style refs match `ingest.json` materials |
| S07 | Compartment containment | fail | Entity centres are inside their compartment; transmembrane cards straddle the membrane band |
| S08 | Entity overlap | warn | Cards do not materially overlap |
| S09 | Label fit | warn | Labels fit their cards |
| S10 | Feedback loop marking | warn | Cycles are explained by at least one `feedback: true` edge |
| S11 | Legend coverage | fail / warn | Used relations, compartments and encodings appear in the legend; types get swatches when ≤8 |
| S12 | Arrow semantics | fail / warn | Inhibition uses T-bar, binding circle, unknown open arrow; uncertain edges are non-solid |
| S13 | Compartment topology | fail / warn | Membrane exists for transmembrane entities; outside→inside order preserved |
| S14 | Readability budget | warn | Entity/edge density remains legible |
| S15 | Uncertainty marking | warn | `unknown` relations are not marked established |
| S16 | Flowchart topology | pass | Layered top-down flow computed |
| S17 | Data encoding applied | warn | Declared encodings map to actual entity data fields |
| S18 | Legend visibility | warn | A legend exists when there is something to decode |
| E01 | SVG parses and stays editable | fail / warn | SVG is valid XML, has live `<text>` and named layers |
| E02/E03 | PNG / PDF export | fail | Export exists, non-empty, with recorded dimensions |
| E04 | Raster resolution | warn | PNG ≥ 200 dpi for print use |
| C01–C06 | Chart checks | fail / warn | Data rows exist, y values are finite, categories/errors complete, source attributed, encodings resolve, series legend present |

## Deliberate non-checks

- The checker does not decide whether a biological statement is true. That is
  the job of the evidence locator and the human/LLM reviewer.
- It does not enforce a particular layout style, colour or font; it enforces
  that whatever is drawn is self-consistent and traceable.
