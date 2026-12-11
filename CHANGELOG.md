# Changelog

## 2.0.0 — source-bound arrows and direction audit

- **New `relation_audit.py`**: every relation is re-read against its exact
  source sentence. Active voice, passive voice ("B is phosphorylated by A"),
  `downstream of` / `upstream of`, and loss-of-function phrasing ("Loss of A
  reduces B" -> A promotes B) are handled. Reversed mined edges are swapped and
  recorded; edges without a directional construction are marked `unverified`
  and drawn as unknown instead of as a factual arrow.
- **Per-arrow source ledger**: `arrow_sources.json` / `arrow_sources.md` list
  every edge with `from`/`to`, kind, evidence state, document/page/block, the
  verbatim quote, character offsets and the audit result. SVG edge groups now
  carry `data-source-quote`, `data-source-status`, `data-quote-start/end` and
  `data-direction-audit`.
- **Evidence-aware rendering**: `verified` -> normal glyph; `inferred` ->
  dashed; `unverified` / `unsupported` / `unsourced` -> grey dotted with a `?`
  badge plus a legend entry. Legend entries are generated from what is drawn.
- **Receptor-mediated routing**: when a sentence says a ligand binds a
  membrane receptor and activates an intracellular target, the literal
  ligand -> target edge is superseded by the receptor -> target edge and marked
  `inferred`; the literal edge stays in the plan for audit.
- **Edit-mode fix**: nested `input/case.json` layouts are handled, so a
  source-preserving edit works when the task directory contains an `input/`
  wrapper. Untouched ids are preserved.
- **Export hardening**: added ImageMagick, LibreOffice (`soffice`) SVG -> PDF,
  and `pdftoppm` / `pdftocairo` fallbacks; PNG inspection reads IHDR/pHYs and
  PDF inspection falls back to `pdftotext` / `pdfinfo` / `pdffonts` when
  PyMuPDF/Pillow are absent.
- **Result contract**: `result.json` now includes `arrow_sources`, `versions`,
  `export_checks`, per-arrow evidence and drawn/superseded flags, while keeping
  the platform's original fields (`case_id`, `status`, `editable_source`,
  `export_artifact`, `content_map`, `compliance_checks`, `exceptions`).

## 1.1.0

- Compartment-aware native SVG renderer, glyph semantics, auto legend,
  provenance checks, chart ingestion, source-preserving edit, export fallbacks.
