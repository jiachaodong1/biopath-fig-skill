#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bp_render -- layered SVG renderer for mechanism, pathway and flowchart specs.

Everything is plain SVG: named layers, semantic `id`s, `data-*` provenance
attributes, live <text> elements (no outlined glyphs), one marker definition per
relation class, and an auto-generated legend that is drawn from the same style
objects as the edges themselves.
"""
import json
import math
import re

from bp_core import (VERSION, esc, num, text_width, wrap_text, slug, rel_style,
                     certainty_dash, load_semantics, load_palette,
                     build_legend_items, estimate_legend_height,
                     resolve_fill_encoding, encoding_value_color)

VERB = {
    "activation": "activates", "inhibition": "inhibits", "binding": "binds",
    "phosphorylation": "phosphorylates", "ubiquitination": "ubiquitinates",
    "transport": "transports", "recruitment": "recruits",
    "transcription": "transcribes", "translation": "translates",
    "catalysis": "catalyzes", "unknown": "relation unclear",
}


def _anchor(rect, side, inset=0.0):
    x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
    if side == "top":
        return (x + w / 2, y + inset)
    if side == "bottom":
        return (x + w / 2, y + h - inset)
    if side == "left":
        return (x + inset, y + h / 2)
    return (x + w - inset, y + h / 2)


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _clear_point(points, rects, fractions):
    for frac in fractions:
        px, py = _point_along(points, frac)
        blocked = False
        for r in (rects or {}).values():
            if not r:
                continue
            if r["x"] - 4 <= px <= r["x"] + r["w"] + 4 and r["y"] - 4 <= py <= r["y"] + r["h"] + 4:
                blocked = True
                break
        if not blocked:
            return px, py
    return _point_along(points, fractions[0])


def _point_along(points, fraction):
    lengths = [_dist(points[i], points[i + 1]) for i in range(len(points) - 1)]
    total = sum(lengths) or 1.0
    target = total * fraction
    acc = 0.0
    for i, length in enumerate(lengths):
        if acc + length >= target or i == len(lengths) - 1:
            t = 0.0 if length == 0 else (target - acc) / length
            a, b = points[i], points[i + 1]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        acc += length
    return points[-1]


def _rounded_path(points, radius=9.0):
    pts = []
    for p in points:
        p = (float(p[0]), float(p[1]))
        if not pts or _dist(pts[-1], p) > 0.01:
            pts.append(p)
    if not pts:
        return ""
    if len(pts) == 1:
        return "M %s,%s" % (num(pts[0][0]), num(pts[0][1]))
    if len(pts) == 2:
        return "M %s,%s L %s,%s" % (num(pts[0][0]), num(pts[0][1]),
                                    num(pts[1][0]), num(pts[1][1]))
    d = ["M %s,%s" % (num(pts[0][0]), num(pts[0][1]))]
    for i in range(1, len(pts) - 1):
        prev, cur, nxt = pts[i - 1], pts[i], pts[i + 1]
        r = min(radius, _dist(prev, cur) / 2.0, _dist(cur, nxt) / 2.0)
        if r < 0.5:
            d.append("L %s,%s" % (num(cur[0]), num(cur[1])))
            continue
        v1 = ((cur[0] - prev[0]) / _dist(prev, cur), (cur[1] - prev[1]) / _dist(prev, cur))
        v2 = ((nxt[0] - cur[0]) / _dist(cur, nxt), (nxt[1] - cur[1]) / _dist(cur, nxt))
        p1 = (cur[0] - v1[0] * r, cur[1] - v1[1] * r)
        p2 = (cur[0] + v2[0] * r, cur[1] + v2[1] * r)
        d.append("L %s,%s Q %s,%s %s,%s" % (num(p1[0]), num(p1[1]),
                                            num(cur[0]), num(cur[1]),
                                            num(p2[0]), num(p2[1])))
    d.append("L %s,%s" % (num(pts[-1][0]), num(pts[-1][1])))
    return " ".join(d)


def _hits_h(x1, x2, y, rects, skip):
    left, right = min(x1, x2), max(x1, x2)
    count = 0
    for key, r in rects.items():
        if key in skip:
            continue
        if r["x"] <= right and r["x"] + r["w"] >= left and r["y"] - 5 <= y <= r["y"] + r["h"] + 5:
            count += 1
    return count


def _hits_v(y1, y2, x, rects, skip):
    top, bottom = min(y1, y2), max(y1, y2)
    count = 0
    for key, r in rects.items():
        if key in skip:
            continue
        if r["y"] <= bottom and r["y"] + r["h"] >= top and r["x"] - 5 <= x <= r["x"] + r["w"] + 5:
            count += 1
    return count


def _best_mid(lo, hi, ideal, candidates, scorer, min_gap=6.0):
    options = [ideal] + [c for c in candidates if lo + min_gap <= c <= hi - min_gap]
    if not options:
        return ideal
    scored = [(scorer(y), abs(y - ideal), y) for y in options]
    scored.sort()
    return scored[0][2]


def _edge_points(edge, srect, trect, width, margin, rects=None, comp_rect=None):
    scx, scy = srect["x"] + srect["w"] / 2, srect["y"] + srect["h"] / 2
    tcx, tcy = trect["x"] + trect["w"] / 2, trect["y"] + trect["h"] / 2
    if edge.get("points"):
        return [(float(p[0]), float(p[1])) for p in edge["points"]]

    if edge.get("feedback"):
        if comp_rect:
            below = max(srect["y"] + srect["h"], trect["y"] + trect["h"]) + 12
            above = min(srect["y"], trect["y"]) - 12
            corridor = None
            if below <= comp_rect["y"] + comp_rect["h"] - 6:
                corridor = below
            elif above >= comp_rect["y"] + 6:
                corridor = above
            if corridor is not None:
                offset = (sum(ord(ch) for ch in str(edge.get("id", ""))) % 3) * 9
                if corridor > scy:
                    corridor = min(corridor + offset, comp_rect["y"] + comp_rect["h"] - 4)
                else:
                    corridor = max(corridor - offset, comp_rect["y"] + 4)
                sy = srect["y"] + srect["h"] if corridor > scy else srect["y"]
                ty = trect["y"] + trect["h"] if corridor > tcy else trect["y"]
                return [(scx, sy), (scx, corridor), (tcx, corridor), (tcx, ty)]
        right = (scx + tcx) / 2 >= width / 2
        x_out = width - margin - 8 if right else margin + 8
        p0 = (srect["x"] + srect["w"] if right else srect["x"], scy)
        p3 = (trect["x"] + trect["w"] if right else trect["x"], tcy)
        return [p0, (x_out, scy), (x_out, tcy), p3]

    vertical = abs(tcx - scx) > 220 or abs(tcy - scy) >= abs(tcx - scx) * 0.75
    route = (edge.get("route") or "orthogonal").lower()
    if vertical:
        skip = {edge["source"], edge["target"]}
        ideal = (scy + tcy) / 2.0
        candidates = [ideal, srect["y"] - 10, srect["y"] + srect["h"] + 10,
                      trect["y"] - 10, trect["y"] + trect["h"] + 10]
        if rects:
            for r in rects.values():
                candidates.extend([r["y"] - 10, r["y"] + r["h"] + 10])
        best, best_score = None, None
        for cy in candidates:
            score = _hits_h(scx, tcx, cy, rects or {}, skip)
            score += _hits_v(scy, cy, scx, rects or {}, skip)
            score += _hits_v(cy, tcy, tcx, rects or {}, skip)
            for r in (srect, trect):
                if r["y"] - 2 <= cy <= r["y"] + r["h"] + 2:
                    score += 60
            score += abs(cy - ideal) / 400.0
            if best_score is None or score < best_score:
                best, best_score = cy, score
        cy = best if best is not None else ideal
        sy = srect["y"] + srect["h"] if cy >= scy else srect["y"]
        ty = trect["y"] + trect["h"] if cy >= tcy else trect["y"]
        if route == "straight":
            p0 = _anchor(srect, "bottom" if tcy >= scy else "top", 1.5)
            p3 = _anchor(trect, "top" if tcy >= scy else "bottom", 2.5)
            if abs(p0[0] - p3[0]) < 4:
                return [p0, p3]
        return [(scx, sy), (scx, cy), (tcx, cy), (tcx, ty)]
    else:
        if tcx >= scx:
            p0 = _anchor(srect, "right", 1.5)
            p3 = _anchor(trect, "left", 3.5)
        else:
            p0 = _anchor(srect, "left", 1.5)
            p3 = _anchor(trect, "right", 3.5)
        if route == "straight" or abs(p0[1] - p3[1]) < 4:
            return [p0, p3]
        lo, hi = min(p0[0], p3[0]), max(p0[0], p3[0])
        candidates = []
        if rects:
            for r in rects.values():
                candidates.extend([r["x"] - 9, r["x"] + r["w"] + 9])
        skip = {edge["source"], edge["target"]}
        midx = _best_mid(lo, hi, (p0[0] + p3[0]) / 2.0, candidates,
                         lambda x: _hits_v(p0[1], p3[1], x, rects or {}, skip))
        return [p0, (midx, p0[1]), (midx, p3[1]), p3]


def _marker(gid, style):
    color = style.get("color", "#475569")
    glyph = style.get("glyph", "arrow")
    if glyph == "tee":
        body = ('<path d="M10,1 L10,9" fill="none" stroke="%s" stroke-width="2.6"/>'
                '<path d="M2,5 L10,5" fill="none" stroke="%s" stroke-width="1.3"/>' % (color, color))
        return ('<marker id="%s" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" '
                'markerHeight="7" orient="auto" markerUnits="strokeWidth">%s</marker>' % (gid, body))
    if glyph == "circle":
        body = ('<circle cx="6" cy="5" r="4" fill="#ffffff" stroke="%s" stroke-width="1.7"/>' % color)
        return ('<marker id="%s" viewBox="0 0 12 10" refX="6" refY="5" markerWidth="10" '
                'markerHeight="8" orient="auto" markerUnits="strokeWidth">%s</marker>' % (gid, body))
    if glyph == "double_arrow":
        body = ('<path d="M1,1 L6,5 L1,9" fill="none" stroke="%s" stroke-width="1.7" '
                'stroke-linecap="round" stroke-linejoin="round"/>'
                '<path d="M5,1 L10,5 L5,9" fill="none" stroke="%s" stroke-width="1.7" '
                'stroke-linecap="round" stroke-linejoin="round"/>' % (color, color))
        return ('<marker id="%s" viewBox="0 0 11 10" refX="10" refY="5" markerWidth="8" '
                'markerHeight="7" orient="auto" markerUnits="strokeWidth">%s</marker>' % (gid, body))
    if glyph == "open_arrow":
        body = ('<path d="M1,1 L10,5 L1,9 Z" fill="#ffffff" stroke="%s" stroke-width="1.4" '
                'stroke-linejoin="round"/>' % color)
        return ('<marker id="%s" viewBox="0 0 11 10" refX="10" refY="5" markerWidth="9" '
                'markerHeight="8" orient="auto" markerUnits="strokeWidth">%s</marker>' % (gid, body))
    body = '<path d="M1,1 L10,5 L1,9 Z" fill="%s"/>' % color
    return ('<marker id="%s" viewBox="0 0 11 10" refX="10" refY="5" markerWidth="8" '
            'markerHeight="7" orient="auto" markerUnits="strokeWidth">%s</marker>' % (gid, body))


def _luminance(color):
    try:
        color = str(color).lstrip("#")
        if len(color) == 3:
            color = "".join(c * 2 for c in color)
        r, g, b = (int(color[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    except Exception:
        return 1.0


def _readable_on(fill):
    return "#ffffff" if _luminance(fill) < 0.46 else "#111827"


def _text(x, y, value, size=12, weight="normal", fill="#111827", anchor="middle",
          extra="", opacity=None):
    attrs = ['x="%s"' % num(x), 'y="%s"' % num(y), 'font-size="%s"' % num(size),
             'font-weight="%s"' % weight, 'fill="%s"' % fill,
             'text-anchor="%s"' % anchor]
    if opacity is not None:
        attrs.append('opacity="%s"' % num(opacity))
    if extra:
        attrs.append(extra)
    return '<text %s>%s</text>' % (" ".join(attrs), esc(value))


class Renderer:
    def __init__(self, spec):
        self.spec = spec
        self.sem = load_semantics(spec)
        self.pal = load_palette()
        self.cv = spec["canvas"]
        self.theme = spec["theme"]
        self.W = float(self.cv["width"])
        self.H = float(self.cv["height"])
        self.margin = float(self.cv["margin"])
        self.out = []
        self.fonts = "%s, %s" % (self.theme["font_family"], self.theme["font_fallback"])
        self.fill_enc, self.fill_values = resolve_fill_encoding(spec, self.pal)

    # ---------------------------------------------------------------- helpers
    def add(self, text):
        self.out.append(text)

    def _style_for(self, relation):
        return rel_style(relation, self.spec, self.sem)

    def _used_relations(self):
        seen = []
        for edge in self.spec.get("edges", []):
            if edge["relation"] not in seen:
                seen.append(edge["relation"])
        return seen

    # ------------------------------------------------------------------ parts
    def defs(self):
        self.add('<defs id="defs">')
        for rel in self._used_relations():
            self.add(_marker("mk-" + slug(rel), self._style_for(rel)))
        # subtle drop shadow for cards (optional, cheap)
        self.add('</defs>')

    def background(self):
        self.add('<rect id="background" x="0" y="0" width="%s" height="%s" fill="%s"/>'
                 % (num(self.W), num(self.H), self.cv.get("background", "#ffffff")))

    def title_block(self):
        meta = self.spec["meta"]
        if not meta.get("title") and not meta.get("subtitle"):
            return
        m = self.margin
        if meta.get("title"):
            self.add('<g id="layer:title">')
            self.add(_text(m, m + 20, meta["title"], size=self.theme["title_size"],
                           weight="bold", anchor="start", fill=self.theme["text_color"]))
            if meta.get("subtitle"):
                self.add(_text(m, m + 40, meta["subtitle"], size=11,
                               anchor="start", fill=self.theme["muted_color"]))
            fig_id = meta.get("figure_id") or ""
            if fig_id:
                self.add(_text(self.W - m, m + 20, fig_id, size=10.5, anchor="end",
                               fill=self.theme["muted_color"]))
            self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#e2e8f0" stroke-width="1"/>'
                     % (num(m), num(m + 50), num(self.W - m), num(m + 50)))
            self.add('</g>')

    def compartments(self):
        if self.spec["kind"] == "chart":
            return
        self.add('<g id="layer:compartments" inkscape:groupmode="layer" inkscape:label="Compartments">')
        for comp in self.spec["compartments"]:
            rect = comp.get("_rect")
            if not rect:
                continue
            ctype = comp.get("type", "cytoplasm")
            fill = comp.get("fill") or self.pal["compartment_fills"].get(ctype, "#f8fafc")
            stroke = comp.get("stroke") or "#cbd5e1"
            nested = bool(comp.get("parent"))
            rx = 10 if nested else 4
            dash = ' stroke-dasharray="5 4"' if nested or ctype == "membrane" else ""
            self.add('<g id="compartment:%s" data-type="%s" data-evidence="%s">'
                     % (slug(comp["id"]), esc(ctype), esc(comp.get("note") or "")))
            self.add('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" stroke="%s" stroke-width="1.1"%s/>'
                     % (num(rect["x"]), num(rect["y"]), num(rect["w"]), num(rect["h"]), num(rx),
                        fill, stroke, dash))
            label = comp.get("label", comp["id"])
            if nested:
                self.add(_text(rect["x"] + 10, rect["y"] + 16, label, size=10.5,
                               weight="bold", anchor="start", fill="#475569"))
            else:
                cx = rect["x"] - 9
                cy = rect["y"] + rect["h"] / 2
                self.add(_text(cx, cy, label, size=10, weight="bold", anchor="middle",
                               fill="#64748b", extra='transform="rotate(-90 %s %s)"'
                               % (num(cx), num(cy))))
            self.add('</g>')
        self.add('</g>')

    def entity(self, entity):
        rect = entity.get("_rect")
        if not rect:
            return
        x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
        typ = entity.get("type", "protein")
        colors = self.pal["type_colors"].get(typ, self.pal["type_colors"]["other"])
        fill = entity.get("fill") or colors["fill"]
        stroke = entity.get("stroke") or colors["stroke"]
        text_color = colors.get("text", "#111827")
        if self.fill_enc and entity["id"] in self.fill_values:
            fill = encoding_value_color(self.fill_enc, self.fill_values[entity["id"]],
                                        self.fill_values, self.pal)
            text_color = _readable_on(fill)
        shape = (entity.get("shape") or "").lower()
        if entity.get("transmembrane") and not shape:
            shape = "transmembrane"
        label = entity.get("label", entity["id"])
        size = float(self.theme["label_size"])
        attrs = ('id="entity:%s" data-type="%s" data-compartment="%s" data-evidence="%s" '
                 'data-confidence="%s" data-canonical-id="%s"'
                 % (slug(entity["id"]), esc(typ), esc(entity.get("compartment") or ""),
                    esc(";".join(entity.get("evidence", []))),
                    esc(entity.get("confidence") or ""),
                    esc(entity.get("canonical_id") or "")))
        self.add('<g %s>' % attrs)

        if shape in ("diamond", "decision"):
            pts = [(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)]
            self.add('<polygon points="%s" fill="%s" stroke="%s" stroke-width="1.4"/>'
                     % (" ".join("%s,%s" % (num(px), num(py)) for px, py in pts), fill, stroke))
        elif shape in ("oval", "ellipse", "start", "end"):
            self.add('<ellipse cx="%s" cy="%s" rx="%s" ry="%s" fill="%s" stroke="%s" stroke-width="1.4"/>'
                     % (num(x + w / 2), num(y + h / 2), num(w / 2), num(h / 2), fill, stroke))
        else:
            rx = 11 if h >= 40 else h / 2
            self.add('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" stroke="%s" stroke-width="1.4"/>'
                     % (num(x), num(y), num(w), num(h), num(rx), fill, stroke))
            if shape == "complex" or typ == "complex":
                self.add('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="none" '
                         'stroke="%s" stroke-width="1" stroke-dasharray="4 3" opacity="0.7"/>'
                         % (num(x + 3.5), num(y + 3.5), num(w - 7), num(h - 7), num(max(3, rx - 3)), stroke))
            if entity.get("gene") or typ == "gene" or (entity.get("label_style") or "").lower() == "italic":
                pass

        # transmembrane marker: a translucent bilayer strip across the card
        if entity.get("transmembrane") or shape == "transmembrane":
            mem_fill = self.pal["compartment_fills"].get("membrane", "#e9d8a6")
            self.add('<rect x="%s" y="%s" width="%s" height="12" fill="%s" opacity="0.75"/>'
                     % (num(x + 2), num(y + h / 2 - 6), num(w - 4), mem_fill))
            self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#a16207" stroke-width="0.8" stroke-dasharray="3 3"/>'
                     % (num(x + 2), num(y + h / 2), num(x + w - 2), num(y + h / 2)))
            self.add(_text(x + w - 6, y + 11, "TM", size=7.5, weight="bold", anchor="end",
                           fill="#92400e"))

        italic = typ == "gene" or (entity.get("label_style") or "").lower() == "italic"
        font_style = ' font-style="italic"' if italic else ""
        sub = entity.get("sublabel")
        lines = wrap_text(label, w - 16, size, max_lines=2 if not sub else 1)
        if sub:
            line_y = [y + h / 2 - 2]
            sub_y = y + h / 2 + 13
        elif len(lines) == 1:
            line_y = [y + h / 2 + size * 0.36]
            sub_y = None
        else:
            line_y = [y + h / 2 - 3, y + h / 2 + size - 1]
            sub_y = None
        # white halo for transmembrane cards so labels stay legible on the strip
        if entity.get("transmembrane"):
            tw = max(text_width(ln, size) for ln in lines)
            halo_top = line_y[0] - size + 1
            halo_h = line_y[-1] + 3 - halo_top
            self.add('<rect x="%s" y="%s" width="%s" height="%s" rx="3" fill="#ffffff" opacity="0.82"/>'
                     % (num(x + w / 2 - tw / 2 - 3), num(halo_top), num(tw + 6), num(halo_h)))
        for i, ln in enumerate(lines):
            self.add(_text(x + w / 2, line_y[i], ln, size=size, weight="600",
                           fill=text_color, extra='id="label:%s"%s' % (slug(entity["id"]), font_style)))
        if sub:
            self.add(_text(x + w / 2, sub_y, str(sub), size=9, weight="normal",
                           fill="#475569"))
        self.add('</g>')

    def entities(self):
        self.add('<g id="layer:entities" inkscape:groupmode="layer" inkscape:label="Entities">')
        for entity in self.spec["entities"]:
            self.entity(entity)
        self.add('</g>')

    def edges(self):
        self.add('<g id="layer:edges" inkscape:groupmode="layer" inkscape:label="Edges">')
        rects = {e["id"]: e.get("_rect") for e in self.spec["entities"]}
        ent_by_id = {e["id"]: e for e in self.spec["entities"]}
        comp_rects = {c["id"]: c.get("_rect") for c in self.spec.get("compartments", [])}
        groups = {}
        for edge in self.spec["edges"]:
            srect, trect = rects.get(edge["source"]), rects.get(edge["target"])
            if not srect or not trect:
                continue
            style = self._style_for(edge["relation"])
            color = edge.get("color") or style.get("color", "#475569")
            dash = certainty_dash(edge.get("certainty"), style, self.sem)
            width = float(edge.get("weight") or self.theme["edge_width"])
            src_ent = ent_by_id.get(edge["source"], {})
            comp_rect = comp_rects.get(src_ent.get("compartment"))
            points = _edge_points(edge, srect, trect, self.W, self.margin, rects, comp_rect)
            key = (edge["source"], edge["target"], tuple((round(p[0]), round(p[1])) for p in points))
            groups.setdefault(key, []).append(edge)
            idx = groups[key].index(edge)
            n = 0
            # count siblings for jitter
            n = sum(1 for e2 in self.spec["edges"]
                    if e2["source"] == edge["source"] and e2["target"] == edge["target"])
            if n > 1 and len(points) >= 4 and not edge.get("points"):
                jitter = (idx - (n - 1) / 2.0) * 11
                if abs(points[1][0] - points[2][0]) < 1:  # vertical route, shift mid y
                    mid = (points[1][1] + points[2][1]) / 2 + jitter
                    points = [points[0], (points[1][0], mid), (points[2][0], mid), points[3]]
                else:
                    mid = (points[1][0] + points[2][0]) / 2 + jitter
                    points = [points[0], (mid, points[1][1]), (mid, points[2][1]), points[3]]
            d = _rounded_path(points)
            marker = ' marker-end="url(#mk-%s)"' % slug(edge["relation"])
            dash_attr = ' stroke-dasharray="%s"' % dash if dash else ""
            attrs = ('id="edge:%s" data-relation="%s" data-relation-raw="%s" '
                     'data-certainty="%s" data-evidence="%s" data-confidence="%s" data-source="%s" data-target="%s"'
                     % (slug(edge["id"]), esc(edge["relation"]), esc(edge.get("relation_raw") or ""),
                        esc(edge.get("certainty") or ""), esc(";".join(edge.get("evidence", []))),
                        esc(edge.get("confidence") or ""), esc(edge["source"]), esc(edge["target"])))
            self.add('<g %s>' % attrs)
            self.add('<path d="%s" fill="none" stroke="%s" stroke-width="%s" stroke-linecap="round" '
                     'stroke-linejoin="round"%s%s/>'
                     % (d, color, num(width), dash_attr, marker))
            # badge (P, Ub, T, TL, ?)
            badge = style.get("badge")
            if badge:
                bx, by = _clear_point(points, rects, (0.55, 0.45, 0.35, 0.65))
                bw = max(14, text_width(badge, 8.5) + 7)
                self.add('<rect x="%s" y="%s" width="%s" height="12" rx="3" fill="#ffffff" stroke="%s" stroke-width="1"/>'
                         % (num(bx - bw / 2), num(by - 6), num(bw), color))
                self.add(_text(bx, by + 3.2, badge, size=8.5, weight="bold", fill=color))
            # explicit or automatic relation label
            label = edge.get("label")
            if not label and self.spec["meta"].get("edge_labels", True) and len(self.spec["edges"]) <= 20:
                label = VERB.get(edge["relation"])
            if label:
                if badge:
                    lx, ly = _point_along(points, 0.36)
                else:
                    lx, ly = _clear_point(points, rects, (0.5, 0.4, 0.6, 0.3, 0.7))
                tw = text_width(str(label), 9.5)
                self.add('<rect x="%s" y="%s" width="%s" height="13" rx="2.5" fill="#ffffff" opacity="0.93"/>'
                         % (num(lx - tw / 2 - 3), num(ly - 9), num(tw + 6)))
                self.add(_text(lx, ly + 1.5, label, size=9.5, weight="normal", fill=color))
            self.add('</g>')
        self.add('</g>')

    def annotations(self):
        items = [a for a in self.spec.get("annotations", []) if isinstance(a, dict)]
        if not items:
            return
        self.add('<g id="layer:annotations" inkscape:groupmode="layer" inkscape:label="Annotations">')
        for i, a in enumerate(items):
            kind = str(a.get("kind", "text")).lower()
            if kind == "bracket":
                x1, x2 = float(a.get("x1", 0)), float(a.get("x2", 0))
                y = float(a.get("y", 0))
                label = a.get("label", a.get("text", ""))
                self.add('<path d="M %s,%s L %s,%s L %s,%s L %s,%s" fill="none" stroke="#334155" stroke-width="1.1"/>'
                         % (num(x1), num(y + 8), num(x1), num(y), num(x2), num(y), num(x2), num(y + 8)))
                if label:
                    self.add(_text((x1 + x2) / 2, y - 4, label, size=10, weight="bold", fill="#334155"))
            else:
                x = float(a.get("x", self.margin))
                y = float(a.get("y", self.H - 80))
                text = a.get("text") or a.get("label") or ""
                size = float(a.get("size", 10))
                width = float(a.get("w") or (text_width(text, size) + 16))
                lines = wrap_text(text, width - 12, size, max_lines=int(a.get("max_lines", 3)))
                height = 10 + len(lines) * (size + 3)
                fill = a.get("fill", "#fffbeb")
                stroke = a.get("stroke", "#d97706")
                self.add('<g id="annotation:%s" data-evidence="%s">' % (slug(a.get("id", "a%d" % i)),
                                                                        esc(";".join(a.get("evidence", [])))))
                self.add('<rect x="%s" y="%s" width="%s" height="%s" rx="5" fill="%s" stroke="%s" stroke-width="1"/>'
                         % (num(x), num(y), num(width), num(height), fill, stroke))
                for j, ln in enumerate(lines):
                    self.add(_text(x + 8, y + 16 + j * (size + 3), ln, size=size,
                                   weight="normal", anchor="start", fill="#78350f"))
                self.add('</g>')
        self.add('</g>')

    def legend(self, y0):
        meta = self.spec["meta"]
        if not meta.get("show_legend", True):
            return
        items = build_legend_items(self.spec, self.sem)
        if not items:
            return
        m = self.margin
        width = self.W - 2 * m
        per_row = max(1, int((width - 24) // 196))
        col_w = (width - 24) / per_row
        x0 = m + 12
        self.add('<g id="layer:legend" inkscape:groupmode="layer" inkscape:label="Legend">')
        self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#cbd5e1" stroke-width="1"/>'
                 % (num(m), num(y0), num(self.W - m), num(y0)))
        self.add(_text(x0, y0 + 16, self.spec["legend"].get("title") or "Legend",
                       size=11.5, weight="bold", anchor="start", fill="#334155"))
        start_y = y0 + 38
        for idx, item in enumerate(items):
            row, col = divmod(idx, per_row)
            x = x0 + col * col_w
            y = start_y + row * 24
            self._legend_item(item, x, y, col_w)
        note = self.spec["legend"].get("note") or ""
        rows = math.ceil(len(items) / per_row)
        note_y = start_y + rows * 24 + 2
        if not note:
            note = ("Solid = established; dashed = proposed; dotted = uncertain. "
                    "Edge colour and end-glyph both encode relation class.")
            if self.fill_enc:
                note += " Entity fill = %s; stroke colour = entity class." % (
                    self.fill_enc.get("legend_title") or self.fill_enc.get("maps_to") or "data scale")
        self.add(_text(x0, note_y, note, size=9, weight="normal", anchor="start", fill="#64748b"))
        self.add('</g>')

    def _legend_item(self, item, x, y, col_w):
        kind = item.get("kind")
        if kind == "relation":
            style = {"color": item.get("color"), "glyph": item.get("glyph")}
            dash = ' stroke-dasharray="%s"' % item["dash"] if item.get("dash") else ""
            self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1.8"%s '
                     'marker-end="url(#mk-%s)"/>'
                     % (num(x), num(y), num(x + 34), num(y), item.get("color", "#475569"),
                        dash, slug(item.get("key", "unknown"))))
            self.add(_text(x + 42, y + 3.5, item.get("label", ""), size=9.5, anchor="start",
                           fill="#334155"))
        elif kind == "compartment":
            fill = self.pal["compartment_fills"].get(item.get("type"), "#f8fafc")
            self.add('<rect x="%s" y="%s" width="16" height="11" rx="2" fill="%s" stroke="#94a3b8" stroke-width="0.9"/>'
                     % (num(x), num(y - 6), fill))
            self.add(_text(x + 23, y + 3.5, item.get("label", ""), size=9.5, anchor="start", fill="#334155"))
        elif kind == "type":
            colors = self.pal["type_colors"].get(item.get("key"), self.pal["type_colors"]["other"])
            self.add('<rect x="%s" y="%s" width="16" height="11" rx="3" fill="%s" stroke="%s" stroke-width="1"/>'
                     % (num(x), num(y - 6), colors["fill"], colors["stroke"]))
            self.add(_text(x + 23, y + 3.5, item.get("label", ""), size=9.5, anchor="start", fill="#334155"))
        elif kind == "encoding":
            self._legend_encoding(item.get("enc", {}), x, y, col_w)
        else:
            self.add('<circle cx="%s" cy="%s" r="4" fill="#94a3b8"/>' % (num(x + 6), num(y)))
            self.add(_text(x + 16, y + 3.5, item.get("label", ""), size=9.5, anchor="start", fill="#334155"))

    def _legend_encoding(self, enc, x, y, col_w):
        channel = enc.get("channel", "fill")
        title = enc.get("legend_title") or enc.get("maps_to") or channel
        title += (" (%s)" % enc["unit"]) if enc.get("unit") else ""
        self.add(_text(x, y - 9, title, size=8.5, weight="bold", anchor="start", fill="#475569"))
        levels = enc.get("levels")
        palette = enc.get("palette") or self.pal["group_palette"]
        domain = enc.get("domain") or []
        if channel in ("fill", "color", "colour"):
            if isinstance(levels, dict) and levels:
                keys = list(levels.keys())[:5]
                for i, key in enumerate(keys):
                    color = palette[i] if isinstance(palette, list) and i < len(palette) else "#94a3b8"
                    self.add('<rect x="%s" y="%s" width="18" height="10" fill="%s" stroke="#ffffff" stroke-width="0.8"/>'
                             % (num(x + i * 20), num(y - 6), color))
                self.add(_text(x, y + 12, " / ".join(str(k) for k in keys), size=8, anchor="start", fill="#475569"))
            else:
                colors = palette if isinstance(palette, list) and palette else self.pal["diverging"]
                colors = colors[:5]
                for i, color in enumerate(colors):
                    self.add('<rect x="%s" y="%s" width="18" height="10" fill="%s"/>'
                             % (num(x + i * 20), num(y - 6), color))
                lo = domain[0] if len(domain) >= 2 else "low"
                hi = domain[-1] if len(domain) >= 2 else "high"
                self.add(_text(x, y + 12, str(lo), size=8, anchor="start", fill="#475569"))
                self.add(_text(x + 90, y + 12, str(hi), size=8, anchor="end", fill="#475569"))
        elif channel in ("stroke_width", "width", "line_width"):
            for i, w in enumerate((1.0, 2.2, 3.4)):
                self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#334155" stroke-width="%s"/>'
                         % (num(x + i * 20), num(y), num(x + i * 20 + 16), num(y), num(w)))
            if isinstance(levels, dict) and levels:
                self.add(_text(x, y + 12, " / ".join(list(levels.keys())[:3]), size=8, anchor="start", fill="#475569"))
        elif channel in ("size", "node_size", "area"):
            for i, r in enumerate((3, 5, 7)):
                self.add('<circle cx="%s" cy="%s" r="%s" fill="#94a3b8"/>' % (num(x + i * 20 + 6), num(y - 2), num(r)))
            if isinstance(levels, dict) and levels:
                self.add(_text(x, y + 12, " / ".join(list(levels.keys())[:3]), size=8, anchor="start", fill="#475569"))

    def footer(self):
        m = self.margin
        y = self.H - 14
        meta = self.spec["meta"]
        sources = meta.get("source_refs") or []
        if not sources and isinstance(meta.get("sources"), list):
            for s in meta["sources"]:
                if isinstance(s, dict):
                    sources.append(str(s.get("ref") or s.get("citation") or ""))
                else:
                    sources.append(str(s))
        sources = [s for s in sources if s]
        left = ("Sources: " + ", ".join(sources[:6])) if sources else "Sources: see provenance.json"
        if len(left) > 110:
            left = left[:107] + "…"
        self.add('<g id="layer:footer">')
        self.add('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#e2e8f0" stroke-width="1"/>'
                 % (num(m), num(y - 14), num(self.W - m), num(y - 14)))
        self.add(_text(m, y, left, size=8.5, anchor="start", fill="#64748b"))
        right = "biopath-fig %s · editable source: spec.json · layers: compartments/entities/edges/legend" % VERSION
        self.add(_text(self.W - m, y, right, size=8.5, anchor="end", fill="#94a3b8"))
        self.add('</g>')

    # ------------------------------------------------------------------- main
    def render(self):
        self.add('<?xml version="1.0" encoding="UTF-8"?>')
        self.add('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
                 'width="%s" height="%s" viewBox="0 0 %s %s" version="1.1" '
                 'font-family="%s">'
                 % (num(self.W), num(self.H), num(self.W), num(self.H), esc(self.fonts)))
        self.defs()
        self.add('<metadata id="biopath-metadata">%s</metadata>'
                 % esc(json.dumps({"generator": "biopath-fig/%s" % VERSION,
                                   "schema_version": self.spec.get("schema_version", "1.0"),
                                   "case_id": self.spec["meta"].get("case_id", ""),
                                   "figure_id": self.spec["meta"].get("figure_id", ""),
                                   "kind": self.spec["kind"],
                                   "entities": len(self.spec["entities"]),
                                   "edges": len(self.spec["edges"]),
                                   "source_refs": self.spec["meta"].get("source_refs", [])},
                                  ensure_ascii=False)))
        self.background()
        self.title_block()
        self.compartments()
        self.edges()
        self.entities()
        self.annotations()
        legend_y = None
        items = build_legend_items(self.spec, self.sem)
        if self.spec["meta"].get("show_legend", True) and items:
            legend_y = self._content_bottom() + 18
            self.legend(legend_y)
        self.footer()
        self.add('</svg>')
        return "\n".join(self.out)

    def _content_bottom(self):
        bottoms = [r["y"] + r["h"] for r in
                   (c.get("_rect") for c in self.spec["compartments"]) if r]
        bottoms += [e["_rect"]["y"] + e["_rect"]["h"] for e in self.spec["entities"] if e.get("_rect")]
        return max(bottoms or [self.margin])


def render_svg(spec):
    """Render a spec that has already been laid out."""
    return Renderer(spec).render()
