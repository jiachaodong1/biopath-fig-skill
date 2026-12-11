# Direction audit and source binding

This note explains exactly how an arrow becomes a defensible claim in this
Skill. The code is `scripts/relation_audit.py`; the results appear in
`plan.direction_audit`, `arrow_sources.json` and every SVG `<g class="edge">`.

## What is audited

For each relation the audit receives:

- the **verbatim source sentence** (`source.quote`);
- the labels and aliases of the `from` and `to` entities;
- the declared relation `kind` (activation, inhibition, binding, ...).

It returns a status plus the sentence and character span it used.

| status | when | what the figure does |
|---|---|---|
| `verified` | the sentence states the relation in the declared direction | draws the normal glyph |
| `corrected` | the sentence states the opposite direction | auto-mined plans swap endpoints; curated plans are flagged |
| `corrected_applied` | a swap was applied and recorded | draws the normal glyph |
| `unverified` | both endpoints occur, but no directional construction connects them | grey dotted + `?` |
| `not_in_quote` | an endpoint (or alias) is absent from the quote | grey dotted + `?` |
| `no_quote` | no quote was supplied | grey dotted + `?` |

## Constructions understood

- **Active**: `A activates B`, `A promotes B transcription`, `A binds B`,
  `A phosphorylates B`, `A transports B`.
- **Passive**: `B is activated by A`, `B was phosphorylated by A`,
  `B is inhibited by A` -> A -> B.
- **Directional cues**: `B downstream of A` -> A -> B; `A upstream of B` ->
  A -> B; `A is required for B` -> A -> B.
- **Loss of function**: `Loss / knockdown / deletion / depletion / silencing of
  A reduces B` -> A positively regulates B. The effective kind becomes
  `activation` and the change is recorded (`kind_original`).
- **Binding is symmetric**: `A binds B` and `B binds A` are the same claim, so
  the arrow order is irrelevant.
- **Complex labels**: `SMAD3-SMAD4 complex` also matches "the complex" in a
  sentence; the alias match is recorded in the audit note.

## What is *not* claimed

The audit is deliberately conservative:

- a verb found somewhere in the sentence but not connecting the endpoints is
  not enough for `verified`;
- a relation with no quote is not silently kept as a fact;
- a receptor-routed edge is marked `inferred`, never `verified`, because the
  sentence supports ligand -> receptor and ligand -> target, not the routing
  itself;
- a curator can override an audit only by editing the plan; the audit result is
  still written so the override is visible.

## Source binding

`enrich_plan()` in `scripts/plan_builder.py` runs before rendering:

1. If an entity or edge has no quote, it is anchored to the best source
   sentence containing its label(s); the source status becomes
   `auto_anchored`.
2. If the quote can be located in the block text, `quote_start` / `quote_end`
   (character offsets in that block) are recorded.
3. Every SVG node and edge group gets:

   ```xml
   data-source-doc="paper.pdf"
   data-source-page="3"
   data-source-block="p3-b12"
   data-source-status="verified"
   data-source-quote="TGF-beta binds TGFBR2 ..."
   data-quote-start="214" data-quote-end="267"
   ```

4. `arrow_sources.json` is the machine-readable ledger; `arrow_sources.md` is
   the human-review table. Both are regenerated on every run.

## Reviewer checklist

- Every arrow has a row in `arrow_sources.md` with a non-empty quote.
- Every quote occurs verbatim in the named document/block.
- `evidence_state` is `verified` for factual arrows; anything else is visibly
  marked in the figure and explained in `exceptions` / `uncertainty`.
- The legend has one entry per drawn relation kind and evidence state.
- `REL-DIRECTION` is `pass` (or only warns about arrows drawn as unknown).
