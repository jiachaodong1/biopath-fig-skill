# Examples — synthetic, not case results

Both files are **fabricated demonstrations of the interface**, clearly labelled
"EXAMPLE ONLY". They must not be submitted as answers to any case and their
values must not be reused as data.

| File | Demonstrates | Run |
|---|---|---|
| `example_spec.json` | mechanism: 4 compartments, membrane receptor, RTK→MAPK cascade, nucleus, drug inhibition, proposed feedback loop, auto legend, provenance | `python3 scripts/biopath.py run --spec examples/example_spec.json --out /tmp/example-mechanism` |
| `example_chart_spec.json` | data chart: grouped bars, error bars, significance bracket, group colours, source note, per-row provenance | `python3 scripts/biopath.py run --spec examples/example_chart_spec.json --out /tmp/example-chart` |

`python3 scripts/biopath.py selfcheck` renders the mechanism example in a
temporary directory and prints the validation summary (PNG/PDF export status
included).

Expected result: validation `pass` or `warn` with no `fail`; SVG, PNG and PDF
written. The examples carry placeholder evidence `M1:p2`… and no ingest file,
so check S06 warns — that is intentional and shows how missing evidence
resolution is surfaced rather than hidden.
