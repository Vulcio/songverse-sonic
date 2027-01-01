"""Ties, words, chords and repeats on the notes, then MusicXML."""

import re, statistics, unicodedata
from xml.sax.saxutils import escape
from score import *

ROOTS = {"Do": "C", "Ré": "D", "Re": "D", "Mi": "E", "Fa": "F", "Sol": "G", "La": "A", "Si": "B"}
FRENCH = re.compile(
    r"(Do|R[ée]|Mi|Fa|Sol|La|Si)\s*([#b♯♭]?)\s*((?:maj|Maj|min|m(?!i)|M(?!i)|sus|dim|aug|add|[°ø+]|\(?b\s?\d+\)?|\(?#\s?\d+\)?|\d(?!\s?[èe])|\s(?=(?:sus|maj|Maj|dim|aug|add|[b#]\s?\d|\d(?!\s?[èe])|m\b)))*)\s*(?:/\s*(Do|R[ée]|Mi|Fa|Sol|La|Si)\s*(x(?![a-zé])|[#b♯♭]?))?"
)
ENGLISH = {c: c for c in "ABCDEFG"}
CH_ENGLISH = re.compile(
    r"([A-G])\s*([#b♯♭]?)\s*((?:maj|Maj|min|m(?!i)|M|sus|dim|aug|add|[°ø+]|\(?[b#♭♯]\d+\)?|\(|\)|\d|\s(?=[(\d]|maj|add|sus|dim|°))*)\s*(?:/\s*([A-G])\s*([#b♯♭]?))?"
)
SHARPISH = {"sharp": "#", "flat": "b"}


def text_rows(G, y0, y1, sizes, tol):
    g = sorted((g for g in G if not g.sig and y0 < g.y < y1 and sizes(g)), key=lambda g: g.y)
    rows = []
    for x in g:
        if rows and x.y - rows[-1][-1].y <= tol and x.y - rows[-1][0].y < tol * 2.2:
            rows[-1].append(x)
        else:
            rows.append([x])
    return [sorted(r, key=lambda g: g.x) for r in rows]


def after_the_end(staves):
    """the staves after the song's last bar line, when they only show how its chords are played"""
    for i, st in enumerate(staves):
        if st.bars and st.bars[-1][2] == "final" and i + 1 < len(staves):
            rest = [e for s in staves[i + 1 :] for e in s.ev if not e.rest]
            if rest and sum(len(e.heads) > 2 for e in rest) > 0.8 * len(rest):
                return staves[i + 1 :]
    return []


def link(staves, bars):
    """ties and slurs: a curve from one note to the next"""
    flat = [(b, e) for b in bars for e in b["ev"]]
    for v in (1, 2):
        N = [(b, e) for b, e in flat if not e.rest and (e.voice == v or (e.voice == 0))]
        for i, (b, e) in enumerate(N):
            st = b["st"]
            w = 7
            nxt = N[i + 1] if i + 1 < len(N) else None
            if not nxt:
                continue
            nb, ne = nxt
            for c in st.curves:
                if not (e.x - 2 <= c[0] <= e.x + 13):
                    continue
                if min(abs(c[k] - h[1]) for h in e.heads for k in (1, 3)) > 16:
                    continue
                if nb["st"] is st:
                    if ne.x - 4 <= c[2] <= ne.x + 9:
                        pass
                    else:
                        continue
                elif c[2] < st.x1 - 16:
                    continue
                same = {h[0] for h in e.heads} & {h[0] for h in ne.heads}
                if same:
                    e.tie = (ne, same)
                    break
                if ne.voice == e.voice or True:
                    e.slur = e.slur or ne
            else:
                # a tie drawn only at the start of the next line
                if nb["st"] is not st and any(
                    c[0] < ne.x - 1
                    and ne.x - 3 < c[2] < ne.x + 8
                    and c[0] < nb["st"].x0 + 60
                    and min(abs(c[k] - h[1]) for h in ne.heads for k in (1, 3)) < 16
                    for c in nb["st"].curves
                ):
                    same = {h[0] for h in e.heads} & {h[0] for h in ne.heads}
                    if same:
                        e.tie = (ne, same)
        # longer slurs
        for st in staves:
            for c in st.curves:
                L = [e for b, e in N if b["st"] is st and e.x - 2 <= c[0] <= e.x + 13]
                R = [e for b, e in N if b["st"] is st and e.x - 4 <= c[2] <= e.x + 9]
                if L and R and R[0].x > L[-1].x and not L[-1].tie and not L[-1].slur:
                    L[-1].slur = R[0]


def piano(staves, bars):
    """a lower staff in the F clef with a note under less than half of the melody's isn't sung: a piano's left hand"""
    notes = collections.defaultdict(list)
    for b in bars:
        notes[id(b["st"])] += [e.x for e in b["ev"] if not e.rest]
    both = [(notes[id(st)], notes[id(st.low)]) for st in staves if st.low and st.low.clef == "F"]
    high = sum(len({round(x) for x in a}) for a, _ in both)
    return high > 40 and sum(any(abs(x - y) < 5 for y in b) for a, b in both for x in {round(x) for x in a}) < high / 2


def words(st, bars, sizeL, warn):
    y0, y1 = st.bot + 3, st.textzone[1] + 4
    G = [g for g in st.glyphs if "Helv" not in g.font and "WP" not in g.font]
    if any(MUSESCORE.match(g.font) for g in G):  # neither the staff's name before it, nor "cresc." among upright words
        G = [g for g in G if g.x > st.x0 - 6]
        row = [g for g in G if y0 < g.y < y1 and abs(g.size - sizeL) < 1.1]
        if sum("Italic" in g.font for g in row) < len(row) / 2:
            G = [g for g in G if "Italic" not in g.font]
    rows = text_rows(G, y0, y1, lambda g: abs(g.size - sizeL) < 1.1, 2.6)
    st.rows = 0
    tied = {id(e.tie[0]) for b in bars for e in b["ev"] if e.tie}
    notes = [e for b in bars if b["st"] is st for e in b["ev"] if not e.rest]
    main = {}
    for e in notes:
        k = round(e.on or 0, 3), round(e.x / 4)
        main.setdefault(round(e.x), e) if e.voice != 2 or not any(
            o is not e and abs(o.x - e.x) < 4 and o.voice != 2 for o in notes
        ) else None
    line = sorted((e for e in main.values()), key=lambda e: e.x)
    sing = [e for e in line if id(e) not in tied and not e.small]
    small = [e for e in notes if e.small]
    own = list(sing)
    lown = []
    if st.low and not st.played and not st.apart:  # words printed between two staves belong to whichever sings
        lown = sorted((e for b in bars if b["st"] is st.low for e in b["ev"] if not e.rest), key=lambda e: e.x)
        sing = sorted(
            sing + [e for e in lown if id(e) not in tied and not any(abs(o.x - e.x) < 5 for o in line)],
            key=lambda e: e.x,
        )
    out = []
    vn = 0
    under = [g for g in G if g.ch == "_" and y0 < g.y < y1 + 3 and abs(g.size - sizeL) < 1.5]
    rows = text_rows([g for g in G if g.ch != "_"], y0, y1, lambda g: abs(g.size - sizeL) < 1.1, 2.6)
    for g in under:
        c = [r for r in rows if abs(statistics.median(o.y for o in r) - g.y) < 6]
        if c:
            r = min(c, key=lambda r: abs(statistics.median(o.y for o in r) - g.y))
            r.append(g)
            r.sort(key=lambda o: o.x)
    rows = [r for r in rows if re.search(r"\w", "".join(g.ch for g in r).replace("_", ""))]
    ry = [statistics.median(g.y for g in r if g.ch != "_") for r in rows]
    shared = set()
    for i in range(1, len(rows) - 1):
        if ry[i] - ry[i - 1] < 11 and ry[i + 1] - ry[i] < 11:
            shared.add(i)
    if len(rows) == 2 and ry[1] - ry[0] < 9:
        shared.add(1)
    for i in shared:
        rows[i - 1] = sorted(rows[i - 1] + rows[i], key=lambda g: g.x)
    rows = [r for i, r in enumerate(rows) if i not in shared]
    for r in rows:
        toks = []
        r = [
            g for i, g in enumerate(r) if not any(o.ch == g.ch and abs(o.x - g.x) < 0.7 for o in r[max(0, i - 4) : i])
        ]  # printed twice to look bold
        for g in r:
            ch = g.ch
            if not ch.strip():
                toks.append(None)
                continue
            if toks and toks[-1] and g.x - toks[-1][2] < 1.3 and (ch == "_") == (toks[-1][0][-1] == "_"):
                toks[-1] = (toks[-1][0] + ch, toks[-1][1], max(g.x1, toks[-1][2]))
            else:
                toks.append((ch, g.x, g.x1))
        toks = [t for t in toks if t]
        if not toks or not any(re.search(r"\w", t[0].replace("_", "")) for t in toks):
            continue
        k = next(
            (
                i
                for i, t in enumerate(toks)
                if re.fullmatch(r"D\.\s*[SC]\.?|D\.", t[0])
                and re.fullmatch(
                    r"(D\.|S\.?|C\.?|al|Fine|FINE|Coda|CODA|D\.[SC]\.?|\W|\s)*", " ".join(q[0] for q in toks[i:])
                )
            ),
            None,
        )
        if k is not None:
            toks = toks[:k]
        if not toks:
            continue
        w_ = [t[0] for t in toks]  # the next line's chords, or a name at the foot of the page
        if (
            all(re.fullmatch(r"m?", re.sub(r"[\W\d_]", "", FRENCH.sub("", t))) for t in w_)
            and any(t not in ("La", "Si", "Mi") for t in w_)
            or [t.lower() for t in w_] == ["inconnu"]
        ):
            continue
        if "©" in "".join(t[0] for t in toks) or re.search(r"www\.|/LTC", "".join(t[0] for t in toks)):
            break
        vn += 1
        num = None
        syl = []
        dash = False
        lead = ""
        for t, a, b in toks:
            if not syl and re.fullmatch(r"Couplet|Refrain|Pont|\d\+\d|\(\d\)", t):
                continue
            t = re.sub(r"^\(\d\)(?=\w)", "", t) or t
            if not re.search(r"[\w\-–\u00ad]", t):  # a quotation mark or a full stop on its own
                if syl and (t[0] in "!?:;.,)»”" or a - syl[-1]["b"] < 3 or (a, b) == toks[-1][1:]):
                    syl[-1]["t"] += ("" if t[0] in ".,)" else " ") * (t[0] in "!?:;»") + t
                    syl[-1]["b"] = b
                else:
                    lead = t
                continue
            if not syl and re.fullmatch(r"(\d\s*[.,]?\s*)+[.,]", t):
                num = num or int(t[0])
                continue
            m_ = re.match(r"^(\d)\s*[.,]\s*(?:\d\s*[.,]\s*)*" if not syl else r"^(\d)\s*\.\s*", t)
            if m_ and (not syl or len(t) == len(m_.group(0)) or True):
                num = num or int(m_.group(1))
                k = len(m_.group(0))
                a += (b - a) * k / len(t)
                t = t[k:]
                if not t:
                    continue
            if set(t) <= {"_"}:
                if syl:
                    syl[-1]["ext"] = True
                continue
            if re.fullmatch(r"[-–\u00ad]+", t):
                if syl:
                    syl[-1]["go"] = True
                else:
                    dash = True
                continue
            pre = re.match(r"^[-–\u00ad]+", t)
            post = re.search(r"(?<=\w)[-–\u00ad]+$", t)
            if pre:
                if syl:
                    syl[-1]["go"] = True
                else:
                    dash = True
                a += (b - a) * len(pre.group(0)) / len(t)
                t = t[len(pre.group(0)) :]
            if post and t:
                b -= (b - a) * len(post.group(0)) / len(t)
                t = t[: -len(post.group(0))]
            if not t:
                continue
            t = lead + t
            lead = ""
            bits = re.split(r"(?<=\w)-(?=\w)", t)
            u = (b - a) / max(1, len(t))
            q = a
            for k, z in enumerate(bits):
                syl.append(
                    dict(
                        t=z,
                        a=q,
                        b=q + u * len(z),
                        go=bool(post) or k < len(bits) - 1,
                        ext=False,
                        inline=k < len(bits) - 1,
                    )
                )
                q += u * (len(z) + 1)
        out.append((num or vn, syl, dash, num is not None))
    nums = [o[0] for o in out]
    if len(set(nums)) < len(nums):
        out = [(i + 1, *o[1:]) for i, o in enumerate(out)]
    lost = 0
    again = {}
    for n, syl, dash, _ in out:
        # each syllable to a note, in order: the cheapest pairing
        A = syl
        N = sing
        INF = 1e9
        if small:
            free = [
                e
                for e in small
                if not any(
                    abs(o.x - e.x) < 11 and (n == 1 or o.x <= e.x) for o in (notes if n == 1 else line) if not o.small
                )
            ]
            hit = [
                e
                for e in free
                if any(abs((s["a"] + s["b"]) / 2 - e.x - 3) < 9 for s in A)
                and not any(
                    abs((s["a"] + s["b"]) / 2 - o.x - 3.4) < abs((s["a"] + s["b"]) / 2 - e.x - 3)
                    for s in A
                    if abs((s["a"] + s["b"]) / 2 - e.x - 3) < 9
                    for o in sing
                )
            ]
            N = sorted(sing + hit, key=lambda e: e.x)
        first = min(
            (e for e in own + small + [e for e in line if id(e) in tied] if not e.small),
            key=lambda e: e.x,
            default=None,
        )
        if (
            first is not None
            and id(first) in tied
            and first not in N
            and any(min(abs((s["a"] + s["b"]) / 2 - first.x - 3.4), abs(s["a"] - first.x)) < 9 for s in A[:2])
        ):
            N = sorted(N + [first], key=lambda e: e.x)
            again.setdefault(id(first), (first, set()))[1].add(n)  # a syllable of its own on a tied note
        if not A:
            continue
        if not notes and not lown:
            warn("words printed where nothing is sung, left out: " + " ".join(s["t"] for s in A)[:40])
            continue
        if not N:
            lost += len(A)
            continue
        D = [[0] * (len(N) + 1)] + [[INF] * (len(N) + 1) for _ in A]
        B = {}
        for i, s in enumerate(A, 1):
            for j in range(1, len(N) + 1):
                d = abs((s["a"] + s["b"]) / 2 - (N[j - 1].x + 3.4))
                d = min(d, max(0, abs(s["a"] - N[j - 1].x) + 1.5))
                opt = [(D[i][j - 1], "n"), (D[i - 1][j - 1] + d * d / 20, "m"), (D[i - 1][j] + 45, "x")]
                D[i][j], B[i, j] = min(opt)
            D[i][0] = D[i - 1][0] + 45
            B[i, 0] = "x"
        i, j = len(A), len(N)
        while i:
            k = B[i, j]
            if k == "n":
                j -= 1
            elif k == "m":
                A[i - 1]["e"] = N[j - 1]
                i -= 1
                j -= 1
            else:
                i -= 1
        prev = None
        k = next((i for i, s in enumerate(A) if "e" in s), len(A))
        if k > 2:
            warn("spoken words printed over the rests, left out: " + " ".join(s["t"] for s in A[:k])[:60])
            A = A[k:]
        for i, s in enumerate(A):
            if "e" not in s:
                if prev and not prev["go"]:
                    prev["t"] += " " + s["t"]
                    prev["go"] = s["go"]
                    prev["e"].words[n] = prev
                    continue
                elif prev:
                    prev["t"] += (
                        "-"
                        if prev.get("inline")
                        or re.fullmatch(r"(je|moi|toi|nous|vous|là|il|ils|elles?|leur)[.,;:!?]*", s["t"])
                        else ""
                    ) + s["t"]
                    prev["go"] = s["go"]
                    prev["inline"] = s.get("inline")
                    continue
                nx = next((o for o in A[i + 1 :] if "e" in o), None)
                if nx:  # before the first note: sung with it
                    nx["t"] = s["t"] + ("" if s["go"] else " ") + nx["t"]
                    if nx["a"] - s["b"] < 5:
                        continue
                lost += 1
                continue
            s["cont"] = dash if i == 0 else A[i - 1]["go"]
            s["e"].words[n] = s
            prev = s
    for e, V in again.values():
        if all(
            n in e.words for n, *_ in out if n in V or any(n in o.words for o in own)
        ):  # every verse sings it again: a slur, not a tie
            for b in bars:
                for o in b["ev"]:
                    if o.tie and o.tie[0] is e:
                        o.tie = None
                        o.slur = o.slur or e
    if lown:
        ow = any(
            re.search(r"\w\w", "".join(g.ch for g in r))
            for r in text_rows(G, st.low.bot + 3, st.low.textzone[1] + 4, lambda g: abs(g.size - sizeL) < 1.1, 2.6)
        )
        apart = []
        for b in bars:
            if b["st"] is not st or ow:
                continue
            A = {e.on: e for e in b["ev"] if not e.rest}
            B = [e for c in bars if c["st"] is st.low and abs(c["x0"] - b["x0"]) < 5 for e in c["ev"] if not e.rest]
            on_ = {e.on for e in B}
            if (
                A and B and set(A) != on_ and (on_ - set(A) or any(n > 1 for e in b["ev"] for n in e.words))
            ):  # the two staves sing different rhythms: the lower row is the lower staff's
                apart += [id(e) for e in A.values()]
                for e in A.values():
                    for n in [
                        n
                        for n in e.words
                        if n > 1 and all(any(abs(o.x - q.x) < 12 for o in B) for q in A.values() if n in q.words)
                    ]:
                        o = min(B, key=lambda o: abs(o.x - e.x))
                        if abs(o.x - e.x) < 12:
                            o.words[n] = e.words.pop(n)
        for e in own if not ow else []:
            if id(e) in apart:
                continue
            for o in lown:
                if abs(o.x - e.x) < 5 and id(o) not in tied and not o.words:
                    o.words = dict(e.words)
                    break
    if lost:
        warn(f"{lost} syllable(s) without a note")
    st.rows = [o[0] for o in out]


def chords(st, bars, sizeC, warn, english=False):
    lim = min([st.top - 2] + [h[1] for b in bars if b["st"] is st for e in b["ev"] for h in e.heads if h[1] < st.top])
    ys = max(st.textzone[0] + 2, st.top - 52)
    G = [
        g
        for g in st.glyphs
        if (not g.sig and ys < g.y < st.top - 1.5 and "Helv" not in g.font and 0.45 * sizeC < g.size < sizeC * 1.25)
        and (not english or chord_font(g))
    ]
    CH, ROOT, first = (CH_ENGLISH, ENGLISH, "ABCDEFG") if english else (FRENCH, ROOTS, "DRMFSL")
    # the line the names sit on
    big = [g for g in G if g.ch and g.ch in first and abs(g.size - sizeC) < 1]
    if not big:
        st.names = []
        return []

    def worth(y):
        r = sorted((g for g in G if abs(g.y - y) < 1.6 and abs(g.size - sizeC) < 1 and g.ch.strip()), key=lambda g: g.x)
        s = "".join(("|" if i and g.x - r[i - 1].x1 > 7 else "") + g.ch for i, g in enumerate(r))
        # names standing alone make it their line, whatever is printed beside them: "D.S. al Fine", an ending's number
        alone = sum(len(t) for t in re.split(r"(?:\d[.,])+|\|", s) if CH.fullmatch(t))
        return alone or 2 * sum(m_.end() - m_.start() for m_ in CH.finditer(s)) - len(s), y

    good, base = max(worth(round(g.y)) for g in big)
    if good <= 0:
        st.names = []
        return []
    line = [g for g in G if base - 9 < g.y < base + 5]
    names = [g for g in big if abs(g.y - base) < 6]
    acc = [
        g._replace(ch=SHARPISH[g.sig])
        for g in st.glyphs
        if g.sig in SHARPISH
        and base - 16 < g.y < base + 9
        and any(-1.5 < g.x - o.x1 < 5 for o in line)
        and not any(
            0 < h[2] - g.x < 13 and abs(h[1] - g.y) < 3 for b in bars if b["st"] is st for e in b["ev"] for h in e.heads
        )
    ]
    allg = sorted([g for g in line if g.ch.strip()] + acc, key=lambda g: (g.x, g.x1))
    s = ""
    pos = []
    for i, g in enumerate(allg):
        gap = g.x - max([o.x1 for o in allg[:i]][-3:], default=g.x)
        if gap > 7:
            s += " | "
            pos += [None] * 3
        elif gap > 1.6:
            s += " "
            pos.append(None)
        s += g.ch
        pos += [g] * len(g.ch)
    s = re.sub(
        r"(?:R[#b]?e[#b]?f[#b]?r[#b]?a[#b]?i[#b]?n|Couplet|Pont|Final|Fine|Coda|Intro\w*)(?:\s?\d)?",
        lambda m_: "|" * len(m_[0]),
        s,
    )
    out = []
    rest = s
    for m_ in CH.finditer(s):
        if re.match(r"[a-zéè]{2}", s[m_.end() :]) and s[m_.end() - 1] != " ":  # a word that starts as a name does: "Répéter"
            continue
        g = pos[m_.start()]
        q = re.sub(r"[\s()]", "", m_.group(3) or "")
        out.append(
            dict(
                x=g.x,
                root=ROOT[m_.group(1)],
                acc={"♯": "#", "♭": "b"}.get(m_.group(2), m_.group(2)),
                q=q,
                bass=ROOT.get(m_.group(4)),
                bacc={"♯": "#", "♭": "b"}.get(m_.group(5), m_.group(5) or ""),
                text=m_.group(0).strip(),
            )
        )
        rest = rest.replace(m_.group(0), " ", 1)
    st.over = rest
    # onto the beat: a chord starts over its note, or between two
    ev = []
    for b in bars:
        if b["st"] is not st:
            continue
        E = sorted((e for e in b["ev"] if e.on is not None), key=lambda e: e.x)
        b["chords"] = []
        for c in out:
            if not (b["x0"] - 5 <= c["x"] < b["x1"] - 4) or "b" in c:
                continue
            c["b"] = b
            fulls = [e for e in E if e.full]
            if fulls or not E:
                r = max(0, min(0.99, (c["x"] - b["x0"]) / (b["x1"] - b["x0"])))
                same = sorted(o["x"] for o in out if b["x0"] - 5 <= o["x"] < b["x1"] - 4)
                k = same.index(c["x"])
                on = b["L"] * k / max(1, len(same))
                on = F(int(on))
            else:
                near = min(E, key=lambda e: abs(e.x + 1 - c["x"]))
                if abs(near.x + 1 - c["x"]) < 7.5 or c["x"] < E[0].x:
                    on = near.on if c["x"] >= E[0].x - 1 else E[0].on
                else:
                    a = [e for e in E if e.x <= c["x"]][-1]
                    z = next((e for e in E if e.x > c["x"] and e.on > a.on), None)
                    zx, zo = (z.x, z.on) if z else (b["x1"], b["len"])
                    on = a.on + (zo - a.on) * F(int(100 * (c["x"] - a.x) / max(1, zx - a.x)), 100)
                    on = F(round(on * 2), 2) if (zo - a.on) < 2 else F(round(on))
                    on = min(max(on, a.on), max(a.on, b["len"] - F(1, 2)))
            c["on"] = on
            b["chords"].append(c)
    st.names = out
    lost = [c["text"] for c in out if "b" not in c]
    if lost:
        warn("chord(s) outside a bar: " + " ".join(lost))
    return out


TIMES = r"(?:(?:\d(?:[eè]?[rm]?[eè](?:re|me)?)?|[Dd]erni[eè]re) ?:? ?fois ?:? ?)?"
DIR = re.compile(
    TIMES
    + r"(?:D\. ?[Ss]\b\.?|D\. ?C\b\.?|\bD[SC]\b)(?: ?al (?:[Ff]ine?|[Cc]oda|CODA))?(?: al\b| à la\b)?|"
    + TIMES
    + r"\b(?:[Aa]l|[Tt]o|à la) ?(?:[Cc]oda?|CODA|[Ss]egno|S)\b|"
    + TIMES
    + r"(?<=fois )(?:al|à la)(?= |$)|\b(?:Coda|CODA)\b|\bFine?\b|\bFINE?\b"
)
TO = re.compile(r"^(?!D\.? ?[SC]).*\b(al|to|à la)( coda)?$", re.I)


def marks(staves, bars, sizeC):
    open_ = False
    for st in staves:
        B = [b for b in bars if b["st"] is st]
        T = "".join(
            g.ch
            for g in sorted(
                (g for g in st.glyphs if not g.sig and st.top - 48 < g.y < st.top - 1),
                key=lambda g: (round(g.y / 4), g.x),
            )
        )
        G = sorted(
            (
                g
                for g in st.glyphs
                if not g.sig and max(st.textzone[0], st.top - 52) < g.y < st.top - 1.5 and g.ch.strip()
            ),
            key=lambda g: g.x,
        )
        said = []
        for rowy in sorted({round(g.y) for g in G}):
            r = [g for g in G if abs(g.y - rowy) <= 1.6]
            s = ""
            at = []
            for i, g in enumerate(r):
                if i and g.x - r[i - 1].x1 > 1.4:
                    s += " "
                    at.append(g)
                s += g.ch
                at += [g] * len(g.ch)
            if st is staves[0] and re.search(r"\b[A-Z]\. ?[A-Z]\.,|[A-Z]\. ?et\b|\bet [A-Z]\.", s):
                continue  # who wrote it: D.C. et I.P.
            if s.endswith("D.") and r[-1].x1 > B[-1]["x1"] - 6:
                s += "S." if any(o.segno for o in staves) else "C."  # cut by the edge of the page
                at += [r[-1]] * 2
            for m_ in DIR.finditer(s):
                g, e = at[m_.start()], at[m_.end() - 1]
                t = re.sub(
                    r"\b[Cc]od$", "Coda", re.sub(r"\bal S$", "al Segno", re.sub(r"\s+", " ", m_.group(0)).strip())
                )  # cut short on a sheet
                if any(abs(o[0] - g.x) < 3 and abs(o[2] - g.y) < 3 for o in said):
                    continue
                if t == "Fin" and g.x < B[0]["x0"] + 12:
                    continue  # the name of the last part, not where to stop
                said.append([g.x, e.x1, g.y, t])
        put = lambda k, x: (
            ([b for b in B if b["x0"] <= x] or B[:1])[-1].setdefault("dirs", {}).setdefault(k, x) if B else None
        )
        C = sorted(st.coda)
        for x, y in [
            c for i, c in enumerate(C) if not i or c[0] - C[i - 1][0] > 18
        ]:  # two signs side by side: the second coda's
            near = [
                o
                for o in said
                if not re.search(r"fine?$|segno", o[3], re.I)
                and (
                    abs(o[2] - y) < 16
                    and x > (o[0] if TO.search(o[3]) or o[3] in ("Coda", "CODA") else o[1] - 3)
                    and x - o[1] < 40
                    or abs(o[2] - y) < 16
                    and 0 < o[0] - x < 26
                    and TO.search(o[3])
                )
            ]
            o = min(near, key=lambda o: min(abs(x - o[1]), abs(o[0] - x)), default=None)
            b = next((b for b in B if x < b["x1"] - 4), None)
            starts = b and (x < B[0]["x0"] + 60 or B.index(b) and x < b["x0"] + 14 and B[B.index(b) - 1]["right"])
            own = [c for p, c in zip(B, B[1:]) if p["right"] and abs(x - c["x0"]) < 16]
            if o and own and re.match(r"D\.? ?[SC]", o[3]) and not re.search(r" (al|à la)$", o[3]):
                own[0].setdefault("dirs", {})["coda"] = x  # past the bar that sends back: the coda's own
                continue
            if o and len(o) > 4:  # its sign is found already: this one is the coda's own
                if starts:
                    b.setdefault("dirs", {})["coda"] = x
                continue
            if o:
                o.append(x)
            if o and o[3] in ("Coda", "CODA"):
                continue
            if o and re.match(r"D\.? ?[SCsc]", o[3]):
                if not re.search("coda", o[3], re.I):
                    o[3] = re.sub(r" (al|à la)$", "", o[3]) + " al Coda"
                continue
            if o and TO.search(o[3]):
                if not re.search("coda", o[3], re.I):
                    o[3] = re.sub(r" à la$", " al", o[3]) + " Coda"
                continue
            if starts:
                b.setdefault("dirs", {})["coda"] = x
            else:
                put("al Coda", x - 8)
        for x, x1, y, t, *sign in said:
            if t in ("Coda", "CODA"):
                put("coda", x + 20)
            elif not re.search(r"(al|à la)$", t):
                put(t, sign[0] - 8 if sign and TO.search(t) else x if len(t) < 6 else x1 - 6)
        for x in st.segno:
            b = [b for b in B if x < b["x1"] - 4]
            if b:
                b[0].setdefault("dirs", {})["segno"] = x
        # endings
        hooks = []
        now = False
        for h in sorted(st.hooks):
            if not any(abs(h[0] - o[0]) < 4 for o in hooks) and not any(
                o[0] <= h[0] and h[2] <= o[2] + 2 for o in hooks
            ):
                hooks.append(h)
        for k, h in enumerate(hooks):
            near = [g for g in G if h[0] - 5 < g.x < h[0] + 60 and h[1] - 3 < g.y < min(h[1] + 24, max(h[1] + 22, st.top - 5))]
            within = [g for g in near if g.x < h[2]]  # not the number of the ending beside it
            nums = label(within, h[0]) or label([g for g in within if g.x > h[0]], h[0]) or worded(near)
            if not nums:  # printed over the chord's name
                nums = label([g for g in within if g.x < h[0] + 22 and g.ch in "123456789.,-"], h[0])
            if not nums and len(hooks) > k + 1:  # the first's bracket drawn only from its middle on: its number is further left
                two = hooks[k + 1]
                y = [g.y for g in G if g.ch == "2" and two[0] - 5 < g.x < two[0] + 14 and two[1] < g.y < two[1] + 22]
                one = [g for g in G if y and g.ch in "1." and abs(g.y - y[0]) < 3 and g.x < h[0]]
                if len(one) == 2 and label(one, one[0].x) == [1] and not any(one[0].x < b["x0"] < h[0] for b in B[1:]):
                    nums, h = [1], (one[0].x - 4, *h[1:])
            inb = [
                b
                for b in B
                if min(b["x1"], h[2]) - max(b["x0"], h[0]) > 0.4 * (b["x1"] - b["x0"])
                or (h[0] < b["x0"] + 12 and h[2] > b["x0"] + 15)
            ]
            if nums and not inb:
                inb = [b for b in B if b["x0"] - 5 <= h[0] < b["x1"] - 8][:1]
            first = min((e.x for e in B[0]["ev"] if not e.full), default=1e9) if B else 0
            goes = (
                open_ and not nums and B and h[0] < min(first, B[0]["x0"] + 60) - 2
            )  # the bracket of the line before goes on
            if (
                not nums and now is not False and abs(h[1] - now[1]) < 3 and h[0] < now[2] + 1.5 and inb
            ):  # one bracket drawn in two pieces
                for b in B:
                    b.pop("end-stop", 0) if b is now[3] else 0
                inb[-1]["end-stop"] = True
                now = (h[0], h[1], h[2], inb[-1])
                continue
            if not inb or not (nums or goes):
                continue  # a beam or a triplet's bracket, not an ending
            if nums:
                inb[0]["end-start"] = nums
            else:
                inb[0]["end-more"] = True
            inb[-1]["end-stop"] = True
            now = (h[0], h[1], h[2], inb[-1])
        open_ = now is not False and now[2] > B[-1]["x1"] - 12


def unread(staves):
    """whether the sheet has a "Fine" somewhere, and a music sign over a staff that isn't known: what a jump misses may be there"""
    fine = odd = False
    for st in staves:
        G = sorted((g for g in st.glyphs if not g.sig and g.ch.strip()), key=lambda g: g.x)
        for y in {round(g.y) for g in G}:
            s = "".join(g.ch for g in G if abs(g.y - y) <= 1.6)
            fine = fine or bool(re.search(r"(?<!al)(?<!sus)fine?(?![a-zà-ÿ])", s, re.I))
        odd = odd or any(
            st.top - 60 < g.y < st.top
            and (re.match("Maestro|Petrucci|Leipzig|Opus", g.font) or "\ue000" <= g.ch[0] <= "\uf8ff" or g.ch == "\ufffd")
            for g in G
        )
    return fine, odd


def worded(near):
    """an ending named by where it goes: back to the verse, or on to the end"""
    s = "".join(g.ch for g in sorted(near, key=lambda g: g.x) if g.ch.strip() and "Bold" in g.font and "Times" in g.font)
    return [1] if re.match(r"(au|vers le)(couplet|refrain)", s) else [2] if re.match(r"([àa]la|pour)fin", s) else []


def label(near, x):
    """the numbers of an ending: '1.', '2,3.', '1-3', '1ère et 3e fois'; beside a chord written lower or higher, so row by row"""
    rows = []
    for g in sorted(near, key=lambda g: g.y):
        if rows and g.y - rows[-1][0].y <= 1.2 and any(abs(g.y - o.y) <= 1.2 for o in rows[-1]):
            rows[-1].append(g)
        else:
            rows.append([g])
    for r in rows:
        r.sort(key=lambda g: g.x)
        if r[0].x > x + 34:
            continue
        gap = next((i for i in range(1, len(r)) if r[i].x - r[i - 1].x1 > 14), None)
        s = "".join(g.ch for g in r[:gap]).replace(" ", "")  # what's further on is a chord's, or the next ending's
        o = r"(?:[eè]?[rm]?[eè](?:re|me)?)"
        m_ = re.match(rf"(\d{o}?(?:(?:[.,&\-]+|et)\d(?!\d){o}?)*)([.,]|fois|(?=\D|$))", s)
        if not m_:
            continue
        t = m_.group(1)
        v = [int(d) for d in re.findall(r"\d", t)]
        if len(v) == 1 and not (m_.group(2) or re.search("[eè]", t)):
            continue  # a triplet's 3
        if re.fullmatch(r"\d[.,]?-\d", t) and v[0] < v[1]:
            v = list(range(v[0], v[1] + 1))
        return sorted(set(v))
    return []


def credits(head, name):
    G, W, H, ss = head[0]
    top = ss[0].top if ss else 130

    def rows(f):
        return [
            "".join(
                (" " if i and g.x - r[i - 1].x1 > 1.4 and r[i - 1].ch != " " else "") + g.ch for i, g in enumerate(r)
            ).strip()
            for r in text_rows([g for g in G if f(g)], 0, H, lambda g: True, 3)
        ]

    big = [
        g
        for g in G
        if g.y < 66
        and 15 < g.size < 22
        and g.x
        > 95
        + 25
        * any(
            "KID" in "".join(o.ch for o in sorted((o for o in G if abs(o.y - 19) < 6), key=lambda o: o.x)) for _ in (0,)
        )
    ]
    title = " ".join(rows(lambda g: g in big))
    num = "".join(g.ch for g in sorted((g for g in G if g.size > 28 and not g.sig and g.y < 70), key=lambda g: g.x))
    low = [g for g in G if 60 < g.y < min(top - 28, 100) and g.size < 12 and "Helv" not in g.font]
    comp = " ".join(rows(lambda g: g in low and g.x > W * 0.4))
    lyr = " ".join(rows(lambda g: g in low and g.x <= W * 0.4))
    other = not title and ss
    if other:  # not laid out as JEM's: the largest letters over the music are its title, those at the right who wrote it
        over = [g for g in G if not g.sig and g.y < top - 25 and g.ch.strip() and not chord_font(g)]
        size = max((g.size for g in over), default=0)
        if size > 15:
            title = " ".join(rows(lambda g: g in over and g.size > size * 0.95))
            comp = " ".join(rows(lambda g: g in over and g.size < size * 0.7 and g.x > W * 0.5))
            comp = re.sub(r"\s*\bDOMAINE PUBLIC\b", "", comp).strip()
            lyr = ""
    rights = []
    for G2, W, H, ss in head:
        R = text_rows(G2, 60, H, lambda g: g.size < 17 and "Helv" not in g.font, 4)
        for r in R:
            t = "".join((" " if i and g.x - r[i - 1].x1 > 1.4 else "") + g.ch for i, g in enumerate(r)).strip()
            if re.search(r"\b(19|20)\d\d\b", t):
                rights.append(t if other and "©" in t[1:] else "© " + re.sub(r"^\W+", "", t))
    if other and any("©" in t[1:] for t in rights):  # a year beside the author's name isn't about rights
        rights = [t for t in rights if "©" in t[1:]]
    return dict(
        title=re.sub(r"\s+", " ", title) or name, number=num, composer=comp, lyricist=lyr, rights="; ".join(rights)
    )


STEPS = "CDEFGAB"


def pitch(n, clef="G"):
    d = n + (2 + 4 * 7 if clef != "F" else 4 + 2 * 7)
    return STEPS[d % 7], d // 7


def keyalter(step, k):
    o = "FCGDAEB"
    return 1 if k > 0 and step in o[:k] else -1 if k < 0 and step in o[::-1][:-k] else 0


KIND = [
    (r"^$", "major"),
    (r"^(m|min)$", "minor"),
    (r"^7$", "dominant"),
    (r"^(7M|M7|maj7|Maj7)$", "major-seventh"),
    (r"^(m|min)7$", "minor-seventh"),
    (r"^m(7M|M7|maj7|Maj7)$", "major-minor"),
    (r"^(sus|sus4|4|4sus)$", "suspended-fourth"),
    (r"^(sus2|2)$", "suspended-second"),
    (r"^5$", "power"),
    (r"^6$", "major-sixth"),
    (r"^m6$", "minor-sixth"),
    (r"^9$", "dominant-ninth"),
    (r"^(maj9|Maj9|9M)$", "major-ninth"),
    (r"^m9$", "minor-ninth"),
    (r"^(dim|°)$", "diminished"),
    (r"^(dim7|°7)$", "diminished-seventh"),
    (r"^(aug|\+|5\+)$", "augmented"),
    (r"^11$", "dominant-11th"),
    (r"^m11$", "minor-11th"),
    (r"^13$", "dominant-13th"),
    (r"^(m7b5|ø)$", "half-diminished"),
]
DIV = 48
CLEFS = {
    "G": "<clef><sign>G</sign><line>2</line></clef>",
    "F": "<clef><sign>F</sign><line>4</line></clef>",
}
TYPES = {F(4): "whole", F(2): "half", F(1): "quarter", F(1, 2): "eighth", F(1, 4): "16th", F(1, 8): "32nd"}


def harmony(c, off):
    kind, deg = next((k for r, k in KIND if re.match(r, c["q"])), None), ""
    if not kind:
        q = c["q"]
        kind = "minor" if re.match(r"m(?!aj)", q) else "major"
        m7 = re.match(r"^(m?)7(sus4?|4)$", q)
        if m7:
            kind = "suspended-fourth"
            deg = "<degree><degree-value>7</degree-value><degree-alter>-1</degree-alter><degree-type>add</degree-type></degree>"
        else:
            if re.match(r"m?7", q):
                kind = "minor-seventh" if q[0] == "m" else "dominant"
            for v in re.findall(r"(?:add)?([b#]?)(\d+)", re.sub(r"^m?7(?=\D)", "", q)):
                if v[1] in ("2", "4", "5", "6", "9", "11", "13"):
                    ty = "alter" if v[1] == "5" else "add"
                    deg += f"<degree><degree-value>{9 if v[1] == '2' else v[1]}</degree-value><degree-alter>{ {'b': -1, '#': 1}.get(v[0], 0) }</degree-alter><degree-type>{ty}</degree-type></degree>"
    al = lambda a, t: {"#": f"<{t}>1</{t}>", "b": f"<{t}>-1</{t}>", "x": f"<{t}>2</{t}>"}.get(a, "")
    return (
        f'<harmony><root><root-step>{c["root"]}</root-step>{al(c["acc"], "root-alter")}</root><kind text="{escape(c["q"])}">{kind}</kind>'
        + (f"<bass><bass-step>{c['bass']}</bass-step>{al(c['bacc'], 'bass-alter')}</bass>" if c["bass"] else "")
        + deg
        + (f"<offset>{off}</offset>" if off else "")
        + "</harmony>"
    )


def xml(parts, staves, cr):
    o = [
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">\n<score-partwise version="4.0">'
    ]
    o.append(
        f"<work><work-number>{escape(cr['number'])}</work-number><work-title>{escape(cr['title'])}</work-title></work><identification>"
    )
    if cr["composer"]:
        o.append(f'<creator type="composer">{escape(cr["composer"])}</creator>')
    if cr["lyricist"]:
        o.append(f'<creator type="lyricist">{escape(cr["lyricist"])}</creator>')
    if cr["rights"]:
        o.append(f"<rights>{escape(cr['rights'])}</rights>")
    o.append(
        "<encoding><software>jem2xml</software></encoding></identification><part-list>"
        + "".join(
            f'<score-part id="P{i + 1}"><part-name>Voix{" " + str(i + 1) if len(parts) > 1 else ""}</part-name></score-part>'
            for i in range(len(parts))
        )
        + "</part-list>"
    )
    for i, bars in enumerate(parts):
        o.append(f'<part id="P{i + 1}">')
        o += part_xml(bars)
        o.append("</part>")
    o.append("</score-partwise>")
    return "\n".join(o)


def part_xml(bars):
    o = []
    tstop = collections.defaultdict(set)
    sstop = set()
    key = clef = None
    carry = {}
    nr = 0
    slurn = {}
    for i, b in enumerate(bars):
        short_first = i == 0 and b["short"]
        nr += 0 if short_first else 1
        o.append(f'<measure number="{nr}"{' implicit="yes"' if b["short"] else ""}>')
        if b["st"] is not (bars[i - 1]["st"] if i else None) and i:
            o.append(
                '<print new-page="yes"/>' if b["st"].page != bars[i - 1]["st"].page else '<print new-system="yes"/>'
            )
        if b["left"] == "forward" or b.get("end-start"):
            o.append(
                '<barline location="left">'
                + ("<bar-style>heavy-light</bar-style>" if b["left"] else "")
                + (
                    f'<ending number="{", ".join(map(str, b["end-start"]))}" type="start"/>'
                    if b.get("end-start")
                    else ""
                )
                + ('<repeat direction="forward"/>' if b["left"] else "")
                + "</barline>"
            )
        at = ""
        if i == 0:
            at += f"<divisions>{DIV}</divisions>"
        if key_at(b["st"], b["x0"]) != key:
            key = key_at(b["st"], b["x0"])
            at += f"<key><fifths>{key}</fifths></key>"
        if i == 0 or b["new"]:
            at += f"<time><beats>{b['T'][0]}</beats><beat-type>{b['T'][1]}</beat-type></time>"
        if clef_at(b["st"], b["x0"] + 1) != clef:
            clef = clef_at(b["st"], b["x0"] + 1)
            at += CLEFS[clef]
        if at:
            o.append(f"<attributes>{at}</attributes>")
        d = b.get("dirs", {})
        if "segno" in d:
            o.append(
                '<direction placement="above"><direction-type><segno/></direction-type><sound segno="1"/></direction>'
            )
        for name in b.get("parts", []):
            o.append(
                f'<direction placement="above"><direction-type><rehearsal>{escape(name)}</rehearsal></direction-type></direction>'
            )
        if "coda" in d:
            o.append(
                '<direction placement="above"><direction-type><coda/></direction-type><sound coda="1"/></direction>'
            )
        voices = [v for v in (1, 2, 3) if any(e.voice == v for e in b["ev"])] or [1]
        if voices == [2]:
            for e in b["ev"]:
                e.voice = 1
            voices = [1]
        ch = sorted(b.get("chords", []), key=lambda c: c["on"])
        clock = F(0)
        # an accidental holds to the bar's end, for every voice on the staff
        alt = {}
        marked = {}
        for e in sorted((e for e in b["ev"] if e.on is not None), key=lambda e: (e.on, e.x)):
            line = {h[0]: (clef_at(b["st"], e.x), h[0]) for h in e.heads}
            alt.update({line[n]: ACCIDENTALS[a] for n, a in e.acc.items() if n in line})
            marked.update({(id(e), n): alt[k] for n, k in line.items() if k in alt})
        for v in voices:
            if v != voices[0]:
                o.append(f"<backup><duration>{int(clock * DIV)}</duration></backup>")
                clock = F(0)
            L = sorted(
                (e for e in b["ev"] if e.voice in ((0, v) if v == 1 else (v,)) and e.on is not None),
                key=lambda e: (e.on, e.x),
            )
            for e in L:
                if e.on > clock:
                    o.append(f"<forward><duration>{int((e.on - clock) * DIV)}</duration><voice>{v}</voice></forward>")
                    clock = e.on
                dur = e.length()
                end = e.on + dur
                if v == voices[0]:
                    while ch and ch[0]["on"] < end:
                        c = ch.pop(0)
                        o.append(harmony(c, int((c["on"] - clock) * DIV)))
                for k, h in enumerate(sorted(e.heads) or [None]):
                    n = "<note>" + ("<chord/>" if k else "")
                    a = None
                    if h:
                        if clef_at(b["st"], e.x) != clef:
                            clef = clef_at(b["st"], e.x)
                            o.append(f"<attributes>{CLEFS[clef]}</attributes>")
                        s, oc = pitch(h[0], clef)
                        oc += octave_at(b["st"], h[2])
                        a = e.acc.get(h[0])
                        own = marked.get((id(e), h[0]))
                        al = carry.get(id(e), {}).get(h[0]) if own is None else None
                        if al is None:
                            al = keyalter(s, key) if own is None else own
                        n += (
                            f"<pitch><step>{s}</step>"
                            + (f"<alter>{al}</alter>" if al else "")
                            + f"<octave>{oc}</octave></pitch>"
                        )
                    else:
                        n += '<rest measure="yes"/>' if e.full else "<rest/>"
                    n += f"<duration>{int(dur * DIV)}</duration>"
                    stp = h and h[0] in tstop[id(e)]
                    sta = h and e.tie and h[0] in e.tie[1]
                    if stp:
                        n += '<tie type="stop"/>'
                    if sta:
                        n += '<tie type="start"/>'
                        tstop[id(e.tie[0])].add(h[0])
                        carry.setdefault(id(e.tie[0]), {})[h[0]] = al
                    n += f"<voice>{v}</voice>"
                    if not e.full:
                        n += (
                            f"<type"
                            + (' size="cue"' if e.small else "")
                            + f">{TYPES.get(e.base, 'quarter')}</type>"
                            + "<dot/>" * e.dots
                        )
                    if a:
                        n += f"<accidental>{a}</accidental>"
                    if e.tri:
                        n += f"<time-modification><actual-notes>{e.tri[0]}</actual-notes><normal-notes>{e.tri[1]}</normal-notes></time-modification>"
                    if h and e.stem and k == 0:
                        n += f"<stem>{'up' if e.stem > 0 else 'down'}</stem>"
                    if h and (round(h[2], 1), round(h[1], 1)) in b["st"].cross:
                        stroke = (round(h[2], 1), round(h[1], 1)) in b["st"].strokes
                        n += f"<notehead>{'slash' if stroke else 'x'}</notehead>"
                    if h and k == 0 and getattr(e, "beam", None):
                        n += e.beam
                    no = ""
                    if stp:
                        no += '<tied type="stop"/>'
                    if sta:
                        no += '<tied type="start"/>'
                    if k == 0 and id(e) in slurn:
                        no += f'<slur number="{slurn.pop(id(e))}" type="stop"/>'
                    if k == 0 and e.slur and e.slur.voice in (0, e.voice) and id(e.slur) not in slurn:
                        slurn[id(e.slur)] = v
                        no += f'<slur number="{v}" type="start"/>'
                    if k == 0 and getattr(e, "tup", None):
                        no += f'<tuplet type="{e.tup}"/>'
                    if k == 0 and any(abs(x - e.x) < 6 for x in b["st"].fermata):
                        no += "<fermata/>"
                    if no:
                        n += f"<notations>{no}</notations>"
                    if h and k == 0:
                        for vn, w in sorted(e.words.items()):
                            sy = (
                                ("middle" if w["go"] else "end")
                                if w.get("cont")
                                else ("begin" if w["go"] else "single")
                            )
                            n += (
                                f'<lyric number="{vn}"><syllabic>{sy}</syllabic><text>{escape(w["t"].replace("' ", "'"))}</text>'
                                + ("<extend/>" if w["ext"] else "")
                                + "</lyric>"
                            )
                    o.append(n + "</note>")
                clock = end
        for c in ch:
            o.append(harmony(c, int((c["on"] - clock) * DIV)))
        for t in d:
            if t in ("segno", "coda"):
                continue
            u = t.upper()
            u = re.sub(r"^.*?FOIS ?:? ?", "", u)
            snd = (
                ""
                if "SEGNO" in u and not any("segno" in q.get("dirs", {}) for q in bars[: i + 1])
                else ' dalsegno="1"'
                if re.match(r"D\.? ?S|AL SEGNO", u)
                else ' dacapo="yes"'
                if re.match(r"D\.? ?C", u)
                else ' tocoda="1"'
                if "CODA" in u
                else ' fine="yes"'
            )
            o.append(
                f'<direction placement="above"><direction-type><words>{escape(t)}</words></direction-type>{f"<sound{snd}/>" if snd else ""}</direction>'
            )
        r = b["right"]
        e_ = b.get("end-stop")
        nxt_same = i + 1 < len(bars) and bars[i + 1].get("end-more") and not bars[i + 1].get("end-start")
        if e_ and nxt_same:
            e_ = False
        if r in ("double", "final", "backward", "both") or e_:
            o.append(
                '<barline location="right">'
                + (
                    {
                        "double": "<bar-style>light-light</bar-style>",
                        "final": "<bar-style>light-heavy</bar-style>",
                        "backward": "<bar-style>light-heavy</bar-style>",
                        "both": "<bar-style>light-heavy</bar-style>",
                    }.get(r, "")
                )
                + (
                    f'<ending number="{", ".join(map(str, last_end))}" type="{"stop" if r in ("backward", "both") else "discontinue"}"/>'
                    if e_
                    and (
                        last_end := next((x["end-start"] for x in reversed(bars[: i + 1]) if x.get("end-start")), None)
                    )
                    else ""
                )
                + ('<repeat direction="backward"/>' if r in ("backward", "both") else "")
                + "</barline>"
            )
        o.append("</measure>")
    return o


def finish(bars):
    """beams and triplet brackets, from the beats"""
    for b in bars:
        for v in (0, 1, 2, 3):
            t = [e for e in b["ev"] if e.tri and (e.voice or 1) == (v or 1)] if v != 1 else []
            acc = F(0)
            run = []
            for e in t:
                run.append(e)
                acc += e.length()
                if (
                    acc.denominator == 1
                    and e.tri[0] == 3
                    or acc == F(1, 2)
                    and len(run) == 3
                    or e.tri[0] in (2, 4)
                    and acc % F(3, 2) == 0
                ):
                    run[0].tup = "start"
                    run[-1].tup = "stop" if len(run) > 1 else None
                    run = []
                    acc = F(0)


def beam(staves):
    for st in staves:
        done = set()
        for bm in sorted(st.beams, key=lambda b: b[0] - b[1]):
            g = sorted(
                (
                    e
                    for e in st.ev
                    if e.flags
                    and e.sx
                    and bm[0] - 0.9 <= e.sx <= bm[1] + 0.9
                    and id(e) not in done
                    and any(
                        abs(bm[2] + (bm[3] - bm[2]) * (e.sx - bm[0]) / max(0.1, bm[1] - bm[0]) - h[1]) < 45
                        and (
                            (h[1] > bm[2] + (bm[3] - bm[2]) * (e.sx - bm[0]) / max(0.1, bm[1] - bm[0])) == (e.stem > 0)
                        )
                        for h in e.heads
                    )
                ),
                key=lambda e: e.sx,
            )
            if len(g) < 2:
                continue
            for i, e in enumerate(g):
                done.add(id(e))
                s = ""
                for l in range(1, e.flags + 1):
                    p = i and g[i - 1].flags >= l
                    n = i + 1 < len(g) and g[i + 1].flags >= l
                    s += f'<beam number="{l}">{"continue" if p and n else "end" if p else "begin" if n else "backward hook" if i else "forward hook"}</beam>'
                e.beam = s


def level(parts, staves):
    """a system without all the voices: rests for those that are missing"""
    if len(parts) < 2:
        return
    sys_ = []  # each system: its staves from the top
    for st in staves:
        if st.up is None:
            sys_.append([st])
        else:
            sys_[-1].append(st)
    for S in sys_:
        n = {p: [b for b in parts[p] if b["st"] in S] for p in range(len(parts))}
        ref = max(n.values(), key=len)
        for p, B in n.items():
            if B and len(B) < len(ref):  # bars where this voice has nothing printed, a pickup or a break
                for i, b in enumerate(ref):
                    if any(c["x0"] - 2 < (b["x0"] + b["x1"]) / 2 < c["x1"] + 2 for c in B) or any(
                        b["x0"] < (c["x0"] + c["x1"]) / 2 < b["x1"] for c in B
                    ):
                        continue
                    e = Ev(b["x0"] + 5, 0, b["L"], True)
                    e.full = b["len"] == b["L"]
                    e.on = F(0)
                    e.voice = 1
                    if not e.full:
                        if b["len"] not in REST:
                            continue
                        e.base, e.dots = REST[b["len"]]
                    c = next((c for c in B if c["x0"] > b["x0"]), None)
                    at = (
                        next(k for k, q in enumerate(parts[p]) if q is c)
                        if c
                        else next(k for k, q in enumerate(parts[p]) if q is B[-1]) + 1
                    )
                    parts[p].insert(at, dict(b, st=B[0]["st"], ev=[e], ok=True, fix=[], chords=[], dirs={}))
                    B = [q for q in parts[p] if q["st"] is B[0]["st"]]
            if B or not ref:
                continue
            new = []
            for b in ref:
                e = Ev(0, 0, b["L"], True)
                e.full = True
                e.on = F(0)
                new.append(dict(b, ev=[e], len=b["L"], ok=True, short=b["short"], fix=[], chords=[]))
            at = next(
                (i for i, b in enumerate(parts[p]) if (staves.index(b["st"]) > staves.index(S[-1]))), len(parts[p])
            )
            parts[p][at:at] = new


def convert(path, out=None):
    import os

    rep = []
    staves, notes, head = read_song(path)
    name = os.path.splitext(os.path.basename(path))[0]
    if not staves:
        return None, ["no digital staves"], None
    if gone := after_the_end(staves):
        staves = [st for st in staves if not any(st is o for o in gone)]
        notes = [t for t in notes if not any((st.page, round(st.top)) == t[:2] for st in gone)]
        rep.append((gone[0].page, 0, "chords printed after the end to show how they are played, left out"))
    np = max(st.part for st in staves) + 1
    parts = [bars_of([st for st in staves if st.part == p]) for p in range(np)]
    bars = [b for p in parts for b in p]
    for p, y, t in dict.fromkeys(notes):
        rep.append((p, y, t))
    for p in range(np):
        link([st for st in staves if st.part == p], parts[p])
    under = [
        g
        for st in staves
        for g in st.glyphs
        if not g.sig and st.bot + 5 < g.y < st.bot + 45 and g.ch.isalpha() and g.size > 9
    ]
    if sum("Helv" in g.font for g in under) > 0.6 * len(under):  # words set in the titles' font
        for st in staves:
            st.glyphs = [g._replace(font="Words") if "Helv" in g.font else g for g in st.glyphs]
    tiny = [g for st in staves for g in st.glyphs if not g.sig and "Helv" not in g.font and g.ch.isalpha()]
    below = collections.Counter(
        g.size
        for st in staves
        for g in st.glyphs
        if not g.sig and st.bot + 5 < g.y < st.bot + 45 and g.ch.isalpha() and "Helv" not in g.font
    )
    sizeL = below.most_common(1)[0][0] if below else 12
    above = collections.Counter(
        g.size
        for st in staves
        for g in st.glyphs
        if not g.sig and st.top - 40 < g.y < st.top - 3 and g.ch in "DRMFSL" and g.size < sizeL - 0.8
    )
    if not above:  # names as large as the words
        above = collections.Counter(
            g.size for st in staves for g in st.glyphs if not g.sig and st.top - 40 < g.y < st.top - 3 and g.ch in "DRMFSL"
        )
    sizeC = above.most_common(1)[0][0] if above else 9
    own = collections.Counter(g.size for st in staves for g in st.glyphs if chord_font(g) and g.ch in ENGLISH)
    if own:
        sizeC = own.most_common(1)[0][0]
    played = piano(staves, bars)
    for st in staves:
        st.played = played
        st.apart = np > 3  # a choir's score: each voice has its words under its own staff
        w = lambda t, st=st: rep.append((st.page, round(st.top), t))
        words(st, bars, sizeL, w)
        chords(st, bars, sizeC, w, bool(own))
    sung, heads_ = max(
        (
            (sum(len(e.words) > 0 for b in p for e in b["ev"]), sum(not e.rest for b in p for e in b["ev"]))
            for p in parts
        ),
        key=lambda v: v[0] / max(1, v[1]),
    )
    if heads_ > 20 and sung < 0.3 * heads_:
        rep.append((1, 0, f"few words: {sung} of {heads_} notes have some"))
    level(parts, staves)
    marks([st for st in staves if not st.part], parts[0], sizeC)
    for st in staves:
        own = [b for b in parts[0] if b["st"] is st]
        for x, _, name in st.boxed:
            if own and re.search(r"\w", name):
                b = next((b for b in own if x < b["x1"] - 10), own[-1])
                b.setdefault("parts", []).append(name)
    finish(bars)
    beam(staves)
    jumps = [(i, t.lower(), b) for i, b in enumerate(parts[0]) for t in b.get("dirs", {})]
    have = lambda r: any(re.search(r, t) for _, t, _ in jumps)
    fine, odd = unread(staves)
    for i, t, b in jumps:
        say = (
            "the sign (segno) it goes back to isn't printed on the sheet"
            if re.search(r"d\.? ?s|al segno", t) and not have("^segno$") and not odd
            else "nothing that goes back to this sign (segno) is printed on the sheet"
            if t == "segno" and not have(r"d\.? ?s|al segno|^d\.$") and not odd
            else 'no "Fine" is printed on the sheet'
            if "al fin" in t and not have("^fine?$") and not fine
            else "it goes back to a sign (segno) that was not found"
            if re.search(r"d\.? ?s|al segno", t) and not have("^segno$")
            else "nothing found that goes back to this sign (segno)"
            if t == "segno" and not have(r"d\.? ?s|al segno")
            else 'no "Fine" found to stop at'
            if "al fin" in t and not have("^fine?$")
            else "no coda found to go to"
            if re.search("al coda|to coda", t) and not have("^coda$")
            else ""
        )
        if say:
            rep.append((b["st"].page, round(b["st"].top), f"bar {i + 1}: {t}: {say}"))
    seen = set()
    for i, b in enumerate(parts[0]):
        v = b.get("end-start")
        if not v:
            continue
        if 1 in v:
            seen = set()
        elif set(range(1, min(v))) - seen or seen & set(v):
            rep.append(
                (
                    b["st"].page,
                    round(b["st"].top),
                    f"bar {i + 1}: ending {', '.join(map(str, v))}, but the one before it was not found",
                )
            )
        seen |= set(v)
    if np > 1 and len({len(p) for p in parts}) > 1:
        rep.append((1, 0, "the staves do not have the same number of bars: " + ", ".join(str(len(p)) for p in parts)))
    for i, b in [(i, b) for p in parts for i, b in enumerate(p)]:
        for t in b["fix"]:
            rep.append((b["st"].page, round(b["st"].top), f"bar {i + 1}: {t}"))
        if not (b["ok"] or b["short"]):
            rep.append(
                (
                    b["st"].page,
                    round(b["st"].top),
                    f"bar {i + 1}: the sheet itself has {float(b['len']):.4g} beats here, not {float(b['L']):.4g}"
                    if b["len"] != b["L"]
                    and all((e.voice or 1) == 1 and e.on is not None and not e.small for e in b["ev"])
                    and not any("left out" in t for t in b["fix"])
                    else f"bar {i + 1}: adds up to {float(b['len']):.4g} beats, not {float(b['L']):.4g}"
                    if b["len"] != b["L"]
                    else f"bar {i + 1}: its notes do not follow each other without a gap",
                )
            )
    cr = credits(head, name)
    x = xml(parts, staves, cr)
    if out:
        open(out, "w", encoding="utf8").write(x)
    return x, rep, dict(bars=bars, parts=parts, staves=staves, cr=cr)


if __name__ == "__main__":
    import sys, os, traceback

    os.makedirs("/tmp/out", exist_ok=True)
    import xml.etree.ElementTree as ET

    for f in sys.argv[1:]:
        try:
            x, rep, info = convert(f, "/tmp/out/" + os.path.basename(f)[:-4] + ".musicxml")
            ET.fromstring(x.encode())
            print(os.path.basename(f)[:26], {k: v[:45] for k, v in info["cr"].items()}, len(info["bars"]), rep)
        except Exception:
            print(f, traceback.format_exc()[-500:])
