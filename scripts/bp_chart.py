#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bp_chart -- data-driven SVG charts (bar, grouped bar, line, scatter, dot).

Values are plotted from the spec's data rows only; the renderer never invents
numbers. Axes, ticks, error bars, significance brackets and the legend are all
generated from the same data table that is exported in provenance.json.
"""
import math

from bp_core import VERSION, esc, num, text_width, wrap_text, slug, load_palette


def nice_ticks(lo, hi, n=5):
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return [0.0]
    if lo == hi:
        lo, hi = lo - 1.0, hi + 1.0
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / max(1, n)))
    for mult in (1, 2, 2.5, 5, 10):
        if span / (step * mult) <= n:
            step *= mult
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    guard = 0
    while v <= hi + step * 1e-6 and guard < 200:
        ticks.append(round(v, 12))
        v += step
        guard += 1
    return ticks


def _fmt(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(f) >= 1000:
        return "{:,.0f}".format(f)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return ("%.3f" % f).rstrip("0").rstrip(".")


def _text(x, y, value, size=11, weight="normal", fill="#111827", anchor="middle", extra=""):
    return ('<text x="%s" y="%s" font-size="%s" font-weight="%s" fill="%s" text-anchor="%s"%s>%s</text>'
            % (num(x), num(y), num(size), weight, fill, anchor, (" " + extra) if extra else "", esc(value)))


def render_chart(spec):
    pal = load_palette()
    cv = spec["canvas"]
    W = float(cv["width"])
    H = float(cv["height"] or 700)
    meta = spec["meta"]
    theme = spec["theme"]
    cfg = spec.get("chart", {})
    data = [row for row in spec.get("data", []) if isinstance(row, dict)]
    kind = str(cfg.get("type", "bar")).lower()
    kind = {"grouped_bar": "bar", "bars": "bar", "column": "bar", "bar_chart": "bar",
            "line_chart": "line", "scatterplot": "scatter", "points": "scatter",
            "lollipop": "dot"}.get(kind, kind)
    if kind not in ("bar", "line", "scatter", "dot"):
        kind = "bar"

    xfield = cfg.get("x") or ("x" if data and "x" in data[0] else None)
    yfield = cfg.get("y") or ("y" if data and "y" in data[0] else None)
    gfield = cfg.get("group")
    efield = cfg.get("error")
    sfield = cfg.get("size")
    if not data or not yfield:
        return _empty_chart(spec, "No data rows or no numeric y field were supplied; chart not rendered.")

    def fnum(row):
        try:
            return float(row.get(yfield))
        except (TypeError, ValueError):
            return None

    rows = [r for r in data if fnum(r) is not None and math.isfinite(fnum(r))]
    if not rows:
        return _empty_chart(spec, "The y field contains no finite numeric values; chart not rendered.")

    # categories / x positions
    xvals = []
    numeric_x = False
    for r in rows:
        xv = r.get(xfield) if xfield else None
        if xv is None:
            xv = str(len(xvals) + 1)
        try:
            float(xv)
            numeric_x = True
        except (TypeError, ValueError):
            numeric_x = False
    if numeric_x and xfield:
        xvals = sorted({float(r.get(xfield)) for r in rows})
    else:
        for r in rows:
            xv = str(r.get(xfield)) if xfield else ""
            if xv not in xvals:
                xvals.append(xv)

    groups = []
    if gfield:
        for r in rows:
            gv = str(r.get(gfield))
            if gv not in groups:
                groups.append(gv)
    if not groups:
        groups = ["all"]

    # y range
    ys = [fnum(r) for r in rows]
    lows, highs = [], []
    for r, yv in zip(rows, ys):
        err = 0.0
        if efield:
            try:
                err = abs(float(r.get(efield)))
            except (TypeError, ValueError):
                err = 0.0
        lows.append(yv - err)
        highs.append(yv + err)
    lo, hi = min(lows), max(highs)
    if kind == "bar":
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if cfg.get("yscale") == "log":
        lo = max(lo, 1e-9)
    span = hi - lo or max(abs(hi), 1.0)
    pad = span * 0.10
    lo -= pad if kind != "bar" else 0
    hi += pad
    if lo == hi:
        lo, hi = lo - 1, hi + 1

    title = meta.get("title") or ""
    subtitle = meta.get("subtitle") or ""
    top = 30 + (34 if title else 0) + (18 if subtitle else 0)
    left, right = 96.0, 54.0
    bottom = 96.0 + (26 if any(len(str(v)) > 8 for v in xvals) else 0)
    plot = {"x": left, "y": top, "w": W - left - right, "h": H - top - bottom}
    plot["h"] = max(120.0, plot["h"])

    def ypx(value):
        if cfg.get("yscale") == "log":
            v = max(value, 1e-12)
            l0, l1 = math.log10(max(lo, 1e-9)), math.log10(max(hi, 1e-9))
            return plot["y"] + plot["h"] * (1 - (math.log10(v) - l0) / (l1 - l0))
        return plot["y"] + plot["h"] * (1 - (value - lo) / (hi - lo))

    def xpos(value, group_index=0, group_count=1, cat_index=0):
        if numeric_x and xfield:
            xv = float(value)
            x0, x1 = min(xvals), max(xvals)
            if x1 == x0:
                return plot["x"] + plot["w"] / 2
            return plot["x"] + plot["w"] * (xv - x0) / (x1 - x0) * 0.92 + plot["w"] * 0.04
        n = max(1, len(xvals))
        band = plot["w"] / n
        center = plot["x"] + band * (cat_index + 0.5)
        if group_count <= 1:
            return center
        inner = band * 0.78
        bw = inner / group_count
        return center - inner / 2 + bw * (group_index + 0.5)

    out = []
    out.append('<?xml version="1.0" encoding="UTF-8"?>')
    out.append('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" viewBox="0 0 %s %s" '
               'version="1.1" font-family="%s, %s">'
               % (num(W), num(H), num(W), num(H), esc(theme["font_family"]), esc(theme["font_fallback"])))
    out.append('<metadata id="biopath-metadata">%s</metadata>'
               % esc('{"generator":"biopath-fig/%s","kind":"chart","chart_type":"%s","rows":%d}'
                     % (VERSION, kind, len(rows))))
    out.append('<rect id="background" x="0" y="0" width="%s" height="%s" fill="%s"/>'
               % (num(W), num(H), cv.get("background", "#ffffff")))
    if title:
        out.append('<g id="layer:title">')
        out.append(_text(left, 34, title, size=theme["title_size"], weight="bold", anchor="start"))
        if subtitle:
            out.append(_text(left, 54, subtitle, size=11, anchor="start", fill=theme["muted_color"]))
        out.append('</g>')

    # plot frame + gridlines
    out.append('<g id="layer:axes">')
    out.append('<rect x="%s" y="%s" width="%s" height="%s" fill="#ffffff" stroke="#e2e8f0" stroke-width="1"/>'
               % (num(plot["x"]), num(plot["y"]), num(plot["w"]), num(plot["h"])))
    ticks = nice_ticks(lo, hi, 6)
    for tv in ticks:
        ty = ypx(tv)
        if ty < plot["y"] - 1 or ty > plot["y"] + plot["h"] + 1:
            continue
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#eef2f7" stroke-width="1"/>'
                   % (num(plot["x"]), num(ty), num(plot["x"] + plot["w"]), num(ty)))
        out.append(_text(plot["x"] - 9, ty + 3.5, _fmt(tv), size=10, anchor="end", fill="#475569"))
    if kind == "bar" and lo <= 0 <= hi:
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#94a3b8" stroke-width="1.2"/>'
                   % (num(plot["x"]), num(ypx(0)), num(plot["x"] + plot["w"]), num(ypx(0))))
    out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#94a3b8" stroke-width="1.1"/>'
               % (num(plot["x"]), num(plot["y"] + plot["h"]), num(plot["x"] + plot["w"]), num(plot["y"] + plot["h"])))
    ylabel = cfg.get("ylabel") or yfield
    out.append(_text(20, plot["y"] + plot["h"] / 2, ylabel, size=11, anchor="middle",
                     fill=theme["muted_color"], extra='transform="rotate(-90 20 %s)"'
                     % num(plot["y"] + plot["h"] / 2)))
    xlabel = cfg.get("xlabel") or xfield or ""
    if xlabel:
        out.append(_text(plot["x"] + plot["w"] / 2, plot["y"] + plot["h"] + 58, xlabel,
                         size=11, anchor="middle", fill=theme["muted_color"]))
    out.append('</g>')

    # x tick labels
    out.append('<g id="layer:x-labels">')
    rotate = any(len(str(v)) > 8 for v in xvals) and len(xvals) > 6
    for i, xv in enumerate(xvals):
        if numeric_x:
            cx = xpos(xv)
            label = _fmt(xv)
        else:
            cx = xpos(xv, 0, max(1, len(groups)), i)
            label = str(xv)
        ty = plot["y"] + plot["h"] + 16
        if rotate:
            out.append(_text(cx, ty, label, size=10, anchor="end", fill="#334155",
                             extra='transform="rotate(-32 %s %s)"' % (num(cx), num(ty))))
        else:
            out.append(_text(cx, ty, label, size=10, anchor="middle", fill="#334155"))
    out.append('</g>')

    # series colours
    colors = pal["group_palette"]
    enc = next((e for e in spec.get("encodings", [])
                if e.get("channel") in ("fill", "color", "colour")), None)
    if enc and isinstance(enc.get("palette"), list) and enc["palette"]:
        colors = enc["palette"]

    # marks
    out.append('<g id="layer:marks">')
    if kind == "bar":
        ncat = max(1, len(xvals))
        band = plot["w"] / ncat
        inner = band * (1 - float(cfg.get("bar_gap", 0.18)))
        bw = inner / max(1, len(groups))
        for ci, xv in enumerate(xvals):
            for gi, g in enumerate(groups):
                row = next((r for r in rows if str(r.get(xfield)) == str(xv)
                            and (not gfield or str(r.get(gfield)) == g)), None)
                if row is None:
                    continue
                yv = fnum(row)
                cx = plot["x"] + band * ci + (band - inner) / 2 + bw * gi
                y0, y1 = ypx(0), ypx(yv)
                top_y, h = min(y0, y1), max(2.0, abs(y1 - y0))
                color = colors[gi % len(colors)]
                out.append('<g id="bar:%s:%s" data-source="%s">'
                           % (slug(xv), slug(g), esc(str(row.get("source") or ""))))
                out.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s" stroke="#ffffff" stroke-width="0.8"/>'
                           % (num(cx + 1), num(top_y), num(max(2.0, bw - 2)), num(h), color))
                if efield:
                    try:
                        err = abs(float(row.get(efield)))
                    except (TypeError, ValueError):
                        err = 0.0
                    if err > 0:
                        ey1, ey2 = ypx(yv + err), ypx(yv - err)
                        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#1f2937" stroke-width="1"/>'
                                   % (num(cx + bw / 2), num(ey1), num(cx + bw / 2), num(ey2)))
                        for ey in (ey1, ey2):
                            out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#1f2937" stroke-width="1"/>'
                                       % (num(cx + bw / 2 - 4), num(ey), num(cx + bw / 2 + 4), num(ey)))
                if cfg.get("show_values"):
                    out.append(_text(cx + bw / 2, (top_y - 4) if yv >= 0 else (top_y + h + 11),
                                     _fmt(yv), size=8.5, anchor="middle", fill="#334155"))
                out.append('</g>')
    else:
        for gi, g in enumerate(groups):
            color = colors[gi % len(colors)]
            series = [r for r in rows if not gfield or str(r.get(gfield)) == g]
            pts = []
            for ci, row in enumerate(series):
                xv = row.get(xfield)
                if numeric_x and xfield:
                    cx = xpos(xv)
                else:
                    ci2 = xvals.index(str(xv)) if xv is not None else ci
                    cx = xpos(xv, 0, 1, ci2)
                pts.append((cx, ypx(fnum(row)), row))
            if kind == "line" and len(pts) > 1:
                d = " ".join(("M" if i == 0 else "L") + " %s,%s" % (num(p[0]), num(p[1]))
                             for i, p in enumerate(pts))
                out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round"/>'
                           % (d, color))
            for cx, cy, row in pts:
                if kind == "dot":
                    out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1.6"/>'
                               % (num(cx), num(plot["y"] + plot["h"]), num(cx), num(cy), color))
                size = 4.2
                if sfield:
                    try:
                        size = 3 + 4 * math.sqrt(max(0.0, float(row.get(sfield))))
                    except (TypeError, ValueError):
                        size = 4.2
                out.append('<circle cx="%s" cy="%s" r="%s" fill="%s" stroke="#ffffff" stroke-width="1.2"/>'
                           % (num(cx), num(cy), num(size), color))
                if efield:
                    try:
                        err = abs(float(row.get(efield)))
                    except (TypeError, ValueError):
                        err = 0.0
                    if err > 0:
                        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1"/>'
                                   % (num(cx), num(ypx(fnum(row) - err)), num(cx), num(ypx(fnum(row) + err)), color))
                if cfg.get("show_values"):
                    out.append(_text(cx, cy - 8, _fmt(fnum(row)), size=8.5, anchor="middle", fill="#334155"))
    out.append('</g>')

    # significance brackets
    sig = cfg.get("significance") or []
    if sig:
        out.append('<g id="layer:significance">')
        for i, item in enumerate(sig):
            if not isinstance(item, dict):
                continue
            try:
                x1v, x2v = item.get("x1"), item.get("x2")
                yv = float(item.get("y", hi - span * 0.1))
                yv = max(lo + (hi - lo) * 0.04, min(hi - (hi - lo) * 0.04, yv))
                i1 = xvals.index(x1v) if x1v in xvals else (xvals.index(str(x1v)) if str(x1v) in xvals else 0)
                i2 = xvals.index(x2v) if x2v in xvals else (xvals.index(str(x2v)) if str(x2v) in xvals else len(xvals) - 1)
                xa = xpos(xvals[i1], 0, max(1, len(groups)), i1) if not numeric_x else xpos(x1v)
                xb = xpos(xvals[i2], 0, max(1, len(groups)), i2) if not numeric_x else xpos(x2v)
                yy = ypx(yv)
                out.append('<path d="M %s,%s L %s,%s L %s,%s L %s,%s" fill="none" stroke="#334155" stroke-width="1.1"/>'
                           % (num(xa), num(yy + 7), num(xa), num(yy), num(xb), num(yy), num(xb), num(yy + 7)))
                out.append(_text((xa + xb) / 2, yy - 3, item.get("label", "*"), size=11, weight="bold", fill="#334155"))
            except Exception:
                continue
        out.append('</g>')

    # legend (series colours)
    if cfg.get("show_legend", True) and gfield and len(groups) > 1:
        out.append('<g id="layer:legend">')
        lx = plot["x"] + plot["w"] - 8
        ly = plot["y"] + 16
        legend_title = enc.get("legend_title") if enc else (gfield or "")
        if legend_title:
            out.append(_text(lx, ly - 4, legend_title, size=9, weight="bold", anchor="end", fill="#475569"))
        for gi, g in enumerate(groups):
            yy = ly + 12 + gi * 18
            out.append('<rect x="%s" y="%s" width="12" height="12" rx="2" fill="%s"/>'
                       % (num(lx - 12 - 6 - text_width(str(g), 9.5) - 8), num(yy - 9), colors[gi % len(colors)]))
            out.append(_text(lx, yy + 1.5, str(g), size=9.5, anchor="end", fill="#334155"))
        out.append('</g>')

    # annotations + source
    out.append('<g id="layer:notes">')
    annots = cfg.get("annotations") or []
    y_ann = plot["y"] + plot["h"] + 78
    for i, a in enumerate(annots):
        text = a if isinstance(a, str) else (a.get("text") or a.get("label") or "")
        if text:
            out.append(_text(plot["x"], y_ann + i * 14, text, size=9,
                             anchor="start", fill="#64748b"))
    source = cfg.get("source_note") or ""
    if not source:
        refs = meta.get("source_refs") or []
        source = ("Data source: " + ", ".join(str(r) for r in refs[:6])) if refs else \
            "Data source: see provenance.json"
    out.append(_text(plot["x"], H - 22, source, size=9, anchor="start", fill="#64748b"))
    out.append(_text(W - 30, H - 22, "biopath-fig %s · editable source: spec.json" % VERSION,
                     size=8.5, anchor="end", fill="#94a3b8"))
    out.append('</g>')
    out.append('</svg>')
    return "\n".join(out)


def _empty_chart(spec, message):
    cv = spec["canvas"]
    W = float(cv["width"])
    H = float(cv["height"] or 400)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" viewBox="0 0 %s %s">'
            '<rect width="100%%" height="100%%" fill="#ffffff"/>'
            '<text x="40" y="60" font-size="14" fill="#b3261e" font-family="DejaVu Sans, sans-serif">%s</text>'
            '</svg>' % (num(W), num(H), num(W), num(H), esc(message)))
