#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Direction and evidence audit for biological mechanism relations.

Every arrow in the figure is a claim: ``from`` regulates/moves/modifies ``to``.
This module re-reads the *exact source sentence* and decides whether that claim
is supported, reversed, or simply not stated.

Status vocabulary (also written to figure_spec / result.json):

  verified      direction and relation kind agree with an active or passive
                construction ("A activates B", "B is activated by A")
  corrected     the plan had the two endpoints swapped; the audit proposes the
                swap that the sentence supports (``suggested_from/to``)
  unverified    both endpoints occur in the quote but no directional
                construction connects them; draw as unknown, never as fact
  not_in_quote  an endpoint (or one of its aliases) does not occur in the quote
  no_quote      no source quote was supplied

The audit is deliberately conservative.  False "verified" is worse than an
honest "unverified": a missing arrow is a gap, a wrong arrow is a wrong claim.
"""
from __future__ import annotations

import re
import unicodedata

# ---------------------------------------------------------------------------
# text normalisation and label matching
# ---------------------------------------------------------------------------
GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
         "κ": "kappa", "λ": "lambda", "μ": "mu", "σ": "sigma", "τ": "tau"}


GLUED_WORDS = ("transcription", "expression", "deposition", "activation",
               "phosphorylated", "phosphorylation", "ubiquitination",
               "signalling", "signaling", "secretion", "degradation",
               "translocation", "translation", "activity")


def _fold(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    for k, v in GREEK.items():
        s = s.replace(k, v)
    s = s.replace("‑", "-").replace("‐", "-").replace("–", "-")
    s = s.replace("—", "-").replace("−", "-")
    s = s.replace("­", "")
    # PDF extraction can glue words; split them for matching only (the
    # stored quote stays verbatim).
    for w in GLUED_WORDS:
        s = re.sub(r"(?<=[A-Za-z0-9])(" + w + r")\b", r" \1", s, flags=re.I)
    s = re.sub(r"\b(the)(cytoplasm|nucleus|membrane|extracellular|cell|complex)\b",
               r"\1 \2", s, flags=re.I)
    s = re.sub(r"\b(is|are|was|were|be|been|has|have|had)"
               r"(activated|phosphorylated|ubiquitinated|expressed|secreted|"
               r"transported|inhibited|repressed|induced|promoted)\b",
               r"\1 \2", s, flags=re.I)
    s = re.sub(r"(?<=[A-Za-z0-9])(activates?|activated|promotes?|promoted|"
               r"induces?|induced|increases?|increased|enhances?|stimulates?|"
               r"inhibits?|inhibited|represses?|suppresses?|reduces?|reduced|"
               r"decreases?|decreased|phosphorylates?|phosphorylated|"
               r"ubiquitinates?|ubiquitinated|binds?|bound|forms?|formed|"
               r"translocates?|translocated|secretes?|secreted|transcribes?|"
               r"transcribed|drives?|drove|triggers?|triggered)\b",
               r" \1", s, flags=re.I)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def norm_label(s):
    s = _fold(s).lower()
    s = re.sub(r"['’]s\b", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .,;:()[]")


def label_variants(label, aliases=None):
    """All surface forms that can stand for an entity in a sentence."""
    out = set()
    base = _fold(label).strip()
    if not base:
        return []
    out.add(base)
    out.add(base.replace("-", " "))
    out.add(base.replace(" ", "-"))
    out.add(base.replace(" ", ""))
    m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", base)
    if m:
        out.add(m.group(1).strip())
        out.add(m.group(2).strip())
    m2 = re.match(r"^(.+?)\s*[-/]\s*(.+)$", base)
    if m2:
        out.add(m2.group(1).strip())
        out.add(m2.group(2).strip())
    out.add(re.sub(r"\b(protein|gene|mrna|receptor|complex)\b", "", base, flags=re.I).strip())
    if re.search(r"\bcomplex\b", base, re.I):
        core = re.sub(r"\s*\bcomplex\b\s*$", "", base, flags=re.I).strip()
        out.add(core)
        for stop in ("complex", "the complex", "this complex", "that complex",
                     "its complex", "the protein complex"):
            out.add(stop)
    for a in aliases or []:
        a = _fold(a).strip()
        if a:
            out.add(a)
            m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", a)
            if m:
                out.add(m.group(1).strip())
                out.add(m.group(2).strip())
    out |= {_fold(v) for v in list(out) if re.search(r"[α-ωΑ-Ω]", v)}
    clean = []
    for v in sorted(out, key=len, reverse=True):
        v = v.strip(" .,;:()[]")
        if len(v) >= 2 and v.lower() not in {"the", "and", "with", "from",
                                             "protein", "gene", "receptor", "mrna"}:
            if v not in clean:
                clean.append(v)
    return clean


def _variant_regex(v):
    parts = [re.escape(x) for x in re.split(r"[\s\-]+", v) if x]
    body = r"[\s\-]*".join(parts)
    # letter/digit lookarounds keep EGFR from matching inside EGFR2
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.I)


def find_mentions(text, variants):
    text = _fold(text)
    hits = []
    for v in variants:
        for m in _variant_regex(v).finditer(text):
            hits.append((m.start(), m.end(), v))
    hits.sort()
    # drop hits fully contained in a longer hit
    out = []
    for h in hits:
        if any(o is not h and o[0] <= h[0] and h[1] <= o[1] and
               (o[1] - o[0]) > (h[1] - h[0]) for o in hits):
            continue
        out.append(h)
    return out


def split_sentences(text):
    text = _fold(text)
    parts = re.split(r"(?<=[.!?;。！？；])\s+|[\n\r]+", text)
    return [p.strip() for p in parts if p.strip()]


# ---------------------------------------------------------------------------
# relation vocabulary
# ---------------------------------------------------------------------------
FAMILY_RX = {
    "positive": re.compile(
        r"\b(?:activat\w*|promot\w*|induc\w*|increas\w*|enhanc\w*|stimulat\w*|"
        r"driv\w*|drove|trigger\w*|initiat\w*|upregulat\w*|up-regulat\w*|"
        r"facilitat\w*|stabiliz\w*|sustain\w*|maintain\w*|support\w*|"
        r"induce[sd]?|caus\w*|lead\w*\s+to|result\w*\s+in|allow\w*|"
        r"permit\w*|required?\s+for|necess\w*)\b", re.I),
    "negative": re.compile(
        r"\b(?:inhibit\w*|repress\w*|suppress\w*|block\w*|reduc\w*|decreas\w*|"
        r"attenuat\w*|prevent\w*|impair\w*|antagoniz\w*|downregulat\w*|"
        r"down-regulat\w*|destabiliz\w*|limit\w*|restrain\w*|abolish\w*|"
        r"diminish\w*|lower\w*|loss\s+of|absence\s+of|lack\s+of)\b", re.I),
    "phospho": re.compile(r"\bphosphorylat\w*|\bphospho-?\w+", re.I),
    "ubiquit": re.compile(r"\bubiquitinat\w*|\bubiquitin\w*|\bubiquitylat\w*", re.I),
    "acetyl": re.compile(r"\bacetyl\w*", re.I),
    "methyl": re.compile(r"\bmethyl\w*", re.I),
    "cleav": re.compile(r"\bcleav\w*", re.I),
    "transport": re.compile(r"\btranslocat\w*|\btransport\w*|\bshuttl\w*|"
                            r"\bmigrat\w*|\benter\w*|\bexit\w*|\brelocat\w*|"
                            r"\bimport\w*|\bexport\w*", re.I),
    "secretion": re.compile(r"\bsecret\w*|\breleas\w*|\bshed\w*", re.I),
    "transcription": re.compile(r"\btranscri\w*|\bexpression\b|\bexpress\w*|"
                                r"\bpromoter\b|\bmrna\b", re.I),
    "translation": re.compile(r"\btranslat\w*", re.I),
    "binding": re.compile(r"\bbind\w*|\bbound\b|\binteract\w*|\bassociat\w*|"
                          r"\bcomplex\w*|\bdimer\w*|\bcoupl\w*", re.I),
    "conversion": re.compile(r"\bconvert\w*|\bmetaboliz\w*|\bcatalyz\w*|"
                             r"\bproduc\w*|\bsynthes\w*", re.I),
}

KIND_FAMILY = {
    "activation": "positive", "regulation": "positive",
    "inhibition": "negative", "repression": "negative",
    "phosphorylation": "phospho", "ubiquitination": "ubiquit",
    "acetylation": "acetyl", "methylation": "methyl", "cleavage": "cleav",
    "transport": "transport", "translocation": "transport",
    "secretion": "secretion", "transcription": "transcription",
    "translation": "translation", "binding": "binding", "association": "binding",
    "conversion": "conversion", "catalysis": "conversion",
}

PASSIVE_AUX = re.compile(r"\b(?:is|are|was|were|be|been|gets?|got|has\s+been|"
                         r"have\s+been|had\s+been)\s+(?:\w+\s+){0,3}$", re.I)
BY_AGENT = re.compile(r"\s+(?:by|through|via|mediated\s+by)\s+", re.I)

LOSS_PREFIX = re.compile(
    r"\b(?:loss|knockdown|knock-out|knockout|deletion|depletion|silencing|"
    r"inhibition|absence|reduction|downregulation|down-regulation)\s+of\s+$", re.I)


def families_in(text):
    return {fam for fam, rx in FAMILY_RX.items() if rx.search(text)}


def compatible(kind, text):
    kind = str(kind or "regulation").lower()
    fam = KIND_FAMILY.get(kind)
    if fam is None:
        return True
    found = families_in(text)
    if not found:
        return False
    if fam in found:
        return True
    # mechanistic kinds imply a sign; accept a positive/negative verb for them
    if fam in ("phospho", "ubiquit", "acetyl", "methyl", "cleav"):
        return bool(found & {"positive", "negative"})
    if fam == "positive":
        return bool(found & {"phospho", "ubiquit", "acetyl", "methyl", "cleav",
                             "transcription", "translation", "secretion"})
    if fam == "negative":
        return "negative" in found
    if fam == "binding":
        return "binding" in found
    if fam == "transcription":
        return bool(found & {"transcription", "positive", "negative"})
    if fam == "secretion":
        return bool(found & {"secretion", "positive", "negative"})
    if fam == "transport":
        return "transport" in found
    return bool(found)


VERB_ANY = re.compile(
    r"\b(?:activat\w*|promot\w*|induc\w*|increas\w*|enhanc\w*|stimulat\w*|"
    r"driv\w*|drove|trigger\w*|initiat\w*|upregulat\w*|up-regulat\w*|"
    r"facilitat\w*|stabiliz\w*|sustain\w*|maintain\w*|support\w*|caus\w*|"
    r"inhibit\w*|repress\w*|suppress\w*|block\w*|reduc\w*|decreas\w*|"
    r"attenuat\w*|prevent\w*|impair\w*|antagoniz\w*|downregulat\w*|"
    r"down-regulat\w*|destabiliz\w*|limit\w*|phosphorylat\w*|ubiquitinat\w*|"
    r"acetyl\w*|methyl\w*|cleav\w*|translocat\w*|transport\w*|shuttl\w*|"
    r"secret\w*|releas\w*|transcri\w*|express\w*|translat\w*|bind\w*|bound|"
    r"interact\w*|associat\w*|complex\w*|convert\w*|catalyz\w*|produc\w*|"
    r"synthes\w*|regulat\w*|modulat\w*|control\w*|mediat\w*)\b", re.I)

DOWNSTREAM = re.compile(r"\bdownstream\s+of\b", re.I)
UPSTREAM = re.compile(r"\bupstream\s+of\b", re.I)
REQUIRED_FOR = re.compile(r"\b(?:required|necessary|essential)\s+(?:for|to)\b", re.I)


def _best_window(sent, ma, mb):
    """Return (a, b, between_text, a_first) for the closest mention pair."""
    best = None
    for a in ma:
        for b in mb:
            if a[:2] == b[:2]:
                continue
            a_first = a[0] <= b[0]
            if a_first:
                between = sent[a[1]:b[0]]
                dist = b[0] - a[1]
            else:
                between = sent[b[1]:a[0]]
                dist = a[0] - b[1]
            if best is None or dist < best[3]:
                best = (a, b, between, dist, a_first)
    return best


def audit_relation(quote, from_label, to_label, kind, aliases=None,
                   from_aliases=None, to_aliases=None):
    """Audit one relation against its source quote.

    Returns a dict with status, evidence, suggested endpoints and notes.
    """
    kind = str(kind or "regulation").lower()
    res = {"status": "no_quote", "kind": kind, "quote": quote or "",
           "from_label": from_label, "to_label": to_label,
           "suggested_from": None, "suggested_to": None,
           "effective_kind": kind, "notes": []}
    if not (quote or "").strip():
        return res
    fv = label_variants(from_label, from_aliases or aliases)
    tv = label_variants(to_label, to_aliases or aliases)
    if not fv or not tv:
        res["status"] = "not_in_quote"
        res["notes"].append("empty label")
        return res
    sentences = split_sentences(quote) or [_fold(quote)]
    best = None
    for sent in sentences:
        ma = find_mentions(sent, fv)
        mb = find_mentions(sent, tv)
        has_a, has_b = bool(ma), bool(mb)
        if has_a and has_b:
            cand = (_best_window(sent, ma, mb), sent, 2)
        elif has_a or has_b:
            cand = (_best_window(sent, ma, mb), sent, 1)
        else:
            continue
        if best is None or cand[2] > best[2]:
            best = cand
    if best is None:
        res["status"] = "not_in_quote"
        res["notes"].append("neither endpoint occurs in the quote")
        return res
    window, sent, level = best
    res["sentence"] = sent
    if level < 2 or window is None:
        res["status"] = "not_in_quote"
        found = "from" if find_mentions(sent, fv) else "to"
        res["notes"].append(f"only the {found} endpoint occurs in the quote")
        return res
    a, b, between, dist, a_first = window
    res["char_span"] = [min(a[0], b[0]), max(a[1], b[1])]
    res["direction_in_sentence"] = "from_before_to" if a_first else "to_before_from"

    # binding/complex formation is symmetric: order does not define an arrow
    if kind in ("binding", "association") and families_in(sent) & {"binding"}:
        res["status"] = "verified"
        res["notes"].append("binding/complex relation is symmetric")
        return res

    # directional constructs that do not depend on word order
    if DOWNSTREAM.search(sent):
        # "<to> downstream of <from>"  -> from -> to
        res["status"] = "verified"
        res["notes"].append("downstream-of construction")
        return res
    if UPSTREAM.search(sent):
        # "<from> upstream of <to>" -> from -> to; if reversed, correct it
        if a_first:
            res["status"] = "verified"
        else:
            res["status"] = "corrected"
            res["suggested_from"] = to_label
            res["suggested_to"] = from_label
        res["notes"].append("upstream-of construction")
        return res

    # active voice: from ... verb ... to  (from before to)
    if a_first:
        # "A is activated by B": A occurs first but is the patient; the agent
        # is B, so the arrow is B -> A (corrected for the requested from->to).
        passive_mid = re.search(
            r"\b(?:is|are|was|were|be|been|has\s+been|have\s+been|gets?|got)\s+"
            r"(?:\w+\s+){0,2}\w+(?:ed|en)\b", between, re.I)
        by_mid = BY_AGENT.search(between)
        if passive_mid and by_mid and passive_mid.start() < by_mid.start():
            after_by = between[by_mid.start():]
            if not VERB_ANY.search(after_by):
                res["status"] = "corrected"
                res["suggested_from"] = to_label
                res["suggested_to"] = from_label
                res["voice"] = "passive"
                res["verb_region"] = between.strip()[:120]
                res["notes"].append(
                    "passive construction: the first-mentioned entity is the "
                    "patient and the second is the agent")
                return res
        if VERB_ANY.search(between) and len(between) <= 90:
            ok = compatible(kind, between)
            res["status"] = "verified" if ok else "unverified"
            res["verb_region"] = between.strip()[:120]
            if not ok:
                res["notes"].append("verb does not match the declared relation kind")
            return _apply_loss_of_function(res, sent, a, b, kind)
        # "from regulates ... to" may still be an active construction with a
        # longer adverbial phrase; accept a verb anywhere between the mentions.
        seg = sent[a[1]:b[0]]
        if VERB_ANY.search(seg) and compatible(kind, seg):
            res["status"] = "verified"
            res["verb_region"] = seg.strip()[:120]
            return _apply_loss_of_function(res, sent, a, b, kind)

    # passive voice: to ... is <verb> ... by from  (to before from)
    if not a_first:
        between_ba = sent[b[1]:a[0]]
        if BY_AGENT.search(between_ba) and VERB_ANY.search(between_ba):
            ok = compatible(kind, between_ba)
            res["status"] = "verified" if ok else "unverified"
            res["voice"] = "passive"
            res["verb_region"] = between_ba.strip()[:120]
            return res

    # plain <from> ... verb ... <to> when to is first can still be active if
    # the verb sits before both (rare); otherwise it is a reversal.
    other = sent[:min(a[0], b[0])]
    if VERB_ANY.search(other) and compatible(kind, other):
        res["status"] = "verified"
        res["notes"].append("verb precedes both endpoints")
        return res

    # reported/conditional statements: "X was associated with Y" etc.
    if VERB_ANY.search(sent) and compatible(kind, sent):
        if a_first and kind in ("positive", "regulation", "activation",
                                "transcription", "secretion", "transport"):
            res["status"] = "verified"
            res["notes"].append("verb found in sentence but not between endpoints")
            return res

    res["status"] = "unverified"
    res["notes"].append("no directional construction connects the endpoints")
    return _apply_loss_of_function(res, sent, a, b, kind)


def _apply_loss_of_function(res, sent, a, b, kind):
    """Handle 'Loss of A reduces B': A positively regulates B."""
    before_a = sent[max(0, a[0] - 24):a[0]]
    before_b = sent[max(0, b[0] - 24):b[0]]
    flipped = None
    if LOSS_PREFIX.search(before_a) or (found_loss := re.search(
            r"\b(?:loss|knockdown|deletion|depletion|silencing|absence)\s+of\s*$",
            before_a, re.I)):
        flipped = "loss_of_from"
    elif LOSS_PREFIX.search(before_b):
        flipped = "loss_of_to"
    if not flipped:
        return res
    region = sent[min(a[0], b[0]):max(a[1], b[1])]
    if not FAMILY_RX["negative"].search(region):
        return res
    # 'loss of A reduces B' means A promotes B
    if flipped == "loss_of_from":
        res["effective_kind"] = "activation"
        res["polarity_flip"] = True
        res["notes"].append(
            "loss-of-function of the source with a negative verb implies the "
            "source positively regulates the target")
    return res


def audit_edges(spec_nodes, edges, log=None):
    """Audit a spec's edges. Returns a list of audit records (one per edge)."""
    by_id = {n.get("id"): n for n in spec_nodes or []}
    out = []
    for e in edges or []:
        a = by_id.get(e.get("from"), {})
        b = by_id.get(e.get("to"), {})
        rec = audit_relation(
            (e.get("source") or {}).get("quote", ""),
            a.get("label", ""), b.get("label", ""), e.get("kind"),
            aliases=(a.get("aliases") or []) + (b.get("aliases") or []),
            from_aliases=a.get("aliases") or [],
            to_aliases=b.get("aliases") or [],
        )
        rec["edge_id"] = e.get("id")
        rec["from"] = e.get("from")
        rec["to"] = e.get("to")
        out.append(rec)
        if log and rec["status"] in ("corrected", "unverified", "not_in_quote",
                                     "no_quote"):
            log.append(rec)
    return out


def summarize(records):
    counts = {}
    for r in records:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return counts


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) > 1:
        data = json.load(open(sys.argv[1]))
        print(json.dumps(audit_edges(data.get("nodes", []), data.get("edges", [])),
                         ensure_ascii=False, indent=1))
    else:
        demo = [
            ("Activated SMAD3 is phosphorylated by TGFBR2.", "TGFBR2", "SMAD3",
             "phosphorylation"),
            ("TGF-beta binds TGFBR2 and activates SMAD3.", "TGF-beta", "SMAD3",
             "activation"),
            ("IL-6 inhibits SMAD3 activation.", "IL-6", "SMAD3", "inhibition"),
            ("The complex promotes COL1A1 transcription.", "SMAD3-SMAD4 complex",
             "COL1A1", "transcription"),
            ("Loss of SMAD3 reduces COL1A1 expression.", "SMAD3", "COL1A1",
             "inhibition"),
            ("SMURF2 ubiquitinates TGFBR2.", "SMURF2", "TGFBR2", "ubiquitination"),
        ]
        for q, a, b, k in demo:
            r = audit_relation(q, a, b, k)
            print(f"{r['status']:12s} {k:16s} {a} -> {b}   {q}")
            if r.get("notes"):
                print("             ", "; ".join(r["notes"]))
