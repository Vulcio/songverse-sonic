"""What a side by side review needs, beside each MusicXML file: where every bar is on the PDF's pages, and each place to check"""

import re, json

# (kind, words of the message); what stands in brackets is kept as a value
KINDS = [
    (
        "bar-length",
        r"bar (?P<bar>\d+)(?: of staff (?P<part>\d+))?: adds up to (?P<beats>[\d.]+) beats, not (?P<expected>[\d.]+)",
    ),
    ("bars-length", r"bars (?P<bars>[\d, ]+?)(?: of staff (?P<part>\d+))?: do not add up to (?P<expected>.+) beats"),
    ("bar-gap", r"bar (?P<bar>\d+): its notes do not follow"),
    ("small-notes", r"bar (?P<bar>\d+): small notes left out"),
    ("key-change", r"bar (?P<bar>\d+): the key signature changes from (?P<from>[+-]\d+) to (?P<to>[+-]\d+)"),
    ("syllables", r'verse (?P<verse>\d+): (?P<count>\d+) more syllable\(s\) than notes, near "(?P<near>.*)"'),
    ("syllables", r"(?P<count>\d+) syllable\(s\) without a note"),
    ("no-words", r"no words"),
    ("few-words", r"few words: (?P<sung>\d+) of (?P<notes>\d+)"),
    ("words-missing", r'words missing before "(?P<near>.*?)": (?P<text>.*)'),
    ("words-differ", r"(?:most words differ from|words not in) the ChordPro file: (?P<text>.*)"),
    ("words-unknown", r"words not found in the ChordPro file, kept as read: (?P<text>.*)"),
    ("words-from-chordpro", r"words not readable on the picture, taken from the ChordPro file: (?P<text>.*)"),
    ("text-left-out", r"text not recognised, left out: (?P<text>.*)"),
    ("text-under-music", r"verses or other text printed under"),
    ("chord-unread", r"chord text not read: (?P<text>.*)"),
    ("chord-unknown", r"chord (?P<text>\S+) is not in the ChordPro file"),
    ("chord-outside", r"chord\(s\) outside a bar: (?P<text>.*)"),
    ("staves-differ", r"the staves do not have the same number of bars: (?P<text>.*)"),
    ("symbol-unknown", r"symbol not known: (?P<text>.*)"),
    ("no-stem", r"a note without a stem"),
    ("no-chordpro", r"no ChordPro file"),
    ("page-unread", r"page not read|no notes read"),
    ("bar-changed", r"bar (?P<bar>\d+)(?: of staff (?P<part>\d+))?: "),
]


def box(b):
    x0, y0, x1, y1 = (min(1, max(0, v)) for v in b)
    return [round(v, 4) for v in (x0, y0, x1 - x0, y1 - y0)]


def union(L):
    return [min(b[0] for b in L), min(b[1] for b in L), max(b[2] for b in L), max(b[3] for b in L)]


def review(kind, parts, checks, notes):
    """parts: for each part its bars [(page, line's y, (x0, y0, x1, y1) as fractions of the page) or None]"""
    top = parts[0] if parts else []
    bars = []
    places = []
    for i, b in enumerate(top):
        bars.append(dict(bar=i, **(dict(page=b[0], box=box(b[2])) if b else {})))
    for need, L in ((True, checks), (False, notes)):
        for page, y, t in L:
            k, m = next(((k, m) for k, r in KINDS for m in [re.match(r, t)] if m), ("other", None))
            v = {a: c for a, c in (m.groupdict() if m else {}).items() if c is not None}
            part = v.pop("part", None)
            bar = v.pop("bar", None)
            many = v.pop("bars", None)
            verse = v.pop("verse", None)
            for a, c in v.items():
                if re.fullmatch(r"[+-]?\d+(\.\d+)?", c) and a not in ("text", "near"):
                    v[a] = float(c) if "." in c else int(c)
            for n in [int(q) for q in many.split(",")] if many else [int(bar)] if bar else [None]:
                p = dict(
                    kind="bar-length" if k == "bars-length" else k,
                    check=need,
                    message=t if not many else f"bar {n}: does not add up to {v['expected']} beats",
                )
                pi = int(part) - 1 if part else 0
                if v:
                    p["values"] = dict(v)
                if verse:
                    p["verse"] = int(verse)
                if n is not None:
                    if not part and y:
                        pi = next(
                            (q for q, P in enumerate(parts) if n <= len(P) and P[n - 1] and P[n - 1][:2] == (page, y)),
                            0,
                        )
                    b = parts[pi][n - 1] if pi < len(parts) and n <= len(parts[pi]) else None
                    p.update(part=f"P{pi + 1}", staff=1, bar=n - 1)
                    if b:
                        p.update(page=b[0], box=box(b[2]))
                    elif page:
                        p["page"] = page
                elif page:
                    p["page"] = page
                    at = (
                        next(
                            (
                                (q, L_)
                                for q, P in enumerate(parts)
                                for L_ in [[(i, b) for i, b in enumerate(P) if b and b[:2] == (page, y)]]
                                if L_
                            ),
                            None,
                        )
                        if y
                        else None
                    )
                    if at:
                        p.update(
                            part=f"P{at[0] + 1}",
                            staff=1,
                            bars=[at[1][0][0], at[1][-1][0]],
                            box=box(union([b[2] for _, b in at[1]])),
                        )
                places.append(p)
    return dict(version=1, source=kind, bars=bars, places=places)


def digital(info, path):
    from page import open_pdf

    R = [p.rect for p in open_pdf(path)]
    staves = info["staves"]
    sys_ = {}
    for st in staves:
        sys_[id(st)] = sys_[id(st.up)] if st.up is not None and id(st.up) in sys_ else []
        sys_[id(st)].append(st)

    def at(b, whole):
        st = b["st"]
        r = R[st.page - 1] * st.k
        S = sys_.get(id(st)) or [st]
        S = S if whole else [st]
        return (
            st.page,
            round(st.top),
            (b["x0"] / r.width, min(s.top for s in S) / r.height, b["x1"] / r.width, max(s.bot for s in S) / r.height),
        )

    return [[at(b, not p) for b in P] for p, P in enumerate(info["parts"])]
