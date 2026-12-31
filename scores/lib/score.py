"""Digital sheet music (one or two voices a staff) -> bars of notes, words and chords."""

import re, collections, itertools, statistics
from fractions import Fraction as F
from page import *


class Ev:
    """something that takes time: heads on one stem, or a rest"""

    __slots__ = (
        "x heads rest base dots stem y dur tri on voice tie slur words chords flags full small acc tup beam sx group".split()
    )

    def __init__(s, x, y, base, rest=False):
        s.x, s.y, s.base, s.rest = x, y, base, rest
        s.heads = []
        s.dots = 0
        s.stem = 0
        s.tri = False
        s.on = None
        s.voice = 1
        s.tie = s.slur = None
        s.words = {}
        s.chords = []
        s.full = False
        s.acc = {}
        s.tup = s.beam = s.sx = s.group = None
        s.flags = 0
        s.small = False

    def length(s):
        d = s.base * (2 - F(1, 2**s.dots))
        return d * F(s.tri[1], s.tri[0]) if s.tri else d  # tri: 3 in the time of 2, 2 in the time of 3


class Staff:
    pass


def clusters(vals, gap):
    out = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def find_staves(P, W, least=4):
    rows = collections.defaultdict(list)
    for p in P:
        b = p.bbox
        if b[3] - b[1] <= 1 and b[2] - b[0] > 25:
            rows[round((b[1] + b[3]) / 2, 1)].append((b[0], b[2]))

    def whole(L):  # not the little diagrams of chords side by side
        size = sum(b - a for a, b in set(L))
        return max(b - a for a, b in L) > 45 or size > 0.7 * (max(b for _, b in L) - min(a for a, _ in L))

    rows = {y: L for y, L in rows.items() if whole(L)}
    ys = []
    for y in sorted(rows):
        x0, x1 = min(a for a, _ in rows[y]), max(b for _, b in rows[y])
        if x1 - x0 < 60:
            continue
        if ys and y - ys[-1][0] < 0.7:
            ys[-1] = (ys[-1][0], min(x0, ys[-1][1]), max(x1, ys[-1][2]))
        else:
            ys.append((y, x0, x1))
    out = []
    i = 0
    while i + 4 < len(ys):
        g = [ys[i + k + 1][0] - ys[i + k][0] for k in range(5) if i + k + 1 < len(ys)]
        same = lambda k: all(abs(ys[i + k][e] - ys[i][e]) < 6 for e in (1, 2))
        if len(g) == 5 and least < g[0] < 12 and max(g) - min(g) < 0.4 and all(same(k) for k in range(1, 6)):
            i += 6  # a guitar's six strings: the same music again, as numbers
            continue
        g = g[:4]
        if least < g[0] < 9 and max(g) - min(g) < 0.8 and max(abs(ys[i + k][1] - ys[i][1]) for k in range(5)) < 6:
            s = Staff()
            s.lines = [l[0] for l in ys[i : i + 5]]
            s.top, s.bot = s.lines[0], s.lines[4]
            s.x0 = min(l[1] for l in ys[i : i + 5])
            s.x1 = max(l[2] for l in ys[i : i + 5])
            s.sp = (s.bot - s.top) / 8
            out.append(s)
            i += 5
        else:
            i += 1
    return out


ACCIDENTALS = {"sharp": 1, "flat": -1, "natural": 0, "double-sharp": 2, "flat-flat": -2}  # by their names in MusicXML
RESTS = {"q-rest": F(1), "8-rest": F(1, 2), "16-rest": F(1, 4), "32-rest": F(1, 8)}
KEYS = {"sharp": [8, 5, 9, 6, 3, 7, 4], "flat": [4, 7, 3, 6, 2, 5, 1]}  # steps above the bottom line, treble clef


def octaves(G, P, top, bot):
    """where "8va" and its line stand over the notes, or under them: (from, to, how many octaves)"""
    out = []
    marks = [(g.x, g.x1, g.y, 2 if g.sig == "15ma" else 1) for g in G if g.sig in ("8va", "15ma")]
    words = sorted((g for g in G if not g.sig and g.ch.strip()), key=lambda g: g.x)
    for g in words:
        if g.ch == "8" and not top < g.y < bot:
            after = [o for o in words if abs(o.y - g.y) < 6 and 0 < o.x - g.x < 2.2 * g.size]
            if "".join(o.ch for o in after)[:2].lower() in ("va", "vb"):
                marks.append((g.x, after[1].x1, g.y, 1))
    for x0, x1, y, n in marks:
        end = x1
        for p in sorted((p for p in P if not p.curves and y - 14 < p.bbox[1] < y + 2), key=lambda p: p.bbox[0]):
            b = p.bbox
            if b[3] - b[1] < 0.8 and b[2] > end and -2 < b[0] - end < 9:
                end = b[2]
        if end - x1 > 6:
            out.append((x0 - 3, end + 3.2, n if y < bot else -n))
    return out


def new_key(st, x, acc, heads):
    """the key signature right after a bar line, and its signs; None when what's there is a note's"""
    from_f = 2 * (clef_at(st, x + 1) == "F")
    near = sorted(a for a in acc if x < a[0] < x + 90)
    was = key_at(st, x)
    old = KEYS["sharp" if was > 0 else "flat"][: abs(was)]
    at = x + 6
    gone = []
    for a in near:
        if a[2] == "natural" and a[0] < at + 13 and any(abs(a[1] - k + from_f) < 0.6 for k in old):
            gone.append(a)
            at = a[0]
    for want in ("sharp", "flat"):
        mine = []
        x_ = at
        for a in near:
            if a[2] == want and len(mine) < 7 and a[0] < x_ + 14 and abs(a[1] - KEYS[want][len(mine)] + from_f) < 0.6:
                mine.append(a)
                x_ = a[0]
        if mine and (len(mine) > 1 or gone) and not any(-1 < h - mine[-1][0] < 11 for h in heads):
            return (len(mine) if want == "sharp" else -len(mine)), gone + mine
    if len(gone) > 1 and len(gone) == abs(was) and not any(-1 < h - gone[-1][0] < 11 for h in heads):
        return 0, gone
    return None


def clef_at(st, x):
    return next((c for at, c in reversed(st.clefs) if at <= x), st.clef)


def key_at(st, x):
    return next((k for at, k in reversed(st.keys) if at <= x + 1), st.key)


def octave_at(st, x):
    return sum(n for a, b, n in st.octaves if a <= x <= b)


def beam_groups(ev, beams):
    """the notes under each beam: how a tuplet whose figure isn't printed is told"""
    long = [b for b in beams if not any(o is not b and o[0] - 1 <= b[0] and b[1] <= o[1] + 1 and o[1] - o[0] > b[1] - b[0] + 2 and abs(o[2] - b[2]) < 14 for o in beams)]
    for n, b in enumerate(long):
        for e in ev:
            if e.flags and e.sx is not None and b[0] - 1 <= e.sx <= b[1] + 1 and e.group is None:
                y = b[2] + (b[3] - b[2]) * (e.sx - b[0]) / max(b[1] - b[0], 0.1)
                if (y < e.y) == (e.stem > 0):
                    e.group = n


def read_staff(st, G, P, warn):
    top, bot, sp = st.top, st.bot, st.sp
    step = lambda y: (bot - y) / sp
    lo, hi = st.zone
    G = [g for g in G if lo < g.y < hi]
    P = [p for p in P if lo - 5 < (p.bbox[1] + p.bbox[3]) / 2 < hi + 5]
    S = [g for g in G if g.sig]
    vert = []
    quads = []
    dots = []
    curves = []
    for p in P:
        b = p.bbox
        w, h = b[2] - b[0], b[3] - b[1]
        if p.curves:
            if 0.9 < w < 3.4 and 0.9 < h < 3.4:
                dots.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
            elif w > 6 and h < 60 and p.kind != "dash":
                curves.append(b)
        elif w < 1.2 and h > 5:
            vert.append((round((b[0] + b[2]) / 2, 1), b[1], b[3]))
        elif p.kind == "fill" and w > 1.4 and h > 1.1:
            quads.append((b, p.pts))
    dots += [((g.x + g.x1) / 2, g.y) for g in S if g.sig == "dot"]
    dots = [
        d for i, d in enumerate(dots) if not any(abs(d[0] - e[0]) < 0.6 and abs(d[1] - e[1]) < 0.6 for e in dots[:i])
    ]
    vert = sorted(set(vert))
    # bar lines
    near = 0.32 if st.k == 1 else 0.7  # an enlarged staff's distances are less exact
    bl = []
    for x, a, b in vert:
        if (
            x > st.x0 + 2
            and abs(a - top) < near
            and abs(b - bot) < near
            and not any(
                abs(b - g.y) < 1.2 and abs(x - g.x1) < 1.5 or abs(a - g.y) < 1.2 and abs(x - g.x) < 0.9
                for g in S
                if g.sig in ("black", "half")
            )
        ):
            bl.append((x, "thin"))
    bl += [x for x in st.span if x[0] > st.x0 + 2]
    spx = {x for x, _ in st.span}
    for b, pts in quads:
        if 1.6 < b[2] - b[0] < 4.5 and abs(b[1] - top) < 1.5 and abs(b[3] - bot) < 1.5:
            bl.append(((b[0] + b[2]) / 2, "thick"))
    repdots = [g.x for g in S if g.sig == "dots" and top - 2 < g.y < bot + 2]
    two = [
        g
        for g in S
        if g.sig == "dot"
        and top + 2 * sp < g.y < bot - 2 * sp + 1
        and any(o.sig == "dot" and abs(o.x - g.x) < 0.4 and 1.5 * sp < abs(o.y - g.y) < 2.5 * sp for o in S)
        and not any(h.sig in ("black", "half") and 0 < g.x - h.x < 15 and abs(h.y - g.y) < 3 * sp for h in S)
    ]
    lone = [
        g
        for g in S
        if g.sig == "dot"
        and g not in two
        and any(
            min(abs(g.y - top - q * sp) for q in (1.5, 2.5)) < 0.8
            and o.sig == "dot"
            and abs(o.x - g.x) < 0.4
            and 0.8 * sp < abs(o.y - g.y) < 1.2 * sp
            and min(abs(o.y - top - q * sp) for q in (1.5, 2.5)) < 0.8
            for o in S
        )
    ]
    pair = [c for c in clusters([x for x, _ in bl], 6) if len(c) > 1]
    two += [g for g in lone if any(-1 < g.x - c[-1] < 9 or -11 < g.x - c[0] < 0 for c in pair)]
    repdots += [g.x for g in two]
    S = [g for g in S if g not in two]
    st.bars = []
    for c in clusters([x for x, _ in bl], 6):
        ks = [k for x in c for k in {k for y, k in bl if y == x}]
        thick = [x for x, k in bl if k == "thick" and x in c]
        x = c[-1]
        kind = "thin"
        if thick:
            t = thick[0]
            fwd = any(-1 < r - c[-1] < 9 for r in repdots)
            back = any(-11 < r - c[0] < 0 for r in repdots)
            kind = "both" if fwd and back else "forward" if fwd else "backward" if back else "final"
        elif len(c) > 1:
            fwd = any(-1 < r - c[-1] < 9 for r in repdots)
            back = any(-11 < r - c[0] < 0 for r in repdots)
            kind = "both" if fwd and back else "forward" if fwd else "backward" if back else "double"
        st.bars.append((c[0], x, kind))
    isbar = lambda x, a, b: (
        any(b0 - 0.5 <= x <= b1 + 0.5 for b0, b1, _ in st.bars) and abs(a - top) < near and abs(b - bot) < near
    )
    stems = [v for v in vert if not isbar(*v)]
    # clef, key, time
    clefs = sorted((g for g in S if g.sig in ("G", "F")), key=lambda g: g.x)
    st.clef = clefs[0].sig if clefs else "G"
    left = min([g.x1 for g in clefs if g.x < st.x0 + 30], default=st.x0 + 2)
    if not clefs:
        warn("no clef on a staff")
    acc = sorted({(g.x, step(g.y), g.sig) for g in S if g.sig in ACCIDENTALS and -9 < step(g.y) < 17})
    used = set()
    st.clefs = [(g.x, g.sig) for g in clefs] or [(st.x0, st.clef)]
    st.octaves = octaves(G, P, top, bot)
    st.key = 0
    firsthead = min([g.x for g in S if g.sig in ("black", "half", "whole")], default=999)
    for want in ("sharp", "flat"):
        signs = []
        x = left
        for a in acc:
            if (
                a[2] == want
                and len(signs) < 7
                and a[0] < x + 13
                and a[0] < left + 60
                and abs(a[1] - KEYS[want][len(signs)] + 2 * (st.clef == "F")) < 0.6
            ):
                signs.append(a)
                x = a[0]
        # right before the first note it's that note's own; but for several, on a line that starts close to its key
        apart = [a for a in signs if firsthead - a[0] >= 9]
        signs = signs if not apart and len(signs) > 1 else apart
        if signs:
            used.update(signs)
            st.key = len(signs) if want == "sharp" else -len(signs)
            break
    st.keys = [(st.x0, st.key)]
    heads = [g.x for g in S if g.sig in ("black", "half", "whole")]
    for _, x, _ in st.bars:  # a new key after a bar line
        found = new_key(st, x, [a for a in acc if a not in used], heads)
        if found:
            st.keys.append((x, found[0]))
            used.update(found[1])
    digs = sorted({(g.x, g.y, int(g.sig[1])) for g in S if re.match(r"d\d$", g.sig) and top - 1 < g.y < bot + 3})
    st.times = []
    for c in clusters([d[0] for d in digs], 9):
        up = [d for d in digs if c[0] <= d[0] <= c[-1] and d[1] < top + 5 * sp]
        dn = [d for d in digs if c[0] <= d[0] <= c[-1] and d[1] >= top + 5 * sp]
        if up and dn:
            t = (c[0], int("".join(str(d[2]) for d in up)), int("".join(str(d[2]) for d in dn)))
            if t[1] and t[2] in (2, 4, 8, 16):
                st.times.append(t)
    for g in S:
        if g.sig == "C":
            st.times.append((g.x, 4, 4))
        if g.sig == "cut" and not any(abs(t[0] - g.x) < 30 for t in st.times):
            st.times.append((g.x, 2, 2))
    st.fermata = [g.x for g in S if g.sig == "fermata"]
    st.cross = {(round(g.x, 1), round(g.y, 1)) for g in S if isinstance(g.sig, Cross)}
    # note heads by stem
    ev = []
    bystem = {}
    small = []
    lonely = []
    for g in S:
        if g.sig not in ("black", "half", "whole"):
            continue
        if g.size < 0.8 * max(o.size for o in S if o.sig in ("G", "black", "half", "whole")):
            n = round(step(g.y))
            v = [
                v
                for v in stems
                if (abs(v[0] - g.x) < 1.6 or abs(v[0] - g.x1) < 2.6 or abs(v[0] - g.x - 5) < 1.2)
                and v[1] - 2 < g.y < v[2] + 2
            ]
            e = Ev(g.x, g.y, F(4) if g.sig == "whole" else F(2) if g.sig == "half" else F(1))
            e.small = True
            e.heads.append((n, g.y, g.x))
            e.voice = 2
            if v:
                e.stem = 1 if v[0][0] - g.x > 2.6 else -1
                e.sx = v[0][0]
            same = next((o for o, w_ in small if v and w_ == v[0] and o.base == e.base), None)
            if same:
                same.heads.append((n, g.y, g.x))
                same.x = min(same.x, g.x)
                continue
            small.append((e, v[0] if v else None))
            continue
        q = 4 if isinstance(g.sig, Stroke) else step(g.y)
        n = round(q)
        if abs(q - n) > 0.3 or not -9 < n < 17:
            continue
        w = g.x1 - g.x if 4 < g.x1 - g.x < 9 else 6.7
        own = None
        if g.sig != "whole":
            tl = 3.6 if isinstance(g.sig, Cross) else 2
            c = [
                v
                for v in stems
                if v[1] - tl < g.y < v[2] + tl and (abs(v[0] - (g.x + w)) < 2.6 or abs(v[0] - g.x) < 1.6)
            ]
            c = [v for v in c if (abs(v[2] - g.y) < 3 or abs(v[1] - g.y) < 3 or v[2] - v[1] > 22)]

            def score(v):
                up = abs(v[0] - (g.x + w)) < 2.6
                return min(abs(v[2] - g.y), 9) if up else min(abs(v[1] - g.y), 9)

            c.sort(key=score)
            two = [v for v in c if score(v) < 2.2]
            use = two if len(two) > 1 and abs(two[0][0] - two[1][0]) > 3 else c[:1]
        else:
            use = [None]
        for v in use or [None]:
            if v and v in bystem:
                e = bystem[v]
            else:
                e = Ev(g.x, g.y, F(4) if g.sig == "whole" else F(2) if g.sig == "half" else F(1))
                ev.append(e)
                if v:
                    bystem[v] = e
                    e.stem = 1 if abs(v[0] - (g.x + w)) < 2.6 else -1
            e.heads.append((n, g.y, g.x))
            e.x = min(e.x, g.x)
    # a head its chord's stem doesn't reach
    for e in [e for e in ev if e.stem == 0 and e.base != 4]:
        close = [
            o
            for o in ev
            if o is not e and o.stem and abs(o.x - e.x) < 1.5 and any(abs(h[1] - e.y) < 8 * sp for h in o.heads)
        ]
        # the one whose stem runs beside it, of two voices at the same place
        beside = [o for v, o in bystem.items() if any(o is q for q in close) and v[1] - 2 < e.y < v[2] + 2]
        o = next(iter(beside or close), None)
        if o:
            o.heads += e.heads
            ev.remove(e)
            lonely.append(e)
    for e in ev:  # a stroke or a diamond alone in the bar, for the rhythm
        if e.stem == 0 and e.base == 2 and all((round(h[2], 1), round(h[1], 1)) in st.cross for h in e.heads):
            e.base = F(4)
    if len([e for e in ev if e.stem == 0 and e.base != 4]):
        warn("a note without a stem")
    # whole notes stacked at one place
    for e in [e for e in ev if e.base == 4]:
        for o in ev:
            if (
                o is not e
                and o in ev
                and e in ev
                and o.base == 4
                and abs(o.x - e.x) < 1.5
                and e.heads
                and o.heads
                and st.voices == 1
            ):
                e.heads += o.heads
                ev.remove(o)
    # a stroke hangs from its lower end: from here on it's where it crosses the middle line
    st.strokes = set()
    low = {(g.x, g.y) for g in S if isinstance(g.sig, Stroke) and g.y > top + 5 * sp}
    for e in ev:
        for i, h in enumerate(e.heads):
            if (h[2], h[1]) in low:
                e.heads[i] = (h[0], round(top + 4 * sp, 1), h[2])
                e.y = e.heads[i][1]
                st.strokes.add((round(h[2], 1), e.y))
                st.cross.add((round(h[2], 1), e.y))
    # beams and flags
    beams = []
    for b, pts in quads:
        if b[2] - b[0] < 3.5 or b[3] - b[1] > 60:
            continue
        X0, X1 = b[0], b[2]
        L = [y for x, y in pts if x < X0 + 0.6]
        R = [y for x, y in pts if x > X1 - 0.6]
        if not L or not R:
            continue
        if max(max(L) - min(L), max(R) - min(R)) > 4.5:
            continue
        beams.append((X0, X1, sum(L) / len(L) if len(L) else 0, sum(R) / len(R)))
        beams[-1] = (X0, X1, (max(L) + min(L)) / 2, (max(R) + min(R)) / 2)
    beams = [b for i, b in enumerate(beams) if not any(max(abs(b[k] - c[k]) for k in range(4)) < 1 for c in beams[:i])]
    beamed = set()
    for v, e in bystem.items():
        if e.base != 1:
            continue
        x, a, b = v
        lv = 0
        for bm in beams:
            if bm[0] - 0.9 <= x <= bm[1] + 0.9 and any(abs(s[0] - bm[0]) < 1 or abs(s[0] - bm[1]) < 1 for s in stems):
                y = bm[2] + (bm[3] - bm[2]) * (x - bm[0]) / max(bm[1] - bm[0], 0.1)
                if a - 3 < y < b + 3:
                    lv += 1
                    beamed.add(bm)
        if not lv:
            lv = sum(
                {
                    round(g.y): 3 if "32" in g.sig else 2 if "16" in g.sig else 1
                    for g in S
                    if g.sig and g.sig.startswith("flag") and abs(g.x - x) < 1.8 and a - 4 < g.y < b + 4
                }.values()
            )
        e.base = F(1, 2**lv)
        e.flags = lv
        e.sx = x
    # rests
    for g in S:
        if (
            g.sig in RESTS
            and g.y < top - 9
            and st.times
            and st.times[0][0] - 60 < g.x < st.times[0][0] + 90
            and not any(abs(o.x - g.x) < 25 and top - 14 < o.y < bot + 14 for o in S if o.sig in ("black", "half"))
        ):
            continue  # 'swing' signs over the first bar
        if g.sig in RESTS and top - 14 < g.y < bot + 18:
            ev.append(Ev(g.x, g.y - 5, RESTS[g.sig], True))
        if g.sig in ("half-rest", "whole-rest"):
            ev.append(Ev(g.x, g.y, F(4) if g.sig[0] == "w" else F(2), True))
            ev[-1].full = g.sig[0] == "w"
    for b, pts in quads:
        w, h = b[2] - b[0], b[3] - b[1]
        if (
            (6 if not small or any(bm[0] - 1 <= b[0] <= bm[1] + 1 for bm in beams if bm[1] - bm[0] > 11) else 4.8)
            < w
            < 10
            and 1.8 < h < 3.6
            and top - 14 < b[1] < bot + 14
            and all(abs(x - b[0]) < 0.5 or abs(x - b[2]) < 0.5 for x, _ in pts)
            and not any(abs(s[0] - b[0]) < 0.9 or abs(s[0] - b[2]) < 0.9 for s in stems)
        ):
            k = round((b[1] - top) / (2 * sp))
            hang = abs(b[1] - (top + k * 2 * sp))
            k = round((b[3] - top) / (2 * sp))
            sit = abs(b[3] - (top + k * 2 * sp))
            e = Ev(b[0], (b[1] + b[3]) / 2, F(4) if hang < sit else F(2), True)
            e.full = hang < sit
            ev.append(e)
    # dots
    for dx, dy in dots:
        if any(abs(dx - r - 1.2) < 1.6 for r in repdots):
            continue
        if any(
            4 < dx - o.x < 12
            and -3.5 < dy - o.y < 1.2
            and any(0 < o.x - h[2] < 12 and abs(dy - h[1]) < 4.2 for e in ev for h in e.heads)
            for o, _ in small
        ):
            continue  # a small note's
        c = [
            (e, h)
            for e in ev
            for h in (e.heads or [(0, e.y, e.x)])
            if 5 < dx - h[2] < 21 and abs(dy - h[1]) < (4.2 if e.heads else 8)
        ]
        if c:
            # between two heads, it's the lower one's: a note on a line has its dot above the line
            e = min(c, key=lambda k: (round(abs(dy - k[1][1]) / 3.2), round(dx - k[1][2]), dy > k[1][1] + 1, -len(k[0].heads)))[0]
            for o in ev:  # one head for two voices: the dot is for both
                if o is e or o.base == e.base and o.heads and o.heads == e.heads:
                    o.acc.setdefault("dots", set()).add((round(dy), dx))
    for e in ev:
        d = e.acc.pop("dots", ())
        e.dots = min(2, max((len(clusters([x for y, x in d if abs(y - y0) < 2], 1.5)) for y0, _ in d), default=0))
        if e.full:
            e.dots = 0
    # accidentals on the head they precede
    for a in acc:
        if a in used:
            continue
        c = [(e, h) for e in ev for h in e.heads if 0 < h[2] - a[0] < 28 and abs(h[0] - a[1]) < 0.6]
        # beyond 16 points, only past the other signs of its chord
        c = [k for k in c if k[1][2] - a[0] < 16 or any(a[0] < o[0] < k[1][2] and o not in used for o in acc if o is not a)]
        if c:
            e, h = min(c, key=lambda k: k[1][2] - a[0])
            e.acc[h[0]] = a[2]
    # a chord drawn with one stem per head: one event. A second's head sits across the stem
    sv = {id(e): v for v, e in bystem.items()}
    L = sorted((e for e in ev if id(e) in sv), key=lambda e: sv[id(e)])
    gone = set()
    for i, e in enumerate(L):
        if id(e) in gone:
            continue
        for o in L[i + 1 :] + L[i + 1 :]:
            a_, b_ = sv[id(e)], sv[id(o)]
            if b_[0] - a_[0] > 0.9:
                continue
            if (
                id(o) in gone
                or o.base != e.base
                or min(a_[2], b_[2]) - max(a_[1], b_[1]) < (3 if o.stem == e.stem else -1)
                and not (o.stem == e.stem and o.dots == e.dots and abs(o.x - e.x) < 1.5)
            ):
                continue
            if o.stem != e.stem and not any(abs(h[0] - k[0]) == 1 for h in e.heads for k in o.heads):
                continue
            e.heads += [h for h in o.heads if all(h[0] != k[0] for k in e.heads)]
            e.dots = max(e.dots, o.dots)
            e.acc.update(o.acc)
            e.x = min(e.x, o.x)
            if o.stem != e.stem:
                ln = max((a_, b_), key=lambda v: v[2] - v[1])
                mid_ = sum(h[1] for h in e.heads) / len(e.heads)
                e.stem = 1 if mid_ - ln[1] > ln[2] - mid_ else -1
            sv[id(e)] = (a_[0], min(a_[1], b_[1]), max(a_[2], b_[2]))
            gone.add(id(o))
    ev = [e for e in ev if id(e) not in gone]
    for e, v in small:
        if v and e.base == 1:
            lv = sum(
                1
                for bm in beams
                if bm[0] - 0.9 <= v[0] <= bm[1] + 0.9
                and v[1] - 3 < bm[2] + (bm[3] - bm[2]) * (v[0] - bm[0]) / max(bm[1] - bm[0], 0.1) < v[2] + 3
            ) or sum(
                {round(g.y): 1 for g in S if g.sig and g.sig.startswith("flag") and abs(g.x - v[0]) < 1.8}.values()
            )
            e.base = F(1, 2**lv)
            e.flags = lv
        e.dots = (
            1
            if any(
                4 < dx - e.x < 14
                and abs(dy - e.y) < 3.5
                and not any(
                    5 < dx - h[2] < 21 and abs(dy - h[1]) < 3.5 and abs(o.x - e.x) < 3 for o in ev for h in o.heads
                )
                for dx, dy in dots
            )
            else 0
        )
    if st.times and st.times[0][0] < st.x0 + 90 and not any(b[0] < st.times[0][0] for b in st.bars):
        ev = [e for e in ev if e.x > st.times[0][0]]  # notes in a tempo mark
    st.small = sorted((e for e, _ in small), key=lambda e: e.x)
    ev.sort(key=lambda e: e.x)
    odd = {
        "%s %s" % (g.font[:10], g.gid if g.gid is not None else g.ch)
        for g in G
        if not g.sig
        and g.size / sp > 7.5
        and re.match("Leipzig|TTE|Maestro|Finale(?!Lyr|Text)", g.font)
        and g.ch.strip()
        and top - 12 < g.y < bot + 12
        and g.x > st.x0
    }
    if any(g.ch == "\ufffd" and not g.font and top - 12 < g.y < bot + 12 for g in G):
        warn("symbols whose font the PDF has lost")
    odd = {o for o in odd if not re.search(" (3|12)$", o)}  # a space, a bracket
    if odd:
        warn("symbol not known: " + ", ".join(sorted(odd)))
    # triplets
    st.tri = [
        ((g.x + g.x1) / 2 if g.x1 - g.x > 1 else g.x + 3, g.y, int(g.sig[-1]))
        for g in S
        if g.sig and g.sig[:6] == "tuplet"
    ] + [
        ((g.x + g.x1) / 2, g.y - 3, int(g.ch))
        for g in G
        if not g.sig
        and g.ch in ("2", "3", "4", "5", "6")
        and "Times" in g.font
        and top - 22 < g.y < bot + 24
        and not (g.y < top - 3 and False)
        and tri_alone(g, G)
    ]
    beam_groups(ev, beams)
    st.ev, st.curves, st.beams = ev, dedupe(curves), beams
    st.coda = [(g.x, g.y) for g in S if g.sig == "coda"]
    st.segno = [g.x for g in S if g.sig == "segno"]
    st.hooks = [
        p.bbox
        for p in P
        if not p.curves
        and p.bbox[2] - p.bbox[0] > 18
        and top - 42 < p.bbox[1] < top - 6
        and p.bbox[3] - p.bbox[1] < 24
        and p.kind == "stroke"
    ]


def tri_alone(g, G):
    return not any(o is not g and not o.sig and o.ch.strip() and abs(o.y - g.y) < 4 and -7 < o.x - g.x < 9 for o in G)


def dedupe(c):
    out = []
    for b in sorted(set(c)):
        if not any(max(abs(b[k] - o[k]) for k in range(4)) < 3 for o in out):
            out.append(b)
    return out


# ---- bars: who sings when
LONG = {F(1): (F(1), 0), F(2): (F(2), 0), F(3): (F(2), 1), F(4): (F(4), 0), F(3, 2): (F(1), 1), F(7, 2): (F(2), 2)}


def tot4(g):
    return sum(e.length() for e in g) == 2  # four quavers over a whole 6/8 bar are two pairs


def solve(ev, T, tris, fix):
    """gives each event its start; returns (length, ok)"""
    keep = [(e, e.base, e.dots, e.full) for e in ev]
    said = []
    got, ok = solve_printed(ev, T, tris, said)
    if not ok:
        # tuplets go on without their figure: groups of three or six under one beam, in the time of two or four
        groups = collections.defaultdict(list)
        for e in ev:
            if e.group is not None and not e.dots:
                groups[e.group].append(e)
        over = sum((e.length() for e in ev), F(0)) - T
        if len(ev) >= 6 and over == sum((e.length() for e in ev), F(0)) / 3:  # a bar of nothing else, its first note apart
            groups = {0: [e for e in ev if e.heads and not e.dots]}
        three = [g for g in groups.values() if g and len(g) % 3 == 0 and len({e.base for e in g}) == 1]
        for pick in ([g for g in three if g[0].base == base and g[0].stem in stems] for stems in ((1, -1), (1,), (-1,)) for base in (F(1, 2), F(1, 4), F(1, 8))):
            if not pick:
                continue
            found = [(e.on, e.voice, e.base, e.dots, e.full, e.tri) for e in ev]
            for e, *v in keep:
                e.base, e.dots, e.full = v
                e.tri = any(e in g for g in pick) and (3, 2)
            f = []
            g2, o2 = solve_(ev, T, [], f)
            if o2 and not f:
                return g2, o2
            for e, v in zip(ev, found):  # as it was
                e.on, e.voice, e.base, e.dots, e.full, e.tri = v
    fix += said
    return got, ok


def solve_printed(ev, T, tris, fix):
    """the same, with the tuplets whose figure is printed"""
    if not ev:
        return F(0), True
    if tris:  # a figure over the notes may belong to a chord's name: only a tuplet when the bar needs one
        keep = [(e, e.base, e.dots, e.full) for e in ev]
        f = []
        got, ok = solve_(ev, T, [], f)
        if ok and not f:
            return got, ok
        for e, *v in keep:
            e.base, e.dots, e.full = v
        if any(t[2] == 2 for t in tris):  # two notes under a 2 fill three quavers: written as quavers, or as crotchets
            for alt in (False, True):
                f = []
                got, ok = solve_(ev, T, tris, f, alt)
                if ok:
                    fix += f
                    return got, ok
                for e, *v in keep:
                    e.base, e.dots, e.full = v
                    e.tri = None
    return solve_(ev, T, tris, fix)


def one_line(ev, T):
    """one voice through the bar taking one note at each place, and the other notes under it"""
    C = []
    for e in sorted(ev, key=lambda e: e.x):
        if C and e.x - C[-1][0].x < (10.6 if {e.stem, C[-1][-1].stem} == {1, -1} and not e.rest else 4):
            C[-1].append(e)
        else:
            C.append([e])
    if sum(len(c) > 1 for c in C) > 8 or any(len(c) > 3 for c in C):
        return False
    best = None
    for pick in itertools.product(*C):
        if sum((e.length() for e in pick), F(0)) != T:
            continue
        t = F(0)
        at = {}
        for e, c in zip(pick, C):
            for o in c:
                at[id(o)] = t
            t += e.length()
        rest = [o for c in C for o in c if not any(o is e for e in pick)]
        end = F(0)
        ok = True
        for o in rest:
            if at[id(o)] < end:
                ok = False
            end = at[id(o)] + o.length()
        if not ok or end > T:
            continue
        n = sum(e.stem for e, c in zip(pick, C) if len(c) > 1)
        if best is None or abs(n) > abs(best[0]):
            best = (n, at, rest)
    if best is None:
        return False
    n, at, rest = best
    v = 1 if n >= 0 else 2
    for e in ev:
        e.on = at[id(e)]
        e.voice = 3 - v if any(e is o for o in rest) else v
    return True


def solve_(ev, T, tris, fix, alt=False):
    for tx, _, num in tris:
        near = sorted((e for e in ev if e.base <= 1 or True), key=lambda e: abs(e.x + 4 - tx))
        best = None
        for vset in ({1, 0}, {-1, 0}, {1, -1, 0}):
            L = [e for e in ev if e.stem in vset]
            for i in range(len(L)):
                for k in {5: (4, 5), 6: (5, 6)}.get(num, (2, 3, 4)):
                    grp = L[i : i + k]
                    if len(grp) < k or num == 4 and k < 3:
                        continue
                    tot = sum(e.length() for e in grp)
                    if (
                        any(e.tri or e.full for e in grp)
                        or tot
                        not in {
                            3: (F(3, 4), F(3, 2), F(3), F(6)),
                            2: (F(1, 2), F(1), F(2)),
                            4: (F(1), F(2)),
                            5: (F(5, 4), F(5, 2)),
                            6: (F(3, 2), F(3)),
                        }[num]
                    ):
                        continue
                    c = (grp[0].x + grp[-1].x + 8) / 2
                    d = abs(c - tx)
                    if d < 9 and (best is None or (d, k) < best[0]):
                        best = ((d, k), grp)
        if best:
            four = tot4(best[1])
            for e in best[1]:
                e.tri = (
                    (4, 3)
                    if alt and num == 2 and e.base == 1
                    else (3, 2)
                    if num == 3
                    else (5, 4)
                    if num == 5
                    else (6, 4)
                    if num == 6
                    else (2, 3)
                    if num == 2 or four
                    else (4, 3)
                )

    def lay(L):
        t = F(0)
        for e in L:
            e.on = t
            t += e.length()
        return t

    if len(ev) == 1 and ev[0].rest and ev[0].base == 2 and T != 2:
        ev[0].full = True
        fix.append("a half rest printed alone in a bar")
    for e in ev:
        if e.full:
            e.base = T
            e.dots = 0
    full = [e for e in ev if e.full]
    if len(full) == 1 and len(ev) > 1:
        left = T - sum((e.length() for e in ev if not e.full), F(0))
        if left in LONG and not any(
            a is not b and not a.rest and not b.rest and abs(a.x - b.x) < 4 for a, b in itertools.combinations(ev, 2)
        ):
            full[0].base, full[0].dots = LONG[left]
            full[0].full = False
            fix.append("a whole rest printed in part of a bar")
    if len(full) == len(ev) == 2 and T == 4:
        for e in ev:
            e.base = F(2)
            e.full = False  # a rest for each chord
    # events at one place with opposite stems: two voices
    pairs = any(
        a is not b and not a.rest and not b.rest and abs(a.x - b.x) < 4 for a, b in itertools.combinations(ev, 2)
    )
    if not pairs:
        t = lay(ev)
        for e in ev:
            e.voice = 1
        r = [e for e in ev if e.rest and not e.dots and not e.full and e.length() / 2 == T - t]
        if t < T and len(r) == 1 and len(ev) > 2:
            r[0].dots = 1
            fix.append("a rest printed without its dot")
            lay(ev)
            return T, True
        if t <= T or not ({1, -1} <= {e.stem for e in ev}) and not any(e.stem == 0 and not e.rest for e in ev):
            return t, t == T
    # two voices
    notes = [e for e in ev if not e.rest]
    rests = [e for e in ev if e.rest]
    wh = [e for e in notes if e.stem == 0]
    ys = [e.y for e in notes]
    midy = sum(ys) / len(ys) if ys else 0
    best = None

    def ends(L):
        return sum((e.length() for e in L), F(0))

    opts = [((1,) if e.stem > 0 else (2,) if e.stem < 0 else (1, 2)) for e in notes] + [(0, 1, 2) for _ in rests]
    if len(rests) > 6 or len(wh) > 3:
        return lay(ev), False
    alle = notes + rests
    for ch in itertools.product(*opts):
        A = sorted([e for e, c in zip(alle, ch) if c in (0, 1)], key=lambda e: e.x)
        B = sorted([e for e, c in zip(alle, ch) if c in (0, 2)], key=lambda e: e.x)
        a, b = ends(A), ends(B)
        cost = (a != T and bool(A)) + (b != T and bool(B)) + (not A or not B) * 0.5
        # notes over one another must start together
        ta = {}
        t = F(0)
        for e in A:
            ta[id(e)] = t
            t += e.length()
        t = F(0)
        tb = {}
        for e in B:
            tb[id(e)] = t
            t += e.length()
        for x, y in itertools.product(A, B):
            if x is not y and not x.rest and not y.rest and abs(x.x - y.x) < 3 and ta[id(x)] != tb[id(y)]:
                cost += 0.4
            if x is y and ta[id(x)] != tb[id(x)]:
                cost += 0.6
        cost += 0.01 * sum(1 for e, c in zip(alle, ch) if e.rest and c and (c == 1) != (e.y < midy))
        if best is None or cost < best[0]:
            best = (cost, ch, ta, tb, a, b)
        if cost == 0:
            break
    cost, ch, ta, tb, a, b = best
    for e, c in zip(alle, ch):
        e.voice = c or 1
        e.on = ta.get(id(e), tb.get(id(e)))
        if c == 0:
            e.voice = 0
    if cost >= 0.4 and one_line(ev, T):
        return T, True
    if (
        cost >= 1
        and not pairs
        and not wh
        and (
            a != b
            or a != T
            and abs(
                min((e.x for e, c in zip(alle, ch) if c in (0, 1)), default=0)
                - min((e.x for e, c in zip(alle, ch) if c in (0, 2)), default=0)
            )
            > 14
        )
    ):
        t = lay(ev)
        for e in ev:
            e.voice = 1
        return t, False
    if cost >= 1:  # a voice that comes and goes: place its notes under the full one's
        full, other, tf = (ta, 2, a) if a == T else (tb, 1, b) if b == T else (None, 0, 0)
        if full is not None:
            ref = sorted((e.x, full[id(e)]) for e in alle if id(e) in full)
            ok = True
            last = F(0)
            for e in sorted((e for e, c in zip(alle, ch) if c == other), key=lambda e: e.x):
                m_ = [o for x, o in ref if abs(x - e.x) < 5]
                e.on = m_[0] if m_ else last
                if e.on < last or e.on + e.length() > T:
                    ok = False
                last = e.on + e.length()
            return T, ok
        return max(a, b), False
    return max(a, b), cost < 0.4


# ---- a whole song
def scale(items, W):
    """the distances looked for are those of a staff 5.67 points from line to line: a smaller one is enlarged to it"""
    if not any(isinstance(i, Glyph) and own_signs(i) for i in items):
        return 1
    ss = find_staves([i for i in items if isinstance(i, Path)], W, 2.2)
    space = statistics.median(2 * s.sp for s in ss) if ss else 5.67
    return round(5.67 / space, 3) if space < 5.25 else 1

def in_boxes(G, P):
    """letters in a frame (A, B', "Capo 2") name a part of the song: taken out of the words and chords. Sibelius's only: JEM
    frames other things"""
    out = []
    if not any(SIBELIUS.match(g.font) or MUSESCORE.match(g.font) for g in G):
        return G, out
    for p in P:
        x0, y0, x1, y1 = p.bbox
        if p.kind == "stroke" and not p.curves and len(p.pts) >= 4 and 8 < x1 - x0 < 200 and 10 < y1 - y0 < 26:
            own = [g for g in G if not g.sig and x0 < g.x < x1 and y0 < g.y < y1]
            if own:
                G = [g for g in G if g not in own]
                own.sort(key=lambda g: g.x)
                out.append((x0, y0, "".join(g.ch for g in own).strip()))
    return G, out


def read_song(path):
    doc = open_pdf(path)
    fonts = Fonts(doc)
    staves = []
    notes = []
    head = []
    for n in range(len(doc)):
        I, W, H = read_page(doc, n, fonts)
        k = scale(I, W)
        I = enlarge(I, k)
        W, H = W * k, H * k
        P = [i for i in I if isinstance(i, Path)]
        G, boxed = in_boxes([i for i in I if isinstance(i, Glyph)], P)
        ss = find_staves(P, W)
        # bar lines drawn through a piano's two staves
        ls = [
            ((p.bbox[0] + p.bbox[2]) / 2, p.bbox[1], p.bbox[3], "thick" if p.bbox[2] - p.bbox[0] > 1.6 else "thin")
            for p in P
            if not p.curves and p.bbox[2] - p.bbox[0] < 4.5 and p.bbox[3] - p.bbox[1] > 40
        ]
        for s in ss:
            s.span = sorted(
                {
                    (round(x, 1), k)
                    for x, a, b, k in ls
                    if a < s.top + 0.6
                    and b > s.bot - 0.6
                    and any(abs(a - o.top) < 1 for o in ss)
                    and any(abs(b - o.bot) < 1 or abs(b - o.top) < 1 and o is not s for o in ss)
                }
            )
        for i, s in enumerate(ss):
            up = ss[i - 1].bot if i else -40
            dn = ss[i + 1].top if i + 1 < len(ss) else H + 40
            s.zone = (
                max(s.top - 46, (up + s.top) / 2 if i and s.top - up < 60 else up + 12),
                min(s.bot + 40, (s.bot + dn) / 2 if dn - s.bot < 60 else dn - 12),
            )
            s.page = n + 1
            s.k = k
            s.boxed = [b for b in boxed if s.top - 60 < b[1] < s.top and all(o.top >= s.top or o.top < b[1] for o in ss)]
            s.voices = 1
            s.small = []
            s.glyphs = G
            s.textzone = (up + 8, dn - 8)
            read_staff(s, G, P, lambda t, s=s: notes.append((s.page, round(s.top), t)))
        for i, s in enumerate(ss):
            s.up = (
                ss[i - 1]
                if i
                and any(
                    not p.curves
                    and p.bbox[2] - p.bbox[0] < 5
                    and abs(p.bbox[0] - s.x0) < 5
                    and p.bbox[1] < ss[i - 1].bot + 3
                    and p.bbox[3] > s.top - 3
                    for p in P
                )
                else None
            )
            s.part = s.up.part + 1 if s.up else 0
            s.low = None
            if s.up:
                s.up.low = s
        staves += ss
        head.append((G, W, H, ss))
    # a system with fewer staves than the fullest: which voices are they
    groups = []
    for s in staves:
        if s.up is None:
            groups.append([s])
        else:
            groups[-1].append(s)
    full = max(groups, key=len, default=[])
    want = [s.clef for s in full]
    for g in groups:
        if len(g) == len(full):
            continue
        pick = max(
            itertools.combinations(range(len(full)), len(g)),
            key=lambda c: (sum(want[p] == s.clef for p, s in zip(c, g)), -(c[-1] - c[0]) if len(g) > 1 else 0, -c[0]),
        )
        for p, s in zip(pick, g):
            s.part = p
    return staves, notes, head


def place_small(sm, ev, L, fix):
    """small notes: how another verse is sung, from the big note they start beside, or just before the one that follows"""
    if not sm:
        return
    v = 3 if any(e.voice == 2 for e in ev) and any(e.voice != 2 for e in ev) else 2
    if v == 2 and any(e.voice == 2 for e in ev):
        for e in ev:
            e.voice = 1
    at = sorted((e for e in ev if e.on is not None), key=lambda e: e.x)
    on = None
    put = []
    for i, e in enumerate(sm):
        near = [
            o
            for o in at
            if -2.5 < e.x - o.x < 13
            or -9 < e.x - o.x <= -2.5
            and not o.rest
            and not any(-2.5 < e.x - q.x < 13 for q in at)
        ]
        if near and (on is None or near[-1].on >= on):
            on = near[-1].on
        elif not near:
            nx = next((o for o in at if o.x > e.x), None)
            pv = max((o.on for o in at if o.x < e.x), default=F(0))
            k = [o for o in sm[i:] if nx is None or o.x < nx.x - 2.5]
            t = (nx.on if nx else L) - sum((o.length() for o in k), F(0))
            if t >= max(pv, on or F(0)):
                on = t
        if on is None:
            fix.append("small notes left out")
            return
        e.on = on
        on += e.length()
        put.append(e)
    if on > L and put[-1].length() - (on - L) in (F(1, 4), F(1, 2), F(1)):
        n = put[-1].length() - (on - L)
        put[-1].base, put[-1].dots, on = n, 0, L
    if on > L:
        fix.append("small notes left out")
        return
    for e in put:
        e.voice = v
    ev += put
    fix.append("small notes for another verse")


REST = {
    F(4): (F(4), 0),
    F(3): (F(2), 1),
    F(2): (F(2), 0),
    F(3, 2): (F(1), 1),
    F(1): (F(1), 0),
    F(3, 4): (F(1, 2), 1),
    F(1, 2): (F(1, 2), 0),
    F(1, 4): (F(1, 4), 0),
}


def slip(b):
    """a bar the sheet itself prints too long or too short: put right when only one small change does it"""
    ev, L = b["ev"], b["L"]
    big = [e for e in ev if not e.small]
    was = b["len"]
    over = was - L
    if {e.voice for e in ev} == {1, 2} and not any(
        e.small or e.on is None for e in ev
    ):  # one head for two voices, its length printed for one of them only
        two = [
            (a, c)
            for a in ev
            for c in ev
            if a.voice == 1
            and c.voice == 2
            and not a.rest
            and not c.rest
            and abs(a.x - c.x) < 1.5
            and {h[0] for h in a.heads} == {h[0] for h in c.heads}
            and a.length() != c.length()
        ]
        V = {v: [e for e in ev if e.voice == v] for v in (1, 2)}
        T = {v: sum((e.length() for e in V[v]), F(0)) for v in V}
        if len(two) == 1 and sorted(T.values())[0] == L:
            a, c = two[0]
            a, c = (a, c) if T[2] != L else (c, a)
            v = c.voice
            if T[v] - c.length() + a.length() == L:
                c.base, c.dots, c.flags = a.base, a.dots, 0
                t = F(0)
                for e in V[v]:
                    e.on = t
                    t += e.length()
                b["fix"].append("printed with one length for two voices at one note: made the same")
                b.update(ok=True, len=L, slip=True)
        return
    if any(e.small for e in ev) or any(e.voice not in (1, None) or e.on is None or e.tri for e in ev) or not over:
        return
    say = lambda t: (
        b["fix"].append(f"printed with {float(was):.4g} beats, not {float(L):.4g}: {t}"),
        b.update(ok=True, len=L, slip=True),
    )

    def lay():
        t = F(0)
        for e in ev:
            e.on = t
            t += e.length()
        return t == L

    if all(e.rest for e in ev):
        e = ev[0]
        e.base = L
        e.dots = 0
        e.full = True
        e.on = F(0)
        b["ev"] = [e]
        say("one rest for the whole bar")
        return
    q = [
        (i, e)
        for i, e in enumerate(ev[1:], 1)
        if over == F(1, 4)
        and e.base == F(1, 2)
        and not e.dots
        and not e.rest
        and ev[i - 1].base == F(1, 2)
        and ev[i - 1].dots == 1
        and not ev[i - 1].rest
    ]
    if len(q) == 1 and (over == F(1, 4)):
        e = q[0][1]
        e.base = F(1, 4)
        e.flags = 2
        lay()
        say("the quaver after a dotted quaver written as a semiquaver")
        return
    q = [
        e
        for i, e in enumerate(ev[:-1])
        if over == F(-1, 4)
        and e.base == F(1, 2)
        and not e.dots
        and not e.rest
        and ev[i + 1].base == F(1, 4)
        and not ev[i + 1].dots
        and (i + 2 == len(ev) or ev[i + 2].base != F(1, 4))
        and e.on.denominator == 1
    ]
    if len(q) == 1:
        q[0].dots = 1
        lay()
        say("a dot added to the quaver before a semiquaver")
        return
    r = [e for e in ev if e.rest]
    if len(r) == 1 and (n := r[0].length() - over) in REST:
        r[0].base, r[0].dots = REST[n]
        r[0].full = False
        lay()
        say("the rest made " + ("shorter" if over > 0 else "longer"))
        return
    if len(r) == 1 and r[0].length() == over:
        ev.remove(r[0])
        lay()
        if r[0].full:  # the other voice's silence: nothing is wrong
            b.update(ok=True, len=L)
        else:
            say("the rest left out")
        return
    d = [e for e in ev if e.dots == 1 and e.base / 2 == over]
    if len(d) == 1:
        d[0].dots = 0
        lay()
        say("a dot left out")
        return


def halves(out):
    """two bars with no line between them on the sheet"""
    new = []
    for b in out:
        L = b["L"]
        ev = b["ev"]
        end = max((e.on + e.length() for e in ev if e.on is not None), default=F(0))
        ok = (
            not b["ok"]
            and end == 2 * L
            and all(e.on is not None for e in ev)
            and not any(e.on < L < e.on + e.length() for e in ev)
            and any(e.on == L for e in ev)
            and not any(e.full or e.small for e in ev)
        )
        if ok:
            t = {v: sum((e.length() for e in ev if (e.voice or v) == v), F(0)) for v in {e.voice or 1 for e in ev}}
            ok = t[max(t, key=t.get)] == 2 * L and all(v in (L, 2 * L) for v in t.values())
        if not ok:
            new.append(b)
            continue
        A = [e for e in ev if e.on < L]
        B = [e for e in ev if e.on >= L]
        x = min(e.x for e in B) - 3
        for e in B:
            e.on -= L
        new += [
            dict(
                b,
                ev=A,
                x1=x,
                len=L,
                ok=True,
                right="thin",
                fix=[*b["fix"], "printed with no bar line after it: cut into two bars"],
            ),
            dict(b, ev=B, x0=x, len=L, ok=True, left=None, new=None, fix=[]),
        ]
    return new


def bars_of(staves):
    """cuts the staves into bars and solves each"""
    T = None
    out = []
    key = None
    pend = None
    for st in staves:
        prev = st.x0
        edges = [b for b in st.bars]
        if not edges or edges[-1][1] < st.x1 - 5:
            edges = edges + [(st.x1, st.x1, "thin")]
        start = None
        for b0, b1, kind in edges:
            ev = [e for e in st.ev if prev - 1 <= e.x < b0 - 1]
            tm = [t for t in st.times if prev - 9 <= t[0] < b0 - 9]
            if (
                not ev
                and b0 - prev > 45
                and any(chord_font(g) and prev - 5 < g.x < b0 - 5 and st.top - 52 < g.y < st.top for g in st.glyphs)
            ):  # left empty under its chords: nothing is sung
                ev = [Ev(max([prev + 5] + [t[0] + 15 for t in tm]), st.top, F(4), True)]
                ev[0].full = True
            if not ev and not any(prev - 1 <= e.x < b0 - 1 for e in st.small):
                if kind in ("forward", "both"):
                    start = kind
                if out and kind in ("backward", "final", "double") and b0 - st.x0 < 60:
                    pass
                prev = b1
                if tm:
                    pend = tm[0][1:] if tm[0][1:] != T else pend
                    T = tm[0][1:]  # printed at the end of a line, for the next bar
                continue
            new = pend
            pend = None
            if tm and tm[-1][1:] != T:
                T = new = tm[-1][1:]
            L = F(T[0] * 4, T[1]) if T else F(4)
            tris = [t for t in st.tri if prev < t[0] < b0 and (t[2] in (3, 5, 6) or T and T[1] == 8)]
            sm = [e for e in st.small if prev - 1 <= e.x < b0 - 1]
            big = ev
            keep = [(e, e.base, e.dots, e.tri, e.full) for e in big]
            fix = []
            got, ok = (
                solve(ev, L, tris, fix) if ev and not (sm and all(e.rest and not e.full for e in ev)) else (F(0), False)
            )
            if sm and not ok:  # small notes that the bar needs: an introduction, an echo
                for e, *v in keep:
                    e.base, e.dots, e.tri, e.full = v
                for e in sm:
                    e.voice = 1
                    e.small = False
                f2 = []
                al = sorted(big + sm, key=lambda e: e.x)
                g2, o2 = solve(al, L, tris, f2)
                if o2 or not any(e.heads for e in big) or 0 < abs(L - g2) < abs(L - got):
                    ev, got, ok, fix, sm = al, g2, o2, f2, []
                else:
                    for e, *v in keep:
                        e.base, e.dots, e.tri, e.full = v
                    for e in sm:
                        e.voice = 2
                        e.small = True
                    fix = []
                    got, ok = solve(ev, L, tris, fix)
            place_small(sm, ev, L, fix)
            out.append(
                dict(
                    st=st,
                    ev=ev,
                    x0=prev,
                    x1=b0,
                    T=T or (4, 4),
                    new=new,
                    len=got,
                    ok=ok,
                    L=L,
                    fix=fix,
                    left="forward" if start else None,
                    right=kind,
                )
            )
            if key is None and not st.key is None:
                pass
            start = kind if kind in ("forward", "both") else None
            prev = b1
    out = halves(out)
    # short bars that make a whole one with the next, or that start and end the song (pickups), are right
    for i, b in enumerate(out):
        b["short"] = False
        if b["ok"]:
            continue
        if b["len"] < b["L"] and all(e.on is not None for e in b["ev"]):
            nx = out[i + 1] if i + 1 < len(out) else None
            pv = out[i - 1] if i else None
            special = lambda k: k in ("backward", "both", "forward", "double", "final")
            if i == 0 or nx is None:
                b["short"] = True
            elif special(b["right"]) or b["left"] or (pv and special(pv["right"])):
                b["short"] = True
            elif not nx["ok"] and nx["len"] + b["len"] == b["L"]:
                b["short"] = True
            elif pv and pv.get("short") and pv["len"] + b["len"] == b["L"]:
                b["short"] = True
    for b in out:
        if not b["ok"] and not b["short"]:
            slip(b)
    return out
