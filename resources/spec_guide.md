# Spec authoring guide (biopath-fig schema 1.0)

The spec is the editable source of truth. The renderer only draws what the spec
declares; every entity and edge must carry an evidence locator.

## Top level

```json
{
  "schema_version": "1.0",
  "kind": "mechanism",                  // mechanism | flowchart | chart
  "meta": {
    "title": "EGFR/MAPK signalling",
    "subtitle": "Schematic, not a data figure",
    "case_id": "case-001",
    "figure_id": "Figure 3",
    "source_refs": ["M1:p3", "M2:table1"],
    "require_evidence": true,
    "edge_labels": true,
    "show_legend": true,
    "notes": "Optional caption / caveat"
  },
  "canvas": {"width": 1400, "margin": 36, "dpi": 300},
  "theme": {"font_family": "DejaVu Sans"},
  "compartments": [],
  "entities": [],
  "edges": [],
  "encodings": [],
  "legend": {"mode": "auto"},
  "uncertainty": []
}
```

`canvas.height` may be omitted: layout grows it to fit. `width` stays fixed so
the exported PNG has a predictable size.

## Compartments

```json
{"id": "membrane", "label": "Plasma membrane", "type": "membrane", "order": 1}
{"id": "nucleus", "label": "Nucleus", "type": "nucleus", "order": 3,
 "parent": "cytoplasm"}
```

`type` is one of extracellular, membrane, cytoplasm, nucleus, organelle, lumen,
cell. `parent` nests a box inside a band (used for the nucleus). `x/y/w/h` may
be given to pin geometry; otherwise the layout engine computes it.

## Entities

```json
{
  "id": "egfr",
  "label": "EGFR",
  "type": "receptor",              // protein | receptor | kinase | phosphatase | gene |
                                   // transcription_factor | complex | small_molecule | drug |
                                   // ion | metabolite | cell | organelle | phenotype | other
  "compartment": "membrane",
  "transmembrane": true,
  "canonical_id": "HGNC:3236",
  "species": "Homo sapiens",
  "aliases": ["ERBB1"],
  "sublabel": "RTK",
  "evidence": ["M1:p3"],
  "confidence": "high",
  "data": {"log2FC": 1.4},
  "note": ""
}
```

Optional `x`, `y`, `w`, `h` pin the card. `inferred: true` plus a `note` is the
only alternative to an evidence locator, and is reported as an uncertainty.

## Edges

```json
{
  "id": "e1",
  "source": "egfr",
  "target": "grb2",
  "relation": "binding",           // activation | inhibition | binding | phosphorylation |
                                   // ubiquitination | transport | recruitment | transcription |
                                   // translation | catalysis | unknown
  "certainty": "established",      // established | proposed | unknown
  "evidence": ["M1:p4"],
  "label": "binding",
  "feedback": false,
  "route": "orthogonal"            // orthogonal | straight (optional)
}
```

Use `feedback: true` for a back edge (it is routed around the margin and
excluded from the layered ranking). Never draw an inhibition as an activation
arrow: the validator checks the glyph. A relation the material does not state
must be `unknown` and listed in `uncertainty`; it is rendered dotted with `?`.

## Data encodings

```json
{
  "id": "fill_log2fc",
  "channel": "fill",
  "maps_to": "log2FC",
  "domain": [-2, 0, 2],
  "palette": ["#2166AC", "#67A9CF", "#F7F7F7", "#FDDBC7", "#B2182B"],
  "legend_title": "log2 fold change",
  "source_table": "M2:table1",
  "note": "values copied from table 1; do not infer unlisted nodes"
}
```

For mechanism figures, `channel: "fill"` maps an entity `data` field to fill
colour and the auto legend draws the scale. For charts, `group`/`fill` selects
the series palette; `maps_to` must be a real data field.

## Chart spec

```json
{
  "kind": "chart",
  "chart": {
    "type": "bar",                 // bar | line | scatter | dot
    "x": "gene", "y": "log2FC", "group": "condition",
    "error": "sd", "show_values": true, "zero_line": true,
    "xlabel": "Gene", "ylabel": "log2 fold change",
    "significance": [{"x1": "TP53", "x2": "EGFR", "y": 1.8, "label": "*"}],
    "source_note": "Data: M2:table1"
  },
  "data": [{"gene": "TP53", "condition": "WT", "log2FC": 1.4, "sd": 0.2}]
}
```

Values must be copied from the source table; never synthesise a bar. Every
row is echoed in `provenance.json`.

## Uncertainty block

```json
[{"about": "edge:e6", "issue": "direction not stated in the text",
  "action": "rendered as a dotted edge with a '?'; listed as unknown"}]
```

The validator reports any `relation: unknown` that is marked `established`.

## Editing after delivery

The SVG contains live text and named layers; the JSON spec is the layout
source. Apply changes through `biopath.py patch` so a change log is recorded,
then re-run `biopath.py run` to re-export everything. See `README.md`.
