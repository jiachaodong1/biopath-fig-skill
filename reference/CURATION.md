# Curation guide (the scientific step)

The automatic builder is a *candidate generator*. On a real paper it can miss a
relation, split a sentence the wrong way, or attach the wrong compartment.
Curation is the step where the agent (or a human) makes the figure defensible.
It is deliberately a small JSON edit followed by one re-run.

## 1. Run once and read the evidence

```bash
python3 "$SKILL_DIR/scripts/run_case.py" --input /input --work /app/work --out /app/output
sed -n '1,80p' /app/work/materials_digest.md
sed -n '1,40p' /app/output/arrow_sources.md
```

`materials_digest.md` lists every source span with its block id; that is the
vocabulary you should quote. `arrow_sources.md` shows which arrows are already
verified and which are drawn as unknown.

## 2. Fix entities first

Open `/app/work/plan.json`. For each entity:

- `label`: the exact spelling in the source. Keep `TGF-beta` vs `TGF-β` as the
  source writes it; keep gene symbols as symbols (`COL1A1`), protein names as
  names (`collagen I`).
- `type`: `gene` (italic in the figure), `protein`, `complex`, `metabolite`,
  `cell_type`, `drug`, `process`, `note`.
- `compartment`: `extracellular`, `plasma membrane`, `cytoplasm`, `nucleus`,
  `mitochondrion`, `endoplasmic reticulum`, `golgi`, `endosome`, `lysosome`.
  A receptor with a transmembrane domain belongs to `plasma membrane`; a
  secreted ligand to `extracellular`; a transcription factor to `nucleus` when
  it acts there.
- `source.quote`: one exact sentence from the materials. If you cannot find
  one, leave it empty and the figure will mark the node as unsourced rather
  than inventing a claim.

## 3. Fix relations (direction and kind)

For each relation:

- `from` / `to`: entity ids, not labels. `A activates B` is `from: A, to: B`.
- `kind`: choose from the controlled vocabulary. `inhibition` is a T-bar, not
  an arrow. `binding` is a plain line. `phosphorylation` adds a P badge.
- `source.quote`: the sentence that states this relation. Prefer the sentence
  with both labels; do not use the paper title.
- If the sentence says "B is activated by A", either write `from: A, to: B` or
  let the audit swap it for you. Never write `from: B, to: A` for that sentence.
- If the source is genuinely ambiguous, write `"evidence_state": "unverified"`
  and leave the quote; the arrow will be dashed with a `?` and listed in
  `exceptions`.
- If the source gives no direction at all (e.g. "A and B interact"), use
  `kind: "binding"`. Do not use an activation arrow.

## 4. Mark the plan curated and rebuild

Add:

```json
"curation": {"state": "curated", "by": "agent", "notes": "checked against Figure 3 caption"}
```

then re-run the same command. A curated plan is reused; only geometry and
exports are rebuilt. The direction audit still runs, but a curated direction is
reported, not silently changed.

## 5. Check the result before stopping

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json'))
print(r['status'], r['verification']['counts'])
print('exceptions:', [(e['code'], e['severity']) for e in r['exceptions']])
print('arrows:', r['arrow_sources'])
PY
```

Fix `fail` checks, not the report. A `partial` result with an honest limitation
is better than a `success` with an invented arrow.

## Worked example (synthetic)

Source: `TGF-beta binds TGFBR2 at the plasma membrane and activates SMAD3.
Activated SMAD3 is phosphorylated by TGFBR2 and forms a complex with SMAD4.
The SMAD3-SMAD4 complex translocates to the nucleus, where it promotes COL1A1
transcription. IL-6 inhibits SMAD3 activation. Loss of SMAD3 reduces COL1A1
expression.`

Resulting arrows (from `arrow_sources.md`):

| from -> to | kind | evidence | why |
|---|---|---|---|
| TGF-beta -> TGFBR2 | binding | verified | "binds" is symmetric |
| TGFBR2 -> SMAD3 | phosphorylation | verified | passive "is phosphorylated by" |
| SMAD3 -> SMAD4 | binding | verified | "forms a complex with" |
| SMAD3-SMAD4 complex -> COL1A1 | transcription | verified | "complex ... promotes ... transcription" |
| IL-6 -> SMAD3 | inhibition | verified | "inhibits" |
| SMAD3 -> COL1A1 | activation | verified | "Loss of SMAD3 reduces COL1A1" is flipped |
| TGF-beta -> TGFBR2 | binding | verified | ligand-receptor |
| TGFBR2 -> SMAD3 | phosphorylation | verified | the activation is routed through the receptor |

The direct `TGF-beta -> SMAD3` activation edge in the raw text is superseded by
the receptor-routed edge; it remains in `arrow_sources.json` with
`"drawn": false` and a `superseded_reason`.
