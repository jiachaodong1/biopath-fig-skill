# Entity naming and disambiguation rules

Use these rules when turning a sentence into `entities[]` in the spec. Every
entity keeps its `label`, optional `aliases`, `canonical_id` and `species`;
this is what makes the figure auditable.

## Gene vs protein (the most common error)

| Species | Gene symbol | Protein | Example |
|---|---|---|---|
| Human | UPPERCASE, italic | roman, same letters | *EGFR* gene → EGFR protein |
| Mouse | Title case, italic | roman uppercase | *Egfr* → EGFR |
| Rat | Title case, italic | roman uppercase | *Egfr* → EGFR |
| Zebrafish | lowercase, italic | roman uppercase | *egfra* → Egfra |
| Fly | capitalised, italic | roman | *Egfr* → EGFR |
| Yeast | uppercase, italic | roman | *CDC42* → Cdc42 |
| C. elegans | lowercase-italic with hyphen | roman uppercase | *egl-15* → EGL-15 |

In SVG the renderer italicises `type: "gene"` labels automatically. A protein
card must not carry an italic gene label. If the material says "EGFR mRNA",
the entity is the gene/transcript, not the protein. If the material is
ambiguous, use the protein entity (most signalling figures) and record the
ambiguity in `uncertainty`.

## Approved identifiers

Prefer one authoritative identifier per entity, in `canonical_id`:

- Human genes/proteins: HGNC (`HGNC:3236`) or UniProt (`P00533`)
- Mouse: MGI (`MGI:95294`); Rat: RGD; Zebrafish: ZFIN; Fly: FlyBase; Worm: WormBase
- Small molecules: ChEBI or PubChem CID
- Complexes: name the members and the source (e.g. "SOS1–GRB2 complex"), do not invent an ID

If no identifier is given in the material, leave `canonical_id` empty rather
than guessing. Record the ambiguity instead.

## Families, complexes, isoforms

- A family ("ERBB receptors") is one entity of type `complex` only if the
  material treats it as one; otherwise draw the members named in the material
  and do not imply the rest.
- A complex is not a gene. Use `type: "complex"`, list members in `sublabel`.
- Isoforms are distinct entities only if the material distinguishes them;
  otherwise note the isoform in `sublabel`.

## Synonyms and homonyms

- Put every synonym from the material in `aliases`; use the current approved
  symbol as `label`.
- Same symbol in different species must be two entities with different
  `species` and a species prefix in the label when both appear.
- A token that could be a gene or a protein must be resolved from context
  (antibody/WB → protein; mRNA/qPCR → transcript; perturbation of expression
  → gene). If unresolved, record it in `uncertainty` and use `unknown` for
  relations that depend on that resolution.

## Minimum entity record

```json
{
  "id": "egfr",
  "label": "EGFR",
  "type": "receptor",
  "species": "Homo sapiens",
  "canonical_id": "HGNC:3236",
  "aliases": ["ERBB1", "HER1"],
  "compartment": "membrane",
  "transmembrane": true,
  "evidence": ["M1:p3"],
  "confidence": "high"
}
```

Do not put unsupported data into `data` (expression, fold change, confidence).
Only copy values that appear in a cited table, figure or text; keep the
locator in `evidence`.
