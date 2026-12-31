"""Picture songs: homr's notes + the words and chords read on the picture, corrected by the ChordPro file."""

import re, json, os, copy, difflib, statistics, unicodedata, collections
import xml.etree.ElementTree as ET
from fractions import Fraction as F
from write import FRENCH as CH, ROOTS as ROOT, harmony


def fold(c):
    c = {"œ": "oe", "Œ": "oe", "æ": "ae", "’": "'"}.get(c, c)
    return "".join(x for x in unicodedata.normalize("NFD", c.lower()) if not unicodedata.combining(x))


# ---- ChordPro
EN = re.compile(r"^([A-G])([#b]?)((?:[^/]|/(?=\d))*)(?:/([A-G])([#b]?))?$")


def chord(s):
    s = re.sub(r"[()\s]", "", s)
    m = EN.match(s)
    if not m:
        return None
    return dict(root=m[1], acc=m[2], q=m[3], bass=m[4], bacc=m[5] or "")


def same(a, b):
    return (
        a["root"] + a["acc"] == b["root"] + b["acc"]
        and quality(a["q"]) == quality(b["q"])
        and (a["bass"] or "") + a["bacc"] == (b["bass"] or "") + b["bacc"]
    )


def quality(q):
    return (
        re.sub(r"^9/6$", "69", q)
        .replace("96", "69")
        .replace("dim7", "dim")
        .replace("9/6", "69")
        .replace("Maj", "maj")
        .replace("7M", "maj7")
        .replace("M7", "maj7")
        .replace("7maj", "maj7")
        .replace("sus4", "4")
        .replace("sus", "4")
        .replace("add", "")
        .replace("°", "dim")
    )


def label(c):
    return c["root"] + c["acc"] + c["q"] + ("/" + c["bass"] + c["bacc"] if c["bass"] else "")


def written_out(text):
    """A ChordPro file with each {chorus} replaced by the chorus it repeats: the page has its words again."""
    out = []
    chorus = []
    inside = False
    for line in text.split("\n"):
        if re.match(r"\s*\{(start_of_chorus|soc)\b", line):
            inside, chorus = True, []
        elif re.match(r"\s*\{(end_of_chorus|eoc)\b", line):
            inside = False
        elif inside:
            chorus.append(line)
        elif re.match(r"\s*\{chorus\s*[:}]", line):
            out += chorus
            continue
        out.append(line)
    return "\n".join(out)


class Song:
    def __init__(s, path):
        t = written_out(open(path, encoding="utf-8-sig", errors="replace").read().replace("\r", ""))
        g = lambda k: [v.strip() for v in re.findall(r"\{%s:\s*(.*?)\}" % k, t)]
        s.title = (g("t") or g("title") or [""])[0]
        st = (g("st") or g("subtitle") or [""])[0].split(" - ")
        s.composer = st[0].strip()
        s.lyricist = st[1].strip() if len(st) > 1 else ""
        c = [v for v in g("c") if "©" in v]
        s.rights = c[0] if c else ""
        s.key = (g("key") or [""])[0]
        s.chars = []
        s.chords = []  # (folded letter, letter, word number) ; (index, chord)
        s.words = []
        s.set = {}
        for line in t.split("\n"):
            if re.match(r"\s*[{#]", line) or not line.strip():
                continue
            line = re.sub(r"^((?:\[[^\]]*\])*)\s*\d+\s*[.)]\s*", r"\1", line)
            for part in re.split(r"(\[[^\]]*\]|\s+)", line):
                if not part:
                    continue
                if part[0] == "[":
                    c = chord(part[1:-1])
                    if c:
                        s.chords.append((len(s.chars), c))
                        s.set[label(c)] = c
                elif part.isspace():
                    s.words.append(len(s.chars))
                else:
                    for ch in part:
                        s.chars.append(ch)
            while s.chords and s.chords[-1][0] == len(s.chars):
                s.chords.pop()  # chords after the last word: no place of their own
            s.words.append(len(s.chars))
        s.starts = set(s.words) | {0}
        s.fold = []
        s.at = []  # folded letters only, each with the place it comes from
        for i, ch in enumerate(s.chars):
            for f in fold(ch):
                if f.isalnum():
                    s.fold.append(f)
                    s.at.append(i)
        s.text = "".join(s.fold)


def locate(row, song, after=None):
    """where a line read on the picture stands in the song's words -> {place in the row: place in the words}, how sure"""
    L = len(row)
    T = song.text
    if L < 2 or not T:
        return {}, 0
    # local alignment
    prev = [0] * (len(T) + 1)
    best = (0, 0, 0)
    back = []
    ends = {}
    for i in range(1, L + 1):
        cur = [0] * (len(T) + 1)
        bk = bytearray(len(T) + 1)
        a = row[i - 1]
        for j in range(1, len(T) + 1):
            d = prev[j - 1] + (2 if a == T[j - 1] else -1)
            u = prev[j] - 2
            l = cur[j - 1] - 2
            v = d
            b = 1
            if u > v:
                v, b = u, 2
            if l > v:
                v, b = l, 3
            if v > 0:
                cur[j] = v
                bk[j] = b
            if v > best[0]:
                best = (v, i, j)
            if v > ends.get(j, (0, 0))[0]:
                ends[j] = (v, i)
        back.append(bk)
        prev = cur
    if after is not None and best[0] > 5:  # the same words twice in the song: those that follow
        c = [(v, i, j) for j, (v, i) in ends.items() if v >= best[0] - 2 and i == best[1]]
        near = any(abs(o[2] - o[1] - after) <= 6 for o in c)
        best = min(c, key=lambda o: (abs(o[2] - o[1] - after) > 6, -o[0]) if near else (-o[0], o[2] < after, o[2]))
    m = {}
    s, i, j = best
    while i and j and back[i - 1][j]:
        b = back[i - 1][j]
        if b == 1:
            m[i - 1] = j - 1
            i -= 1
            j -= 1
        elif b == 2:
            i -= 1
        else:
            j -= 1
    good = sum(row[i] == T[j] for i, j in m.items())
    return m, good / L


locate.last = {}

# ---- the picture's text
FIX = [
    (r'(?<=[a-zé])["”“*]$', "#"),
    (r"♯", "#"),
    (r"♭", "b"),
    (r"\s+", " "),
    (r"^5ol", "Sol"),
    (r"^S[o0][l1I|]", "Sol"),
    (r"^L[aà@]", "La"),
    (r"^D[o0]", "Do"),
    (r"^F[aà]", "Fa"),
    (r"^R[eéèê6]", "Ré"),
    (r"/R[eéèê]", "/Ré"),
    (r"^M[il1j]", "Mi"),
    (r"^S[i1íìj](?!o)", "Si"),
]
SUP = str.maketrans(
    {
        "⁰": "0",
        "¹": "1",
        "²": "2",
        "³": "3",
        "⁴": "4",
        "⁵": "5",
        "⁶": "6",
        "⁷": "7",
        "⁸": "8",
        "⁹": "9",
        "₀": "",
        "º": "°",
        "ş": "s",
        "Ş": "S",
        "ć": "é",
        "ē": "é",
        "™": "7M",
        "θ": "6",
        "’": "'",
    }
)
RT = r"(?:D[oO0]|R[éeèêÉE]|M[iIj1](?![eèn])|F[aA]|S[oO0][lL1]|L[aAà]|S[iIj1])"
CAP = lambda m: (
    m[1]
    + {
        "do": "Do",
        "d0": "Do",
        "re": "Ré",
        "mi": "Mi",
        "m1": "Mi",
        "mj": "Mi",
        "sj": "Si",
        "ml": "Mi",
        "fa": "Fa",
        "sol": "Sol",
        "s0l": "Sol",
        "so1": "Sol",
        "la": "La",
        "si": "Si",
        "s1": "Si",
    }[fold(m[2])]
)


def tidy(t):
    """a chord's text, its small raised figures and its capitals as they are usually read"""
    t = t.translate(SUP).strip()
    t = t.replace("7MM", "7M")
    t = re.sub(r"\s+[I|l]$", "", t)
    t = re.sub(r"(?<=[a-zé#b])\s?TM$", "7M", t)
    t = re.sub(r"(?<![A-Za-z])S7", "Si7", t)
    t = re.sub(r"^So(?=[7mM#b])M?", "Sol", t) if not t.startswith("SoM") else "Solm" + t[4:]
    t = re.sub(r"(?<=[a-zé])lp(?=\W|\d|$)", "b", t)
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    t = re.sub(r"^(sib|lab|mib|réb|solb)(?![a-zé])", lambda m: m[1].capitalize(), t)
    t = re.sub(r"(/\s*)(do|d0|r[eéèê]|mi|m1|ml|fa|sol|s0l|so1|la|si|s1)(?![a-zé]{2})", CAP, t, flags=re.I)
    t = re.sub(r"(^|(?<=[\s\-–(.]))(DO|RÉ|RE|MI|FA|SOL|LA|SI)(?![A-Z]{2})", CAP, t)
    t = re.sub(r"(?<=[a-zé])\s?['\"”“´`](?=(m|dim|\d|sus|maj|aug))", "#", t)
    t = t.replace("#'", "#")
    t = re.sub(r"(?<=[a-zé])P(?=M7)", "b", t)
    t = re.sub(r"(?<=/)S#$", "Si#", t)
    t = re.sub(r"(?<=\d)[.,;:|]+(?=$|sus)", "", t)
    t = re.sub(r"(?<=[a-zé#b])[,|](?=(m|\d|sus))", "", t)
    t = re.sub(r"[.,;·]+(?=\s|$)", "", t)
    t = re.sub(r"(?<=\d)\s?/\s?4\s?sus", "4sus", t)
    return re.sub(r"\bmin\b|(?<=[a-zé#b])min", "m", t)


def spelled(c):
    return FR[c["root"]] + c["acc"] + c["q"] + ("/" + FR[c["bass"]] + c["bacc"] if c["bass"] else "")


FR = {"C": "Do", "D": "Ré", "E": "Mi", "F": "Fa", "G": "Sol", "A": "La", "B": "Si"}
LIKE = (
    {("b", x) for x in "pheβ6DqT"}
    | {("7", x) for x in "TZ?1/"}
    | {("#", x) for x in "tj\"'fHiyn"}
    | {("i", x) for x in "jl1Ií!"}
    | {("m", x) for x in "nr"}
    | {("6", x) for x in "θGb"}
    | {("S", "5"), ("l", "1"), ("l", "I"), ("l", "!"), ("o", "a"), ("é", "e"), ("m", "M")}
)


def guess(t, song, near=()):
    """a chord read almost right: the only one of the song's chords that looks like it"""
    t = re.sub(r"\s", "", tidy(t))
    t = (
        re.sub(r"(?<=[a-zé#b\d])(p|mf|mp|f|ff|pp)$", "", t)
        if not song or not any(c["acc"] == "b" for c in song.set.values())
        else t
    )
    if not song or not 2 <= len(t) <= 9 or not re.match("[A-Z5]", t):
        return None
    L = []
    for c in song.set.values():
        w = spelled(c)
        D = [[j * 1.0 for j in range(len(t) + 1)]]
        for i, a in enumerate(w, 1):
            D.append([i * 1.0])
            for j, b in enumerate(t, 1):
                D[i].append(
                    min(
                        D[i - 1][j - 1] + (0 if a == b else 0.3 if (a, b) in LIKE else 1.2),
                        D[i - 1][j] + 1,
                        D[i][j - 1] + (0.6 if b in "pfe|,.'\"-1ljx×" or b == "r" and j == len(t) else 1),
                    )
                )
        L.append((D[-1][-1] - (0.35 if any(same(c, n) for n in near) else 0), w, c))
    L.sort(key=lambda l: l[:2])
    if L and L[0][0] <= (0.7 if len(L[0][1]) > 2 else 0.35) and (len(L) == 1 or L[1][0] - L[0][0] >= 0.25):
        return L[0][2]


def aschord(t):
    t = tidy(t)
    for a, b in FIX:
        t = re.sub(a, b, t)
    m = CH.fullmatch(t.replace(" ", ""))
    if not m:
        return None
    return dict(
        root=ROOT[m[1]],
        acc={"♯": "#", "♭": "b"}.get(m[2], m[2]),
        q=re.sub(r"[\s()]", "", m[3] or ""),
        bass=ROOT.get(m[4]),
        bacc=m[5] or "",
    )


# Chords printed in English: D, F#m7, G/B. Several in one box may have lost the space between them.
ENGLISH = re.compile(
    r"([A-G])([#b♯♭]?)((?:maj|Maj|min|m|M|sus|dim|aug|add|°|\(?[#b]?\d+\)?)*)(?:/([A-G])([#b♯♭]?))?(?=[A-G\s]|$)"
)


def in_english(t):
    """a text made only of chords printed in English, in the French spelling the rest reads; None for any other text"""
    t = re.sub(r"\s+", " ", t.translate(SUP).strip())
    found = list(ENGLISH.finditer(t))
    if not found or re.sub(r"[ |.,]", "", ENGLISH.sub("", t)):
        return None
    return [
        (FR[m[1]] + m[2] + m[3] + ("/" + FR[m[4]] + m[5] if m[4] else ""), m.start() / len(t), m.end() / len(t))
        for m in found
    ]


def english(pages):
    """The pages' texts, with the chords in French when this song prints them in English. A line of text is chords when most
    of its boxes are: a word such as "A" is left in its verse."""
    lines = []
    french = 0
    for page in pages:
        rows = []
        for b in sorted(page, key=lambda b: b["y0"] + b["y1"]):
            if not re.search(r"[^\W\d_]", b["t"]):
                continue
            y = (b["y0"] + b["y1"]) / 2
            if rows and abs(y - rows[-1][0]) < 0.5 * max(12, b["y1"] - b["y0"]):
                rows[-1][1].append(b)
            else:
                rows.append((y, [b]))
            french += aschord(b["t"]) is not None
        lines += [row for _, row in rows]
    chords = []
    for row in lines:
        read = [(b, c) for b in row if (c := in_english(b["t"]))]
        if 2 * len(read) > len(row):
            chords += read
    if sum(len(c) for _, c in chords) < 3 or len(chords) <= 2 * french:
        return pages
    new = {}
    for b, c in chords:
        w = b["x1"] - b["x0"]
        at = [(t, b["x0"] + w * x0, b["x0"] + w * x1) for t, x0, x1 in c]
        new[id(b)] = [dict(b, t=t, x0=x0, x1=x1, w=[(t, x0, x1)], english=True) for t, x0, x1 in at]
    return [[n for b in page for n in new.get(id(b), [b])] for page in pages]


def letters(box):
    """(letter, x) for a line read, letters spread inside their word"""
    out = []
    ws = box["w"] or [(box["t"], box["x0"], box["x1"])]
    if "".join(w[0] for w in ws).replace(" ", "") != box["t"].replace(" ", ""):
        ws = [(box["t"], box["x0"], box["x1"])]
    for t, a, b in ws:
        u = (b - a) / max(1, len(t))
        for i, ch in enumerate(t):
            out.append((ch, a + u * i, a + u * (i + 1)))
        out.append((" ", b, b))
    return out


class N:
    pass


VOW = "aeiouyàâäéèêëîïôöùûüœæ"


def syllables(w):
    """a French word cut for singing (used only when the picture's dash was not read). A letter in brackets isn't sung:
    comm(e)"""
    s = w
    parts = []
    i = 0
    low = fold(w)
    cl = [(m.start(), m.end()) for m in re.finditer(r"(?<!q)(?<![a-z]\()[aeiouy]+(?!['’])|(?<=q)u[aeioy]+", low)]
    if len(cl) < 2 or len(low) != len(w):
        return [w]
    cuts = []
    for (a, b), (c, d) in zip(cl, cl[1:]):
        k = low[b:c]
        n = len(k)
        if n == 0:
            continue
        if n == 1:
            cuts.append(b)
        elif k[-2:] in (
            "bl",
            "br",
            "cl",
            "cr",
            "dr",
            "fl",
            "fr",
            "gl",
            "gr",
            "pl",
            "pr",
            "tr",
            "vr",
            "ch",
            "ph",
            "th",
            "gn",
            "qu",
        ):
            cuts.append(c - 2)
        else:
            cuts.append(c - 1)
    cuts = [c for c in cuts if c]
    out = []
    p = 0
    for c in cuts + [len(w)]:
        out.append(w[p:c])
        p = c
    return out


def piano(b, pic):
    """homr gives a piano's two staves as one box: the two boxes, from the ten lines on the picture"""
    if b[3] < b[2] * 0.1 or pic is None:
        return [b]
    g = pic.convert("L")
    x0, x1 = int(b[0] - b[2] * 0.42), int(b[0] + b[2] * 0.42)
    ys = []
    for y in range(max(0, int(b[1] - b[3] * 0.6)), min(g.height, int(b[1] + b[3] * 0.6))):
        if sum(g.crop((x0, y, x1, y + 1)).histogram()[:150]) > 0.45 * (x1 - x0):
            if ys and y - ys[-1][-1] < 3:
                ys[-1].append(y)
            else:
                ys.append([y])
    ys = [sum(q) / len(q) for q in ys]
    if len(ys) != 10:
        h = b[3] * 0.25
        ys = [b[1] - b[3] / 2 + h * k / 4 for k in range(5)] + [b[1] + b[3] / 2 - h + h * k / 4 for k in range(5)]
    return [(b[0], (q[0] + q[4]) / 2, b[2], q[4] - q[0], *b[4:]) for q in (ys[:5], ys[5:])]


def convert_pages(pages, cp, info, out=None):
    """pages: [(homr xml, picture size, staff boxes, text boxes)]"""
    song = Song(cp) if cp else None
    pages = [(*p[:3], text, *p[4:]) for p, text in zip(pages, english([p[3] for p in pages]))]
    rep = []
    trees = []
    flags = rep.append
    used = collections.Counter()
    for pn, (root, (W, H), boxes, ocr, pic, heads) in enumerate(pages, 1):
        parts = root.findall("part")
        trees.append(root)
        if not parts:
            flags((pn, 0, "no notes read"))
            continue
        boxes = sorted((q for b in boxes for q in piano(b, pic)), key=lambda b: b[1])
        unit = statistics.median(b[3] for b in boxes) / 4 if boxes else 13  # between two staff lines
        S = 5.7 / unit
        gray = pic.convert("L")
        for pi, part in enumerate(parts):
            sysn = -1
            measures = part.findall("measure")
            rows = []
            for mi, me in enumerate(measures):
                pr = me.find("print")
                if mi == 0 or (pr is not None and (pr.get("new-system") or pr.get("new-page"))):
                    sysn += 1
                    rows.append([])
                rows[-1].append((mi, me, read_measure(me)))
            part_rows[id(part)] = rows
            voices([ns for q in rows for _, _, ns in q])
            ties([ns for q in rows for _, _, ns in q])
        try:
            level(parts)
        except Exception:
            if DEBUG:
                raise
        top = part_rows[id(parts[0])]
        for si, row in enumerate(top):
            notes = [n for _, _, ns in row for n in ns if n.x is not None]
            first = [n for n in notes if n.staff == 1 and not n.rest] or [n for n in notes if n.staff == 1]
            if not first or not boxes:
                continue
            y = statistics.median(n.y for n in first)
            b = min(boxes, key=lambda b: abs(b[1] - y))
            k = boxes.index(b)
            nxt = boxes[k + 1] if k + 1 < len(boxes) else None
            pv = boxes[k - 1] if k else None
            for (
                _,
                me,
                ns,
            ) in row:  # a dot read as a rest: nothing is printed there, and the other voice has the dotted note
                for n, r in zip(ns, ns[1:]):
                    if (
                        n.rest
                        or n.chord
                        or not r.rest
                        or r.x is None
                        or r.voice != n.voice
                        or r.on != n.on + n.dur
                        or r.dur * 2 != n.dur
                        or not any(
                            m.on == n.on and m.dur == n.dur + r.dur and m.voice != n.voice and not m.rest for m in ns
                        )
                        or pic is None
                    ):
                        continue
                    g = (
                        pic.convert("L")
                        .crop(
                            (
                                int(r.x - unit * 0.8),
                                int(b[1] - unit * 0.65),
                                int(r.x + unit * 0.8),
                                int(b[1] - unit * 0.35),
                            )
                        )
                        .histogram(),
                        pic.convert("L")
                        .crop(
                            (
                                int(r.x - unit * 0.8),
                                int(b[1] + unit * 0.35),
                                int(r.x + unit * 0.8),
                                int(b[1] + unit * 0.65),
                            )
                        )
                        .histogram(),
                    )
                    if all(sum(h[:130]) < 0.06 * sum(h) for h in g):
                        n.dur += r.dur
                        n.el.find("duration").text = str(
                            int(n.el.findtext("duration")) + int(r.el.findtext("duration"))
                        )
                        d_ = ET.Element("dot")
                        n.el.insert(list(n.el).index(n.el.find("type")) + 1, d_)
                        me.remove(r.el)
                        r.gone = True
                ns[:] = [n for n in ns if not getattr(n, "gone", False)]
            notes = [n for n in notes if not getattr(n, "gone", False)]
            for _, me, _ in row:
                PICS[id(me)] = (gray, unit, b[1], 30)
            EDGE[id(row[0][1])] = (
                b[0]
                - b[2] / 2
                + unit
                * (
                    4
                    + 0.9
                    * abs(([0] + [int(f.text) for q in top[: si + 1] for _, me, _ in q for f in me.iter("fifths")])[-1])
                )
            )
            hs = [h for h in heads if abs(h[1] - b[1]) < b[3] / 2 + unit * 4.5]
            HEADS.update(
                (id(me), [h for h in hs if abs(h[1] - (b[1] - (h[2] - 5) * unit / 2)) < unit * 1.5]) for _, me, _ in row
            )
            if (parts[0].findtext(".//clef/sign") or "G") == "G":
                right_octave(row, hs, unit, 30, b[1], 1, gray)
            if nxt and any(n.staff == 2 for n in notes):  # a piano's left hand
                near = [h for h in heads if abs(h[1] - nxt[1]) < nxt[3] / 2 + unit * 4.5]
                right_octave(row, near, unit, 18, nxt[1], 2, gray)
            smooth(notes)
            alone = snap(notes, hs, unit, mid=b[1])
            if (parts[0].findtext(".//clef/sign") or "G") == "G":
                t_ = [max(n.on + n.dur for n in ns) for q in top for _, _, ns in q if ns]
                T_, c_ = collections.Counter(t_).most_common(1)[0]
                f_ = [int(f.text) for _, me, _ in [w for q in top[: si + 1] for w in q] for f in me.iter("fifths")]
                try:
                    add = missing(
                        row,
                        alone,
                        unit,
                        30,
                        T_
                        if c_ > len(t_) * 0.5
                        and (
                            not (
                                q_ := [
                                    q
                                    for r in top[: si + 1]
                                    for _, me, _ in r
                                    for q in me.iter("time")
                                    if q.findtext("beats")
                                ]
                            )
                            or F(int(q_[-1].findtext("beats")) * 4, int(q_[-1].findtext("beat-type"))) == T_
                        )
                        else None,
                        f_[-1] if f_ else 0,
                        b[0] - b[2] / 2,
                        own_time(top[: si + 1]),
                    )
                except Exception:
                    if DEBUG:
                        raise
                    add = []
                if add:
                    if DEBUG:
                        print("ADDED", pn, round(b[1]), [(m.get("number"), k, round(x)) for m, k, x in add])
                    notes = [n for _, _, ns in row for n in ns if n.x is not None]
                    snap(notes, hs, unit, mid=b[1])
            settle(notes, unit)
            stop, sbot = b[1] - b[3] / 2, b[1] + b[3] / 2
            low = nxt[1] - nxt[3] / 2 if nxt else H
            upp = pv[1] + pv[3] / 2 if pv else 0
            # last staff of this system: words can also be under it
            low_notes = []
            low_all = []
            if len(parts) > 1 and nxt and si < len(part_rows[id(parts[1])]):
                Q = part_rows[id(parts[1])][si]
                cl = [e.findtext("sign") for e in parts[1].iter("clef")]
                low_notes = [n for _, _, ns in Q for n in ns if n.x is not None]
                hy = [n.y for n in low_notes if not n.rest]
                if len(Q) == len(row) and hy and abs(statistics.median(hy) - nxt[1]) < nxt[3] + unit * 3:
                    for _, me, _ in Q:
                        PICS[id(me)] = (gray, unit, nxt[1], 18 if cl[:1] == ["F"] else 30)
                    smooth(low_notes)
                    snap(
                        low_notes,
                        [h for h in heads if abs(h[1] - nxt[1]) < nxt[3] / 2 + unit * 4.5],
                        unit,
                        18 if cl[:1] == ["F"] else 30,
                        nxt[1],
                    )
                    settle(low_notes, unit)
                    at = [k for _, _, ns in row for k in [ns]]
                    keep = []
                    low_all = sorted(
                        (
                            n
                            for n in low_notes
                            if not n.rest and not n.chord and not n.grace and not n.stop and n.staff == 1
                        ),
                        key=lambda n: n.x,
                    )
                    one_ = []  # two voices on the same note or beat: one place for a syllable
                    many_ = collections.Counter((id(n.me), n.voice) for n in low_all)
                    for n in sorted(low_all, key=lambda n: (-many_[id(n.me), n.voice], n.voice, n.x)):
                        if not any(
                            o.me is n.me and o.voice != n.voice and o.on < n.on + n.dur and n.on < o.on + o.dur
                            for o in one_
                        ):
                            one_.append(n)
                    low_all = sorted(one_, key=lambda n: n.x)
                    for (_, _, up), (_, _, dn) in zip(row, Q):
                        for n in dn:
                            if (
                                n.x is not None
                                and not n.rest
                                and not n.chord
                                and not any(not u.rest and u.on < n.on + n.dur and n.on < u.on + u.dur for u in up)
                            ):
                                keep.append(n)
                    low_notes = keep
                else:
                    low_notes = []
            grand = sum(
                1
                for p in parts
                for _ in range(
                    max([n.staff for _, _, ns in part_rows[id(p)][si] for n in ns] or [1])
                    if si < len(part_rows[id(p)])
                    else 0
                )
            )
            last = b
            for z in boxes[k + 1 : k + grand]:
                if z[1] - z[3] / 2 - (last[1] + last[3] / 2) < unit * 30:
                    last = z
            xs = [[n.x for n in ns if n.x is not None] for _, _, ns in row]
            L_, R_ = b[0] - b[2] / 2, b[0] + b[2] / 2
            ed = [L_]
            for j in range(len(row) - 1):
                a_ = max(xs[j], default=None)
                b_ = min((x for q in xs[j + 1 : j + 2] for x in q), default=None)
                ed.append(
                    max(
                        ed[-1],
                        b_ - unit * 1.5
                        if b_ is not None
                        else a_ + unit * 3
                        if a_ is not None
                        else ed[-1] + (R_ - ed[-1]) / (len(row) - j),
                    )
                )
            ed.append(max(R_, ed[-1]))
            for (_, me, _), xa, xb in zip(row, ed, ed[1:]):
                POS[id(me)] = (pn, int(stop), (xa / W, stop / H, xb / W, (last[1] + last[3] / 2) / H))
            zone = (sbot + unit * 0.5, low - unit * 0.5 if nxt else sbot + unit * 22)
            read_words(
                row,
                [n for n in notes if not n.rest],
                ocr,
                zone,
                (sbot, low),
                S,
                song,
                lambda t, y=int(stop), pn=pn: flags((pn, y, t)),
                used,
                low_notes,
                nxt,
                low_all,
            )
            read_chords(
                row,
                notes,
                ocr,
                (max(upp + unit * 2, stop - unit * 9), stop + unit * 0.6),
                S,
                song,
                lambda t, y=int(stop), pn=pn: flags((pn, y, t)),
                unit,
                pic,
                b[0] - b[2] / 2,
            )
            read_signs(
                row,
                b,
                gray,
                b[3] / 4 if b[3] < unit * 4.6 else unit,
                ocr,
                nxt if nxt and (len(parts) > 1 or any(n.staff == 2 for n in notes)) else None,
            )
    x = finish_xml(trees, song, info, flags, out)
    P = [p.findall("measure") for p in trees[0].findall("part")]
    top = [POS.get(id(m)) for m in P[0]] if P else []
    convert_pages.places = [top if len(q) == len(top) else [None] * len(q) for q in P]
    return x, rep


part_rows = {}
POS = {}  # POS: where a bar is on its page


def read_measure(me):
    ns = []
    t = F(0)
    div = None
    last = None
    for e in list(me):
        if e.tag is ET.Comment:
            continue
        if e.tag == "attributes" and e.find("divisions") is not None:
            _rm.div = int(e.find("divisions").text)
        d = F(int(e.findtext("duration") or 0), _rm.div)
        if e.tag == "backup":
            t -= d
        elif e.tag == "forward":
            t += d
        elif e.tag == "note":
            n = N()
            n.el = e
            n.me = me
            n.dur = d
            n.rest = e.find("rest") is not None
            n.grace = e.find("grace") is not None
            n.voice = int(e.findtext("voice") or 1)
            n.staff = int(e.findtext("staff") or 1)
            n.on = last.on if e.find("chord") is not None and last else t
            n.chord = e.find("chord") is not None
            n.x = n.y = None
            for c in e:
                if c.tag is ET.Comment and "imgpos" in (c.text or ""):
                    n.x, n.y = (float(v) for v in re.findall(r"-?[\d.]+", c.text)[:2])
            n.stop = any(q.get("type") == "stop" for q in e.findall("tie"))
            n.words = {}
            n.fill = []
            if not n.chord:
                t += d
                last = n
            ns.append(n)
    end = max([n.on + n.dur for n in ns] or [F(0)])
    for n in ns:
        n.end = end
    return ns


read_measure.div = 1

MISSED = {}
HIGH = {}  # bars left an octave above where they're printed


def level(parts):
    """the staves of a line have the same bars: a bar line homr did not see on one of them, or a bar it passed over"""
    R = [part_rows[id(p)] for p in parts]
    if len(R) < 2 or len({len(r) for r in R}) != 1:
        return
    span = lambda ns: max([n.on + n.dur for n in ns] or [F(0)])
    c = collections.Counter(span(ns) for r in R for q in r for _, _, ns in q if ns)
    if not c:
        return
    T = c.most_common(1)[0][0]
    if T <= 0:
        return
    at = lambda ns: min(
        [n.x for n in ns if n.x is not None and not n.rest] or [n.x for n in ns if n.x is not None] or [None],
        key=lambda v: 1e9 if v is None else v,
    )

    def write(me, V, div, before):
        """these notes, voice after voice, put in the bar after what it has at its start"""
        i = before
        t = F(0)

        def add(e):
            nonlocal i
            me.insert(i, e)
            i += 1

        def gap(tag, d):
            e = ET.Element(tag)
            ET.SubElement(e, "duration").text = str(int(d * div))
            add(e)

        for v, L in enumerate(V):
            if v and t:
                gap("backup", t)
                t = F(0)
            for n in L:
                if not n.chord and n.on > t:
                    gap("forward", n.on - t)
                    t = n.on
                add(n.el)
                if not n.chord:
                    t += n.dur

    for si in range(len(R[0])):
        most = max(len(r[si]) for r in R)
        full = next(r[si] for r in R if len(r[si]) == most)
        X = [at(ns) for _, _, ns in full]
        for p, r in zip(parts, R):
            q = r[si]
            while len(q) < most:
                long = [
                    k
                    for k, (_, _, ns) in enumerate(q)
                    if span(ns) >= T * 2 and all(n.on >= T or n.on + n.dur <= T for n in ns)
                ]
                if long:

                    def off(k):
                        ns = q[k][2]
                        Z = (
                            [at(z) for _, _, z in q[:k]]
                            + [at([n for n in ns if n.on < T]), at([n for n in ns if n.on >= T])]
                            + [at(z) for _, _, z in q[k + 1 :]]
                        )
                        return sum(abs(a - b) for a, b in zip(X, Z) if a is not None and b is not None)

                    k = min(long, key=off)
                    _, me, ns = q[k]
                    div = DIVS.get(id(me), 1)
                    b = ET.Element("measure", dict(me.attrib))
                    kids = list(me)
                    first = next(i for i, e in enumerate(kids) if e.tag in ("note", "backup", "forward"))
                    tail = [e for e in kids[first:] if e.tag not in ("note", "backup", "forward")]
                    for e in kids[first:]:
                        me.remove(e)
                    A = [n for n in ns if n.on < T]
                    B = [n for n in ns if n.on >= T]
                    for n in B:
                        n.on -= T
                        n.me = b
                    V = lambda L: [
                        [n for n in L if (n.staff, n.voice) == v] for v in dict.fromkeys((n.staff, n.voice) for n in L)
                    ]
                    write(me, V(A), div, first)
                    write(b, V(B), div, 0)
                    for e in tail:
                        b.append(e)
                    p.insert(list(p).index(me) + 1, b)
                    DIVS[id(b)] = div
                    NS[id(me)] = A
                    NS[id(b)] = B
                    for L in (A, B):
                        for n in L:
                            n.end = span(L)
                    q[k : k + 1] = [(0, me, A), (0, b, B)]
                    KEEP.append(b)
                else:
                    x = [at(ns) for _, _, ns in q]
                    cost = lambda k: sum(
                        abs(a - b) for a, b in zip(X[:k] + X[k + 1 :], x) if a is not None and b is not None
                    )
                    k = min(range(len(q) + 1), key=cost)
                    o = q[k - 1][1] if k else q[0][1]
                    div = DIVS.get(id(o), 1)
                    b = ET.Element("measure", dict(o.attrib))
                    if k == 0:  # what stands at the start of the line goes with its first bar
                        for e in [e for e in o if e.tag in ("print", "attributes")]:
                            o.remove(e)
                            b.append(e)
                    e = ET.SubElement(b, "note")
                    ET.SubElement(e, "rest", measure="yes")
                    ET.SubElement(e, "duration").text = str(int(T * div))
                    ET.SubElement(e, "voice").text = "1"
                    ET.SubElement(e, "staff").text = "1"
                    n = N()
                    n.el = e
                    n.me = b
                    n.dur = n.end = T
                    n.rest = True
                    n.grace = n.chord = n.stop = False
                    n.voice = n.staff = 1
                    n.on = F(0)
                    n.x = n.y = None
                    n.words = {}
                    n.fill = []
                    p.insert(list(p).index(o) + (1 if k else 0), b)
                    DIVS[id(b)] = div
                    NS[id(b)] = [n]
                    q.insert(k, (0, b, NS[id(b)]))
                    MISSED[id(b)] = 1
                    KEEP.append(b)
        for r in R:
            r[si][:] = [(i, me, ns) for i, (_, me, ns) in enumerate(r[si])]


KEEP = []

DEBUG = False


def ruled(gray, x0, x1, y0, y1, unit):
    """a dashed line runs over this place: that of an "8va", whose notes sound higher than printed"""
    if x1 - x0 < unit * 2 or y1 - y0 < unit:
        return False
    part = gray.crop((int(x0), int(max(y0, 0)), int(x1), int(y1))).point(lambda v: 255 if v < 150 else 0)
    w, h = part.size
    px = part.tobytes()
    rows = [px[y * w : y * w + w] for y in range(h)]
    dark = [r.count(255) / w for r in rows]
    k = max(2, round(unit * 0.45))
    for y in range(h - k):
        if dark[y] > 0.35 and max(dark[max(y - k, 0)], dark[y + k]) < 0.2:
            dashes = [len(d) for d in rows[y].split(b"\0") if d]
            gaps = [len(d) for d in rows[y].split(b"\xff") if d]
            # as many as fit, all short: neither a slur nor an ending's bracket
            if len(dashes) >= max(2, w / unit / 4) and max(dashes) < unit * 3 and max(gaps, default=0) < unit * 2.5:
                return True
    return False


def right_octave(row, heads, unit, base, mid, staff, gray):
    """bars homr heard an octave too high or too low, its own note heads being where they're printed: put back.
    One left higher than printed, for the line of an "8va" over it, is a place to check (HIGH)."""
    told = False
    L0 = "CDEFGAB"
    heads = [h for h in heads if abs(h[1] - (mid - (h[2] - 1 - 4) * unit / 2)) < unit * 1.5]
    for _, me, ns in row:
        mine = [n for n in ns if n.staff == staff and n.x is not None and not n.rest and not n.grace]
        if len(mine) < 3:
            continue

        def off(by):
            """how far the notes are from the nearest head, in steps"""
            far = []
            for n in mine:
                at = L0.index(n.el.findtext("pitch/step")) + 7 * (int(n.el.findtext("pitch/octave")) + by) - base
                far.append(min((abs(h[2] - 1 - at) for h in heads if abs(h[0] - n.x) < unit * 3), default=4))
            return statistics.mean(min(d, 4) for d in far)

        if off(0) > 2:
            by = min((1, -1), key=off)
            xs = [n.x for n in mine]
            if off(by) > 0.7:
                continue
            if by < 0 and ruled(gray, min(xs), max(xs) + unit, mid - unit * 11, mid - unit * 2.6, unit):
                if not told:
                    HIGH[id(me)] = 1
                told = True
                continue
            for n in mine:
                o = n.el.find("pitch/octave")
                o.text = str(int(o.text) + by)


def snap(ns, heads, unit, base=30, mid=None):
    """the exact place of each note, from the note heads seen on the picture: the whole line at once, all its voices together"""
    L0 = "CDEFGAB"
    st = lambda n: L0.index(n.el.findtext("pitch/step")) + 7 * int(n.el.findtext("pitch/octave")) - base
    if mid is not None:
        heads = [h for h in heads if abs(h[1] - (mid - (h[2] - 1 - 4) * unit / 2)) < unit * 1.5]  # those of this staff
    by = {}
    for n in ns:
        if n.staff == 1 and n.x is not None and not n.rest and not n.grace:
            by.setdefault((id(n.me), n.on), []).append(n)
    order = {}
    for n in ns:
        order.setdefault(id(n.me), len(order))
    G = [by[k] for k in sorted(by, key=lambda k: (order[k[0]], k[1]))]
    C = []
    for h in sorted(heads):
        if (
            C
            and h[0] - C[-1][0][0] < unit * (1.45 if any(abs(o[2] - h[2]) == 1 for o in C[-1]) else 0.8)
            and all(o[2] != h[2] for o in C[-1])
        ):
            C[-1].append(h)
        else:
            C.append([h])
    gx = [statistics.mean(n.x for n in g if not n.chord) if any(not n.chord for n in g) else g[0].x for g in G]
    cx = [statistics.mean(h[0] for h in c) for c in C]

    def cost(i, j):
        d = [min(abs(h[2] - 1 - st(n)) for h in C[j]) for n in G[i]]
        if min(d) > 1 or abs(gx[i] - cx[j]) > unit * 40:
            return 1e9
        more = max(0, len({h[2] for h in C[j]}) - len({st(n) for n in G[i]}))
        return sum((0, 3)[q] if q < 2 else 8 for q in d) / len(d) + more + min(((gx[i] - cx[j]) / unit) ** 2 / 16, 5)

    I, J = len(G), len(C)
    D = [[4.0 * j for j in range(J + 1)]] + [[1e9] * (J + 1) for _ in G]
    B = {}
    for i in range(1, I + 1):
        D[i][0] = D[i - 1][0] + 9
        B[i, 0] = "x"
        for j in range(1, J + 1):
            D[i][j], B[i, j] = min(
                (D[i][j - 1] + 4, "n"), (D[i - 1][j - 1] + cost(i - 1, j - 1), "m"), (D[i - 1][j] + 9, "x")
            )
    i, j = I, J
    at = {}
    got = set()
    lone = []
    while i or j:
        k = B[i, j] if i else "n"
        if k == "n":
            j -= 1
            lone.append((C[j], G[i - 1] if i else None, G[i] if i < I else None))
        elif k == "x":
            i -= 1
        else:
            i -= 1
            j -= 1
            for n in G[i]:
                h = min(C[j], key=lambda h: abs(h[2] - 1 - st(n)))
                at[id(n)] = h[0] if abs(h[2] - 1 - st(n)) < 2 else cx[j]
            got |= {id(h) for h in C[j]}
    for v in {(n.staff, n.voice) for n in ns if n.staff == 1}:
        L = [n for n in ns if (n.staff, n.voice) == v and n.x is not None and not n.chord and not n.rest]
        if not L:
            continue
        for n in L:
            n.step = st(n)
            n.raw = n.x
            n.seen = False
        for n in L:
            if id(n) in at:
                n.x = at[id(n)]
                n.seen = True
        for i, n in enumerate(L):  # one not seen stands between its neighbours
            if getattr(n, "seen", 0):
                continue
            lo = hi = i  # in a run of the same note, the widest gap is where it stands
            while lo and L[lo - 1].step == n.step and getattr(L[lo - 1], "seen", 0):
                lo -= 1
            while hi + 1 < len(L) and L[hi + 1].step == n.step and getattr(L[hi + 1], "seen", 0):
                hi += 1
            if hi > lo:
                xs = [o.x for o in L[lo : hi + 1] if o is not n]
                e = (
                    [L[lo - 1].x if lo else xs[0] - unit * 2]
                    + xs
                    + [L[hi + 1].x if hi + 1 < len(L) else xs[-1] + unit * 2]
                )
                if not lo:
                    e[0] = min(xs[0] - unit * 2, L[lo].raw * 2 - xs[0])  # the first of the line: where homr has it
                g = max(range(len(e) - 1), key=lambda k: e[k + 1] - e[k])
                xs.insert(g, (e[g] + e[g + 1]) / 2)
                for o, x in zip(L[lo : hi + 1], xs):
                    o.x = x
                    o.seen = True
                continue
            a = next((o for o in reversed(L[:i]) if getattr(o, "seen", 0)), None)
            b = next((o for o in L[i + 1 :] if getattr(o, "seen", 0)), None)
            if a and b:
                k = L.index(b) - L.index(a)
                n.x = a.x + (b.x - a.x) * (i - L.index(a)) / k
                if b.raw - a.raw > unit * 2 * k and a.raw < n.raw < b.raw:
                    n.x = (n.x + a.x + (b.x - a.x) * (n.raw - a.raw) / (b.raw - a.raw)) / 2
            else:
                g = [q.x - p.x for p, q in zip(L, L[1:]) if getattr(p, "seen", 0) and getattr(q, "seen", 0)]
                g = statistics.median(g) if g else unit * 4
                if a:
                    n.x = max(a.x + unit * 2 * (i - L.index(a)), n.raw + a.x - a.raw)
                elif b:
                    n.x = min(b.x - unit * 2 * (L.index(b) - i), n.raw + b.x - b.raw)
    return lone


def own_time(rows):
    """each bar's length, by its own time signature: {bar: beats}"""
    T = None
    out = {}
    for row in rows:
        for _, me, _ in row:
            for q in me.iter("time"):
                if q.findtext("beats"):
                    T = F(int(q.findtext("beats")) * 4, int(q.findtext("beat-type")))
            out[id(me)] = T
    return out


def missing(row, lone, unit, base, T, fifths, left, times):
    """a note homr left out or took for a rest: its head is on the page, and its bar is that much too short"""
    L0 = "CDEFGAB"
    done = []

    def pitch(ns, s, on):
        v = s + base
        st, oc = L0[v % 7], v // 7
        p = ET.Element("pitch")
        ET.SubElement(p, "step").text = st
        al = next(
            (
                n.el.findtext("pitch/alter") or "0"
                for n in reversed(ns)
                if n.on < on and n.el.findtext("pitch/step") == st and n.el.findtext("pitch/octave") == str(oc)
            ),
            None,
        )
        if al is None:
            al = (
                "1"
                if fifths > 0 and st in "FCGDAEB"[:fifths]
                else "-1"
                if fifths < 0 and st in "BEADGCF"[:-fifths]
                else "0"
            )
        if al != "0":
            ET.SubElement(p, "alter").text = al
        ET.SubElement(p, "octave").text = str(oc)
        return p

    for me in {id(m): m for _, m, _ in row}.values():
        ns = next(q for _, m, q in row if m is me)
        L = [l for l in lone if any(g and g[0].me is me for g in l[1:])]
        if not L or any(n.grace or n.staff != 1 for n in ns) or len({n.voice for n in ns}) != 1 or T is None:
            continue
        # A bar of another length: the C printed for 4/4 after a 3/4 bar isn't its fourth beat.
        if times.get(id(me)) not in (None, T):
            continue
        div = DIVS.get(id(me), 1)
        for C, a, b in L:
            if len({h[2] for h in C}) != 1:
                continue
            x = C[0][0]
            s = C[0][2] - 1
            if x < left + unit * (4 + 0.9 * abs(fifths)):
                continue
            got = max(n.on + n.dur for n in ns)
            same = a and b and a[0].me is b[0].me is me
            lo = a[0].on if a and a[0].me is me else F(-1)
            hi = b[0].on if b and b[0].me is me else F(99)
            r = [n for n in ns if n.rest and n.x is not None and lo < n.on < hi and abs(n.x - x) < unit * 1.2]
            if got == T and r:
                n = min(r, key=lambda n: abs(n.x - x))
                e = n.el
                k = list(e).index(e.find("rest"))
                e.remove(e.find("rest"))
                e.insert(k, pitch(ns, s, n.on))
                n.rest = False
                n.x = x
                done.append((me, "rest", x))
                continue
            d = T - got
            ty = next((k for k, v in TY.items() if v == d), None)
            if d <= 0 or ty is None or len(L) != 1:
                continue
            # after the note before it, and the rests that stand left of it
            k = next((i for i, n in enumerate(ns) if n.on > lo and (not n.rest or n.x is None or n.x > x)), len(ns))
            on = ns[k].on if k < len(ns) else got
            e = ET.Element("note")
            e.append(pitch(ns, s, on))
            ET.SubElement(e, "duration").text = str(int(d * div))
            ET.SubElement(e, "voice").text = str(ns[0].voice)
            ET.SubElement(e, "type").text = ty
            ET.SubElement(e, "staff").text = "1"
            if d * div != int(d * div):
                continue
            if k < len(ns):
                me.insert(list(me).index(ns[k].el), e)
            else:
                me.insert(list(me).index(ns[-1].el) + 1, e)
            n = N()
            n.el = e
            n.me = me
            n.dur = d
            n.rest = n.grace = n.chord = n.stop = False
            n.voice = ns[0].voice
            n.staff = 1
            n.on = on
            n.x = x
            n.y = C[0][1]
            n.words = {}
            n.fill = []
            for o in ns[k:]:
                o.on += d
            ns.insert(k, n)
            for o in ns:
                o.end = got + d
            done.append((me, "note", x))
    return done


def smooth(ns):
    """the places homr gives are rough: keep them in the order the notes are played"""
    for v in {(n.staff, n.voice) for n in ns}:
        L = [n for n in ns if (n.staff, n.voice) == v and n.x is not None and not n.chord]
        bl = []
        for n in L:
            n.nx = n.x
        for n in L:
            bl.append([n.x, [n]])
            while len(bl) > 1 and bl[-1][0] < bl[-2][0] + 6:
                b = bl.pop()
                a = bl.pop()
                g = a[1] + b[1]
                bl.append([sum(k.x for k in g) / len(g), g])
        for x, g in bl:
            if len(g) > 1:
                xs = sorted(k.x for k in g)
                w = max(xs[-1] - xs[0], 14 * (len(g) - 1))
                for i, k in enumerate(g):
                    k.nx = x - w / 2 + w * i / (len(g) - 1)
        for n in L:
            n.x = n.nx


def settle(ns, unit):
    """after the notes have found their heads: they stay there, and only the rests give way"""
    smooth([n for n in ns if not n.rest])
    for v in {(n.staff, n.voice) for n in ns}:
        L = [n for n in ns if (n.staff, n.voice) == v and n.x is not None and not n.chord]
        for i, n in enumerate(L):
            if not n.rest:
                continue
            n.rx = n.x
            a = L[i - 1].x if i else None
            k = next((j for j in range(i + 1, len(L)) if not L[j].rest), None)
            b = L[k].x if k is not None else None
            lo = a + unit if a is not None else -1e9
            hi = b - unit * (k - i) if b is not None else 1e9
            if lo > hi:
                n.x = (a + b) / 2 if a is not None and b is not None else n.x
            else:
                n.x = min(max(n.x, lo), hi)


def printed(t, d, D, end, seen):
    """a verse or an address printed as text under the music: whole words, not cut for singing (d, D: from the row above, from the staff; a staff is 23 high)"""
    if D < 28 or not end and not seen:
        return False
    if re.search(r"\b(D-)?\d{5}\b|Allemagne|guitare|capo", t, re.I):
        return True
    w = re.findall(r"[^\W\d_]+", t)
    many = sum(len(syllables(q)) > 1 for q in w)
    cut = len(re.findall("[-–—一]", t))
    return many > 1 and cut * 2 < many or end and d > 18 and not cut and (len(w) > 4 or many > 0)


def sung(t, song):
    """text that is made of words of this song: its syllables [text, start, end, the word goes on], or None"""
    if not song:
        return None
    if not hasattr(song, "all"):
        w = "".join((" " if i in song.starts else "") + ch for i, ch in enumerate(song.chars))
        song.all = {"".join(f for ch in q for f in fold(ch) if f.isalnum()) for q in re.split(r"[^\w'’]+", w)} | {
            "".join(f for ch in q for f in fold(ch) if f.isalnum()) for q in re.split(r"[^\w]+", w)
        }
        song.all.discard("")
    T = [(m[0], m.start(), m.end()) for m in re.finditer(r"[^\W_]+(?:['’][^\W_]+)*['’]?", t)]
    fl = lambda q: "".join(f for ch in q for f in fold(ch) if f.isalnum())
    out = []
    i = 0
    while i < len(T):
        for n in range(min(6, len(T) - i), 0, -1):
            w = "".join(fl(q[0]) for q in T[i : i + n])
            if (
                w in song.all
                or n > 1
                and len(w) > 5
                and "-" in t[T[i][2] : T[i + n - 1][1]]
                and difflib.get_close_matches(w, song.all, 1, 0.85)
            ):
                break
        else:
            return None
        for k in range(n):
            q = T[i + k]
            e = q[2]
            while e < len(t) and t[e] in ",.;:!?…»)":
                e += 1
            out.append([t[q[1] : e], q[1], e, k < n - 1])
        i += n
    return out


def read_words(row, notes, ocr, zone, gap, S, song, warn, used, lows, nxt, low_all=()):
    sing_ = None
    line = []
    for n in sorted((n for n in notes if n.staff == 1 and not n.grace and not n.chord), key=lambda n: (n.voice, n.x)):
        if not any(
            o.voice != n.voice
            and (
                abs(o.x - n.x) * S < 4.5
                or o.me is n.me
                and o.on < n.on + n.dur
                and n.on < o.on + o.dur
                and abs(o.x - n.x) * S < 9
            )
            or (o.me is n.me and o.on == n.on)
            for o in line
        ):
            line.append(n)
    sing = sorted(
        [n for n in line if not n.stop]
        + [
            n
            for n in lows
            if not n.stop and n.voice == min(k.voice for k in lows) and not any(abs(o.x - n.x) * S < 5 for o in line)
        ],
        key=lambda n: n.x,
    )
    for n in line + [n for n in sing if n not in line]:
        q = n.el.findall("notations/slur")
        st = any(z.get("type") == "start" for z in q)
        en = any(z.get("type") == "stop" for z in q)
        n.inslur = 5 if en or n.stop else 0
    for n in low_all:
        n.inslur = getattr(n, "inslur", 0)
    B = [b for b in ocr if zone[0] < (b["y0"] + b["y1"]) / 2 < zone[1] and re.search(r"[^\W\d_]", b["t"])]
    B = [b for b in B if not b.get("english")]
    piano_ = any(
        re.fullmatch(r"\W*(piano|intro(duction)?|instrumental)\W*", b["t"], re.I)
        for b in ocr
        if 0 < b["y0"] < gap[1] and abs((b["y0"] + b["y1"]) / 2 - gap[0]) < 100 / S
    )
    B = [
        b
        for b in B
        if not re.fullmatch(
            r"\W*((piano|intro(duction)?|instrumental|couplets?|refrains?|strophes?|pour encha[iîf]ner|canon[\W\d]*|ra[il]{0,2}l\.?|rit\.?|finale?)\W*)+",
            b["t"],
            re.I,
        )
        and not re.match(r"\W*pour la guitare", b["t"], re.I)
    ]
    chordy = lambda t: (
        (
            lambda q: (
                bool(q)
                and any(aschord(x[0]) for x in q)
                and all(
                    aschord(x[0]) or DIR.fullmatch(x[0].strip()) or guess(x[0], song) or re.fullmatch(r"[\W\d]*", x[0])
                    for x in q
                )
            )
        )(split_chords(dict(t=t, x0=0, x1=100, w=[])))
        or bool(guess(t, song) and not re.search("[a-zé]{4}", t))
        or bool(
            re.fullmatch(
                r"(?:\s*(?:(?:Do|R[ée]|Mi|Fa|Sol|La|Si)[#b♯♭]?\s*(?:maj|m|sus|dim)?\s*[\d]*(?:/\w+[#b]?)?|m|[\d'´`.]|FINE?))+\s*",
                t,
            )
        )
        and len(re.findall("Do|R[ée]|Mi|Fa|Sol|La|Si", t)) > 0
    )
    if not song:
        B = [b for b in B if not (aschord(b["t"]) or chordy(b["t"])) or re.fullmatch(r"\W*(La|Si)\W*", b["t"])]
    if song:
        B = [
            b
            for b in B
            if not aschord(b["t"])
            and not chordy(b["t"])
            and not re.match(
                r"\s*(D\.? ?[SC]\.?( |$|al)|FINE?\b|REFRAIN|CODA|((\d\w*|derni[èe]re) fois )?al Coda)", b["t"], re.I
            )
            and not re.search(
                r"©|copyright|www\.|\bLTC\b|Tous droits|Utilis[ée] avec|(19|20)\d\d|Dassault|F-34|JEM", b["t"], re.I
            )
        ]
    for b in ocr:  # D.C. al Fine written under the staff
        if zone[0] < (b["y0"] + b["y1"]) / 2 < min(zone[1], gap[0] + 110 / S) and re.match(
            r"\s*D\.? ?[SC]\.?(?= |$|al)", b["t"]
        ):
            c = [
                me
                for _, me, ns in row
                if any(q.x is not None for q in ns) and min(q.x for q in ns if q.x is not None) - 25 <= b["x0"]
            ]
            if c:
                read_chords.dirs.append((c[-1], b["t"].strip()))
                read_signs.under.append((read_chords.dirs[-1], row))
    dashes = [b for b in ocr if zone[0] < (b["y0"] + b["y1"]) / 2 < zone[1] and re.fullmatch(r"[-–—一_. ]+", b["t"])]
    rows = []
    for b in sorted(B, key=lambda b: (b["y0"] + b["y1"]) / 2):
        c = (b["y0"] + b["y1"]) / 2
        h = b["y1"] - b["y0"]
        if rows and abs(c - rows[-1][0]) < 0.45 * max(h, 20):
            rows[-1][1].append(b)
        else:
            rows.append([c, [b]])
    for b in dashes:
        c = (b["y0"] + b["y1"]) / 2
        r = min(rows, key=lambda r: abs(r[0] - c), default=None)
        if r and abs(r[0] - c) < 14:
            r[1].append(dict(b, t="-", w=[], s=1))
    spans = []
    vn = 0
    lost = 0
    left_out = []
    unsure = []
    low_ = gap[1]
    below = 0
    prev_ = gap[0]
    for c, bs in rows:
        if song and len(bs) > 1:
            keep = [
                b
                for b in bs
                if b["s"] > 0.9
                or locate("".join(f for l in letters(b) for f in fold(l[0]) if f.isalnum()), song)[1] > 0.7
            ]
            if keep and len(keep) < len(
                bs
            ):  # what can't be recognised stays when it stands between words that can, or is a last syllable
                x0 = min(b["x0"] for b in keep)
                x1 = max(b["x1"] for b in keep)
                stay = [
                    b
                    for b in bs
                    if b in keep
                    or x0 < b["x0"] < x1
                    or b["x0"] >= x1
                    and len(re.findall(r"[^\W\d_]", b["t"])) > 3
                    and sung(b["t"], song)
                    or b["x0"] >= x1
                    and re.fullmatch(r"\s*[^\W\d_]{1,3}\s*[-–—]\s*", b["t"])
                ]
                left_out += [
                    b["t"] for b in bs if b not in stay and b["s"] > 0.7 and len(re.findall(r"[^\W\d_]", b["t"])) > 1
                ]
                bs = stay
        L = [l for b in sorted(bs, key=lambda b: b["x0"]) for l in letters(b)]
        t_ = "".join(l[0] for l in L)
        for m in reversed(
            list(
                re.finditer(
                    r"(?<!\w)\d\s?\)|^\W*(?:[Cc]anon|Finale?)\b|(?<=[.,;!?]\s)\s*[bcd]\s?\.\s?(?=[A-ZÀ-Ý])|(?<=[.,;!?])[bcd]\s?\.\s?(?=[A-ZÀ-Ý])|\*",
                    t_,
                )
            )
        ):
            del L[m.start() : m.end()]  # the numbers and letters of a canon
        t_ = "".join(l[0] for l in L)
        m = re.match(r"\W*[a-f]\s?\.\s*(?=[A-ZÀ-Ý])", t_)
        if m:
            L = L[m.end() :]
        if not L:
            continue
        F_ = [(f, i) for i, (ch, a, b) in enumerate(L) for f in fold(ch) if f.isalnum()]
        raw = "".join(L_[0] for L_ in L).strip()
        if below or printed(raw, (c - prev_) * S, (c - gap[0]) * S, not nxt, prev_ > gap[0]):
            below += 1
            continue
        prev_ = c
        lab = re.match(
            r"\W*((\d\w*|[1lI]\s?er|et)\W+)*((couplet|refrain|strophe|verset|pont|coda|ref|tous|solo|hommes|femmes)s?\b\W*?)+(\d\s*)?([:.*]|(?=\s*\d\s*\.))[\s*:]*",
            "".join(l[0] for l in L),
            re.I,
        )
        if lab and lab.end() < len(L):
            L = L[lab.end() :]
            F_ = [(f, i) for i, (ch, a, b) in enumerate(L) for f in fold(ch) if f.isalnum()]
            raw = "".join(L_[0] for L_ in L).strip()
        num = re.match(r"\s*(\d)\s*[.)]?\s*(?=[^\W\d])", "".join(l[0] for l in L))
        skip = 0
        if num:
            skip = num.end()
            F_ = [f for f in F_ if f[1] >= skip]
        if len(F_) < 2 or len(F_) < 4 and (vn or min(b["s"] for b in bs) < 0.9):
            continue
        last_ = locate.last.get(int(num[1]) if num else vn + 1) if not num else None
        m, sure = locate("".join(f for f, _ in F_), song, last_) if song else ({}, 0)
        if len(F_) < 9 and sure < 0.8 and song:
            sure = 0
            m = {}
        if sure < 0.6:
            if sum(b["s"] for b in bs) / len(bs) < 0.85 or len(F_) < 6 and song:
                if nxt and len(F_) > 3:
                    left_out.append(raw[:40])
                continue
            if song and c > low_ - 31 / S:
                continue
            if (
                song
                and vn
                and not re.search("[-–—一]", raw)
                and len(re.findall(r"[^\W\d_]{3,}", raw)) > 2
                and any(len(syllables(w)) > 1 for w in re.findall(r"[^\W\d_]+", raw))
            ):
                below += 1
                continue  # a remark, not a verse
            if song:
                unsure.append(raw[:40])
        vn += 1
        n_ = int(num[1]) if num else vn
        if sure >= 0.6:
            locate.last[n_] = max(m.values()) + 1
        else:
            locate.last.pop(n_, None)
        # the letters as the song has them, at the place the picture has them
        syl = []
        if sure >= 0.6:
            idx = [(song.at[j], L[F_[i][1]], F_[i][1]) for i, j in sorted(m.items())]
            seq = []
            for k, (p, l, li) in enumerate(idx):
                if seq and p <= seq[-1][0]:
                    seq[-1][2] = l[2]
                    seq[-1][3] = li
                    continue
                if seq:  # letters the picture lost
                    q0, x0, x1, l0 = seq[-1]
                    miss = list(range(q0 + 1, p))
                    have = (
                        sum(1 for _, z in F_ if l0 < z < li)
                        if not any(L[z][0].isspace() for z in range(l0 + 1, li)) or L[l0 + 1][0] != " " and False
                        else sum(1 for _, z in F_ if l0 < z < li)
                    )
                    let = 0
                    mw = [t for t in miss if t in song.starts]
                    if not mw and p not in song.starts:
                        have = 99  # inside one word: all its letters
                    elif (
                        mw and p in song.starts and mw[0] == miss[0]
                    ):  # whole words: when notes stand there with nothing under them
                        wd = [
                            w_
                            for w_ in re.split(
                                r"[^\w'’]+", "".join((" " if t in song.starts else "") + song.chars[t] for t in miss)
                            )
                            if w_
                        ]
                        if len(miss) < 12 and 0 < sum(len(syllables(w_)) for w_ in wd) <= sum(
                            1 for n in sing if x1 + 2 / S < n.x < l[1] - 5 / S and not n.inslur
                        ):
                            have = 99
                    for t, z in enumerate(miss):
                        if song.chars[z].isalnum():
                            let += 1
                            if let > have:
                                miss = miss[:t]
                                break
                    if p not in song.starts and (
                        not miss or miss[-1] != p - 1
                    ):  # the start of a word is never left out
                        w0 = max(t for t in song.starts if t < p)
                        if w0 > (miss[-1] if miss else q0) and p - w0 < 4:
                            miss += list(range(w0, p))
                    if 0 < len(miss) < 14:
                        u = (l[1] - x1) / (len(miss) + 1)
                        seq += [[q, x1 + u * i, x1 + u * (i + 1), l0] for i, q in enumerate(miss)]
                seq.append([p, l[1], l[2], li])
            # the end of the last word, and the start of the first
            end_ = seq[-1][3]
            last = max(i for _, i in F_)
            q = seq[-1][0] + 1
            extra = sum(1 for _, i in F_ if i > seq[-1][3])
            while extra and q < len(song.chars) and q not in song.starts:
                if fold(song.chars[q]).isalnum():
                    extra -= 1
                seq.append([q, seq[-1][2], seq[-1][2] + 6, last])
                q += 1
            dash = {i for i, l in enumerate(L) if l[0] in "-–—一"}
            read_words.where.append((id(row[0][1]), seq, [n.x for n in sing]))
            cur = None
            for k, (p, a, b, li) in enumerate(seq):
                newword = p in song.starts
                cut = k and (any(d in dash for d in range(seq[k - 1][3] + 1, li)) or (a - seq[k - 1][2]) * S > 10 and L[li - 1][0] != "(")
                if cur is None or newword or cut:
                    if cur is not None and not newword and song.chars[p] != "-":
                        cur["go"] = True
                    cur = dict(t="", a=a, b=b, go=False, ext=False)
                    syl.append(cur)
                ch = song.chars[p]
                pic = L[li][0]
                printed_ = ch.isalpha() and fold(ch) == fold(pic)
                if printed_:
                    ch = ch.upper() if pic.isupper() else ch.lower()
                if not ch.isalnum() and ch not in "'’-":
                    ch = ""
                if printed_ and li and L[li - 1][0] == "(":  # brackets as printed: comm(e)
                    ch = "(" + ch
                cur["t"] += ch
                if (k == len(seq) - 1 or seq[k + 1][3] > li) and (k == len(seq) - 1 or seq[k + 1][0] in song.starts):
                    for z in range(li + 1, min(li + 4, len(L))):
                        if L[z][0] in ",.;:!?…»)":
                            cur["t"] += L[z][0]
                        elif L[z][0] != " ":
                            break
                cur["b"] = max(b, cur["b"])
            if sum(b_["b"] - b_["a"] for b_ in syl) == 0:
                continue
            tail = [
                m_
                for m_ in re.finditer(r"[^\s]+", "".join(l[0] for l in L))
                if m_.start() > end_ and len(re.findall(r"[^\W\d_]", m_[0])) > 1
            ]
            fl = lambda t: "".join(f for ch in t for f in fold(ch) if f.isalnum())
            if syl and tail and fl(syl[-1]["t"]).endswith(fl(tail[0][0])):
                syl += [dict(t=q[0], a=L[q.start()][1], b=L[q.end() - 1][2], go=False, ext=False) for q in tail[:1]]
                tail = tail[1:]
            if tail and song:  # the words sung once more, in a second ending
                a_ = tail[0].start()
                w_ = sung("".join(l[0] for l in L)[a_:], song)
                if w_ and sum(len(q[0]) for q in w_) > 3:
                    syl += [dict(t=q[0], a=L[a_ + q[1]][1], b=L[a_ + q[2] - 1][2], go=q[3], ext=False) for q in w_]
                    tail = []
            if tail and nxt and song and sum(len(fl(q[0])) for q in tail) > 3:
                left_out.append(" ".join(q[0] for q in tail)[:40])
            # dash read as part of the row's end: the word goes on in the next line
            if (
                syl
                and seq[-1][0] + 1 < len(song.chars)
                and L
                and any(d > seq[-1][3] for d in dash)
                and syl[-1]["t"][-1:].isalpha()
            ):
                syl[-1]["go"] = True
        else:
            for w in re.split(r"\s+", "".join(l[0] for l in L[skip:])):
                pass
            i = skip
            cur = None
            for ch, a, b in L[skip:]:
                if ch.isspace():
                    cur = None
                    continue
                if ch in "-–—一":
                    if syl:
                        syl[-1]["go"] = True
                    cur = None
                    continue
                if ch == "_":
                    cur = None
                    continue
                if cur is None:
                    cur = dict(t="", a=a, b=b, go=False, ext=False)
                    syl.append(cur)
                cur["t"] += ch
                cur["b"] = b
        for q in syl:
            if q["t"].endswith("-"):
                q["t"] = q["t"][:-1]
                q["go"] = True
        syl = [s for s in syl if re.search(r"\w", s["t"])]
        for i in range(len(syl) - 2, -1, -1):  # t + é: one syllable, its letters far apart
            if (
                syl[i]["go"]
                and not re.search(r"[aeiouy'’]", fold(syl[i]["t"]))
                and syl[i]["t"].isalpha()
                and (syl[i + 1]["a"] - syl[i]["b"]) * S < 12
            ):
                syl[i + 1]["t"] = syl[i]["t"] + syl[i + 1]["t"]
                syl[i + 1]["a"] = syl[i]["a"]
                del syl[i]
        if sing_ is None:
            sing_ = sing
        sing = sing_
        under = False
        if (
            syl and sing and len(low_all) > 1 and len(syl) > 3 and not num
        ):  # words of the lower staff, when it sings something else
            fit = lambda N_: (
                place(syl, N_, S),
                sum(min(60, abs((q["a"] + q["b"]) / 2 - q["e"].x) * S) if q.get("e") else 60 for q in syl),
            )[1]
            A_ = fit(sing)
            B_ = fit(low_all)
            if DEBUG and A_ > 100 and B_ < A_ * 0.55:
                print(
                    "LOW",
                    round(A_),
                    round(B_),
                    len(syl),
                    n_,
                    sum(1 for q in syl if not q.get("e")),
                    len(sing),
                    len(low_all),
                    [q["t"] for q in syl][:9],
                )
            if A_ > max(100, 10 * len(syl)) and B_ < A_ * 0.55:
                sing = low_all
                under = True
                n_ = 1
                vn -= 1
        if not syl or not sing:
            lost += len(syl)
            continue
        place(syl, sing, S)
        syl2 = []
        at = [sing.index(q["e"]) if q.get("e") else None for q in syl]
        for i, q in enumerate(syl):
            p = syllables(q["t"]) if at[i] is not None else [q["t"]]
            j = next((v for v in at[i + 1 :] if v is not None), len(sing))
            free = 0
            if at[i] is not None:
                for z in sing[at[i] + 1 : j]:
                    if z.inslur or z.x - q["a"] > 80 / S * len(p):
                        break
                    free += 1
                bk = next((v for v in reversed(at[:i]) if v is not None), -1)
                before = sum(1 for z in sing[bk + 1 : at[i]] if not z.inslur and q["a"] - 5 / S < z.x + 3 / S)
                free += before
            if len(p) > 1 and free:
                k = min(len(p), free + 1)
                p = ["".join(p[: len(p) - k + 1])] + p[len(p) - k + 1 :]
                u = (q["b"] - q["a"]) / len(q["t"])
                x = q["a"]
                for r, z in enumerate(p):
                    syl2.append(dict(t=z, a=x, b=x + u * len(z), go=r < len(p) - 1 or q["go"], ext=False, ruled=r > 0))
                    x += u * len(z)
            else:
                syl2.append(q)
        syl = syl2
        lost += place(syl, sing, S)
        prev = None
        loose = 0
        for i, q in enumerate(syl):
            if q.get("e") is not None:
                continue
            lo = next((z["e"].x for z in reversed(syl[:i]) if z.get("e") is not None), -1e9)
            hi = next((z["e"].x for z in syl[i + 1 :] if z.get("e") is not None), 1e9)
            c = [
                n
                for n in line
                if n.stop
                and lo < n.x < hi
                and n_ not in n.words
                and min(abs((q["a"] + q["b"]) / 2 - n.x), abs(q["a"] - n.x)) * S < 7
            ]
            if c:
                q["e"] = min(c, key=lambda n: abs((q["a"] + q["b"]) / 2 - n.x))
        for i in range(len(syl) - 1, 0, -1):  # the last letters of a word
            if syl[i].get("e") is None and syl[i - 1]["go"] and not re.search(r"[aeiouy'’\d]", fold(syl[i]["t"])):
                syl[i - 1]["t"] += syl[i]["t"]
                syl[i - 1]["go"] = syl[i]["go"]
                del syl[i]
        if song and sung("", song) is not None:
            fl_ = lambda t: "".join(f for ch in t for f in fold(ch) if f.isalnum())
            for i in range(len(syl) - 1, 0, -1):  # e + s: es
                if (
                    syl[i].get("e") is None
                    and len(syl[i]["t"]) < 3
                    and len(syl[i - 1]["t"]) < 3
                    and not re.search(r"[aeiouy'’\d]", fold(syl[i]["t"]))
                    and fl_(syl[i - 1]["t"] + syl[i]["t"]) in song.all
                ):
                    syl[i - 1]["t"] += syl[i]["t"]
                    syl[i - 1]["go"] = syl[i]["go"]
                    del syl[i]
        syl = [
            q for i, q in enumerate(syl) if q.get("e") is not None or re.search(r"[aeiouy'’\d]", fold(q["t"]))
        ]  # a stroke read as a letter
        for i, q in enumerate(
            syl
        ):  # as many notes without words as syllables without a note, between two that are sure
            if q.get("e") is not None:
                continue
            quiet = bool(
                q.get("ruled")
                and syl[i - 1]["go"]
                and not q["go"]
                and re.fullmatch(r"[^aeiouyàâéèêîôû]{0,3}e(s|nt)?[.,;:!?…»)]*", q["t"])
            )  # a last e: only where a note really stands
            done = False
            for n in range(1, 5):
                for l in range(max(0, i - n + 1), i + 1):
                    h = l + n
                    if (
                        done
                        or h > len(syl)
                        or l
                        and syl[l - 1].get("e") is None
                        or h < len(syl)
                        and syl[h].get("e") is None
                        or not l
                        and h == len(syl)
                    ):
                        continue
                    x0 = syl[l - 1]["e"].x if l else syl[l]["a"] - 40 / S
                    x1 = syl[h]["e"].x if h < len(syl) else syl[h - 1]["b"] + 40 / S
                    N_ = [z for z in sing if x0 < z.x < x1 and not z.inslur and n_ not in z.words]
                    if len(N_) == n and not (
                        any(abs((o["a"] + o["b"]) / 2 - z.x) * S > (12 if quiet else 1e9) for z, o in zip(N_, syl[l:h]))
                    ):
                        for z, o in zip(syl[l:h], N_):
                            z["e"] = o
                        done = True
        for i, s in enumerate(syl):
            e = s.get("e")
            if (
                i == 0
                and n_ > 1
                and not num
                and spans
                and e is not None
                and e.x > max((n.x for n in sing if n.words), default=1e9)
            ):
                n_ = min(q[0] for q in spans)
                vn -= 1  # the same words going on, printed a little lower
            if e is None:
                if prev is None:
                    loose += 1
                    continue
                mute = (
                    re.fullmatch(r"[^\W\d_aeiouy]{1,2}['’]", s["t"].lower())
                    or prev["go"]
                    and not s["go"]
                    and re.fullmatch(r"[^aeiouyàâéèêîôû]{0,3}e(s|nt)?[.,;:!?…»)]*", s["t"])
                )
                prev["t"] += ("" if prev["go"] else " ") + s["t"]
                prev["go"] = s["go"]
                loose += 0 if mute else 1
                continue
            s["cont"] = i > 0 and syl[i - 1]["go"] or i == 0 and bool(re.match(r"\s*[-–—一]", raw))
            e.words[n_ if n_ not in e.words else max(e.words) + 1] = s
            prev = s
        lost = loose if loose > 1 else 0
        if DEBUG and loose:
            print(
                "LOOSE",
                n_,
                [
                    (
                        q["t"] + ("-" if q["go"] else ""),
                        round(q["a"]),
                        round(q["b"]),
                        round(q["e"].x) if q.get("e") else None,
                    )
                    for q in syl
                ],
                "NOTES",
                [(round(n.x), n.inslur, n.stop) for n in line],
            )
        if loose:
            warn(
                f'verse {n_}: {loose} more syllable(s) than notes, near "'
                + " ".join(q["t"] for q in syl if q.get("e") is None)[:30]
                + '"'
            )
        lost = 0
        if under:
            read_words.low.append(low_all)
            read_words.over[id(low_all)] = sing_
            continue
        spans.append((n_, syl, sure >= 0.6 and (seq[0][0], seq[-1][0])))
    if sing_ is not None:
        sing = sing_
    if any(n.stop and n.words for n in line):
        sing = sorted(
            sing + [n for n in line if n.stop and n.words and n not in sing], key=lambda n: n.x
        )  # dashed ties: some verses sing the second note
    read_words.rows.append((row, sing, S, warn, spans))
    read_words.piano.append(piano_)
    read_words.bare.append(not rows)
    left_out = [
        t
        for t in left_out
        if not re.fullmatch(
            r"\W*((1er|1re|[2-9]\s?[èe]me|derni[èe]re|et|fois|refrain|couplet|solo|trio|duo|tous|ref|pont|fl[uû]te|voix|hommes|femmes|I{1,3}|x|X|ah|ouh|h[uo]m+)\W*)+",
            t,
            re.I,
        )
    ]
    if below:
        warn("verses or other text printed under the music, left out")
    left_out = [
        t
        for t in left_out
        if not all(
            re.fullmatch(
                r"[A-ZÉ\W\d]*|[pmfsb\W\d]+|D\.?[CS]\.?|al|(Do|R[ée]|Mi|Fa|So|La|Si)[^aeiouéè]{0,2}([#b\d/]\S{0,5})?", w
            )
            for w in re.split(r"\s+", t.replace("_", " ").strip())
        )
    ]  # pieces of chords, p, mf
    if left_out:
        warn("text not recognised, left out: " + " / ".join(left_out))
    if unsure:
        warn("words not found in the ChordPro file, kept as read: " + " / ".join(unsure))


read_words.where = []
read_words.rows = []
read_words.piano = []
read_words.bare = []
read_words.low = []
read_words.over = {}


def go_on(song):
    """a word cut by the end of a line, its dash not read: the next line starts with the rest of it"""
    R = read_words.rows
    for (_, _, _, _, here), (_, _, _, _, below) in zip(R, R[1:]):
        for n, syl, at in here:
            after = next((q for q in below if q[0] == n and q[2]), None)
            if not at or not after or not syl or not after[1]:
                continue
            first, last = after[1][0], syl[-1]
            between = range(at[1] + 1, after[2][0] + 1)
            if (
                not last["go"]
                and last["t"][-1:].isalpha()
                and between
                and not any(p in song.starts for p in between)
                and all(song.chars[p] == "-" for p in between[:-1])
            ):
                last["go"] = first["cont"] = True


def fill(song):
    """words that could not be read between two lines that could"""
    R = read_words.rows
    done_ = set()
    done_ = {id(n) for L in read_words.low for n in L if n.words}
    for k, (row, sing, S, warn, spans) in enumerate(R):
        one = [q for q in spans if q[2]]
        if song and len(one) <= 1:
            pv = [q for q in R[k - 1][4] if q[2]] if k else []
            nx = [q for q in R[k + 1][4] if q[2]] if k + 1 < len(R) else []
            a = one[0][2][1] + 1 if one else pv[0][2][1] + 1 if len(pv) == 1 else None
            b = nx[0][2][0] if nx else len(song.chars)
            done = [i for i, n in enumerate(sing) if n.words]
            free = [n for n in sing[done[-1] + 1 if done else 0 :] if not n.inslur]
            if a is not None and 1 < b - a < 90 and len(free) > 1 and not any(True for q in one if one[0][0] > 1):
                syl = []
                w = ""
                for p in range(a, b):
                    if (p in song.starts or song.chars[p] == "-") and w:
                        syl.append(w)
                        w = ""
                    w += song.chars[p] if song.chars[p] != "-" else ""
                if w:
                    syl.append(w)
                out = []
                for w in syl:
                    z = syllables(w)
                    out += [dict(t=t, go=i < len(z) - 1, ext=False, cont=i > 0) for i, t in enumerate(z)]
                if abs(len(out) - len(free)) <= max(1, len(free) // 4):
                    for n, w in zip(free, out):
                        n.words[1] = w
                    warn("words not readable on the picture, taken from the ChordPro file: " + " ".join(syl)[:60])
        if song and one and one[0][2]:  # a syllable or two lost before the first word read
            pv = [q for q in R[k - 1][4] if q[2] and q[0] == one[0][0]] if k else []
            a = pv[0][2][1] + 1 if pv else 0 if not k else None
            b = one[0][2][0]
            v = one[0][0]
            i0 = next((i for i, n in enumerate(sing) if v in n.words), 0)
            free = [n for n in sing[:i0] if not n.inslur]
            tail = (
                [
                    n
                    for n in R[k - 1][1][
                        max((i for i, n in enumerate(R[k - 1][1]) if v in n.words), default=len(R[k - 1][1])) + 1 :
                    ]
                    if not n.inslur
                ]
                if k
                else []
            )
            if (
                a is not None and 0 < b - a < 7 and not free and tail and b not in song.starts
            ):  # the end of the line before: the word goes on here
                w = "".join(c for c in song.chars[a:b] if c != "-").strip()
                if a in song.starts and w and len(syllables(w)) == 1:
                    q = dict(t=w, go=True, ext=False, cont=False)
                    tail[0].words[v] = q
                    ET.SubElement(tail[0].el, "lyric", number=str(v))
                    ly = tail[0].el.findall("lyric")[-1]
                    ET.SubElement(ly, "syllabic").text = "begin"
                    ET.SubElement(ly, "text").text = w
                    sing[i0].words[v]["cont"] = True
            if (
                a is not None
                and 0 < b - a < 14
                and not free
                and 0 < len(tail) < 4
                and a in song.starts
                and b in song.starts
            ):  # words lost at the end of the line before
                out = []
                cuts = [p for p in range(a + 1, b) if p in song.starts]
                p0 = a
                for p in cuts + [b]:
                    z = syllables("".join(c for c in song.chars[p0:p] if c != "-").strip())
                    out += [
                        dict(t=t, go=i < len(z) - 1, ext=False, cont=i > 0)
                        for i, t in enumerate(z)
                        if re.search(r"\w", t)
                    ]
                    p0 = p
                if len(out) == len(tail) and not any(v in n.words for n in tail):
                    for n, w_ in zip(tail, out):
                        n.words[v] = w_
                        ly = ET.SubElement(n.el, "lyric", number=str(v))
                        ET.SubElement(ly, "syllabic").text = (
                            ("middle" if w_["go"] else "end") if w_["cont"] else ("begin" if w_["go"] else "single")
                        )
                        ET.SubElement(ly, "text").text = w_["t"]
                    warn(
                        "words not readable on the picture, taken from the ChordPro file: "
                        + " ".join(o["t"] for o in out)
                    )
            if a is not None and 0 < b - a < 30 and free:
                w = "".join(song.chars[a:b])
                cuts = [p for p in range(a + 1, b) if p in song.starts]
                out = []
                p0 = a
                for p in cuts + [b]:
                    z = syllables("".join(c for c in song.chars[p0:p] if c not in "-"))
                    mid = p not in song.starts
                    out += [
                        dict(t=t, go=i < len(z) - 1 or mid, ext=False, cont=i > 0)
                        for i, t in enumerate(z)
                        if re.search(r"\w", t)
                    ]
                    p0 = p
                fl = lambda L: "".join(f for t in L for ch in t for f in fold(ch) if f.isalnum())
                there = [w_["t"] for n in sing[: i0 + 1] for v_, w_ in sorted(n.words.items()) if v_ != v]
                if out and fl(o["t"] for o in out) in fl(there):  # already there, from another row
                    for v_ in {x for n in sing for x in n.words} - {
                        v
                    }:  # that row stops where this one starts: one verse, printed at two heights
                        at = [i for i, n in enumerate(sing) if v_ in n.words]
                        if at[-1] < i0 and fl(o["t"] for o in out) in fl(sing[i].words[v_]["t"] for i in at):
                            for i in at:
                                sing[i].words[v] = sing[i].words.pop(v_)
                elif 0 < len(out) <= len(free) and (b - a < 14 or len(out) == len(free)):
                    for n, w_ in zip(free[-len(out) :], out):
                        n.words[v] = w_
                        n.fill = [*n.fill, w_]
                    if out[-1]["go"]:
                        sing[i0].words[v]["cont"] = True
                    warn(
                        "words not readable on the picture, taken from the ChordPro file: "
                        + " ".join(o["t"] for o in out)
                    )
                elif out and k:
                    warn(
                        'words missing before "'
                        + sing[i0].words.get(v, dict(t=""))["t"]
                        + '": '
                        + " ".join(o["t"] for o in out)
                    )
        if song and len(sing) > 2 and not read_words.piano[k] and not any(n.words for n in sing):
            warn("no words are printed under this line" if read_words.bare[k] else "no words on this line")
        if k + 1 < len(R):
            has = {v for n in R[k + 1][1] for v in n.words}
            for v in {v for n in sing for v in n.words} - has:
                w = [n.words[v] for n in sing if v in n.words][-1]
                if has:
                    w["go"] = False
        for n in sing:
            for v, w in sorted(n.words.items()) if id(n) not in done_ else ():
                ly = ET.SubElement(n.el, "lyric", number=str(v))
                ET.SubElement(ly, "syllabic").text = (
                    ("middle" if w["go"] else "end") if w.get("cont") else ("begin" if w["go"] else "single")
                )
                ET.SubElement(ly, "text").text = w["t"].replace("' ", "'")
    for L in {id(L): L for L in read_words.low}.values():
        for n in L:
            up = [w["t"] for m in read_words.over.get(id(L), []) if m.fill and abs(m.x - n.x) < 20 for w in m.fill]
            for v in [v for v, w in n.words.items() if w["t"] in up]:
                del n.words[v]  # printed once, for both staves
            for v, w in sorted(n.words.items()):
                ly = ET.SubElement(n.el, "lyric", number=str(v))
                ET.SubElement(ly, "syllabic").text = (
                    ("middle" if w["go"] else "end") if w.get("cont") else ("begin" if w["go"] else "single")
                )
                ET.SubElement(ly, "text").text = w["t"].replace("' ", "'")


MUTE = re.compile(r"[^aeiouyàâéèêîôû]{0,3}e(s|nt)?[.,;:!?…»)]*")


def place(A, N_, S):
    INF = 1e9
    D = [[0] * (len(N_) + 1)] + [[INF] * (len(N_) + 1) for _ in A]
    B = {}
    for i, s in enumerate(A, 1):
        s.pop("e", None)
        off = 30 if i > 1 and A[i - 2]["go"] and not s["go"] and MUTE.fullmatch(s["t"]) else 60
        D[i][0] = D[i - 1][0] + off
        B[i, 0] = "x"
        for j in range(1, len(N_) + 1):
            d = min(abs((s["a"] + s["b"]) / 2 - N_[j - 1].x), abs(s["a"] - N_[j - 1].x + 4 / S) + 1.5 / S) * S
            D[i][j], B[i, j] = min(
                (D[i][j - 1], "n"), (D[i - 1][j - 1] + d * d / 20 + N_[j - 1].inslur, "m"), (D[i - 1][j] + off, "x")
            )
    i, j = len(A), len(N_)
    lost = 0
    while i:
        k = B[i, j]
        if k == "n":
            j -= 1
        elif k == "m":
            A[i - 1]["e"] = N_[j - 1]
            i -= 1
            j -= 1
        else:
            i -= 1
            lost += 1
    return lost


def read_chords(row, notes, ocr, zone, S, song, warn, unit, pic, left):
    B = [
        b
        for b in ocr
        if zone[0] < (b["y0"] + b["y1"]) / 2 < zone[1] and not re.search(r"\bcapo\b", b["t"], re.I)  # "Capo 3, jouez en Sol"
    ]
    found = []
    odd = []
    joined = []
    for b in sorted(B, key=lambda b: b["x0"]):  # Fa# + m, La + 7
        p = next(
            (
                q
                for q in reversed(joined)
                if aschord(q["t"])
                and -unit * 1.5 < b["x0"] - q["x1"] < unit * 2.7
                and abs(b["y0"] + b["y1"] - q["y0"] - q["y1"]) < unit * 3
            ),
            None,
        )
        if (
            p
            and (b["x0"] - p["x1"] < unit * 1.5 or b["t"].strip()[0] == "m")
            and re.fullmatch(r"m|m?[79]|m?maj7|7M|m7|sus|sus ?4|4|2|6|[#b♯♭]m?7?|dim|°|/ ?\w+[#b]?", b["t"].strip())
            and aschord(p["t"].strip() + b["t"].strip())
        ):
            p["t"] = p["t"].strip() + b["t"].strip()
            p["x1"] = b["x1"]
            p["w"] = []
        else:
            joined.append(dict(b))
    B = joined
    here = []
    if song:
        for mid, seq, _ in read_words.where:
            if mid == id(row[0][1]):
                pos = {p: a for p, a, b, l in seq}
                here += [dict(c, x=pos[i]) for i, c in song.chords if i in pos]
    for b in B:
        for t, a, z in split_chords(b):
            m = re.match(r"\W*(\d(?:\s*[,.\-]\s*\d)*)\s*[.]?(?=\s+\D)", t) if re.match(r"\W*\d\s*[,.\-]", t) else None
            if m and aschord(t[m.end() :].strip()):  # 1,2,3 and the chord beside it
                odd.append(("num", ",".join(re.findall(r"\d", m[1])), a))
                u_ = (z - a) / len(t)
                a += u_ * m.end()
                t = t[m.end() :].strip()
            if DIR.fullmatch(t.strip()) and re.match(r"REF|Ref|mf|TRIO|Trio|SOLO|Solo|ral|p", t.strip()):
                continue
            near = [w for w in here if abs(w["x"] - a) * S < 40]
            c = aschord(t)
            g = None
            if (
                c
                and song
                and label(c) not in song.set
                and not any(same(c, o) for o in song.set.values())
                and re.search(r"[^\w#/()°]|[1lIp]", t)
            ):
                g = guess(t, song, near)
            c = g or c or guess(t, song, near)
            if c and not c.get("read"):
                c = {q: c[q] for q in ("root", "acc", "q", "bass", "bacc")}
            if c and re.search(r"[1lI]$", c["q"]) and song and label(c) not in song.set:
                c["q"] = c["q"][:-1]
            if c:
                found.append(dict(c, x=a, read=True, s=b["s"], box=(t, a, z, b)))
                continue
            if re.fullmatch(r"\W*(\d)\s*[.,][.,\s\d]*\W*", t) and (z - a) * S < 22:
                odd.append(("num", ",".join(re.findall(r"\d", t)), a))
                continue
            y = re.match(r"\W*(Do|R[ée]|Mi|Fa|So[lIM]?|La|Si)", t)
            if y and len(t) < 9 and near:  # not quite read, but the ChordPro file has such a chord at this very place
                k = [w for w in near if FR[w["root"]][:2].replace("é", "e") == y[1][:2].replace("é", "e")]
                if len({label(w) for w in k}) == 1:
                    found.append(
                        dict({q: k[0][q] for q in ("root", "acc", "q", "bass", "bacc")}, x=a, read=True, s=b["s"])
                    )
                    continue
            if (
                re.match(r"\W*(Do|R[ée]|Mi|Fa|Sol|La|Si)(?![a-z]{3})", t)
                and len(t) < 40
                and b["s"] > 0.7
                and not re.search(
                    r"[a-zé]{4}|[-–]\s?[a-zç]{3}|^La[iïī]|^Fais|^La pri|^Si\s?[-–]\s?on|[-–]\s?[a-zç]{2}", t
                )
            ):
                warn("chord text not read: " + t)
            u = re.sub(r"[^A-Za-zèé0-9]", "", t).upper()
            m = re.search(r"D\.?\s?[SC]\.?(?=$|\W|AL)|\bFINE?\b|CODA", t.upper())
            if m or u in ("DS", "DC", "FIN", "FINE"):
                odd.append(("dir", t.strip(), a, z))
            elif len(u) < 7 and (z - a) * S < 40:
                odd.append(("bad", t, a))
    # chords of the ChordPro file, over the word they are written on
    want = []
    if song:
        for mid, seq, _ in read_words.where:
            if mid != id(row[0][1]):
                continue
            pos = {p: a for p, a, b, l in seq}
            w = [dict(c, x=pos[i], idx=i) for i, c in song.chords if i in pos]
            if not want:
                want = w
    out = []
    cy = (
        statistics.median((b["y0"] + b["y1"]) / 2 for b in B if aschord(b["t"]))
        if found and any(aschord(b["t"]) for b in B)
        else None
    )

    def ink(x):
        if pic is None or cy is None:
            return False
        c = pic.crop((int(x - 12 / S), int(cy - 4 / S), int(x + 22 / S), int(cy + 4 / S)))
        return sum(c.histogram()[:128]) > 0.04 * c.width * c.height

    for f in found:
        if song and label(f) in song.set or not f.get("box") or f["acc"] and (not f["bass"] or f["bacc"]):
            pass
        else:
            t_, a_, z_, b_ = f["box"]
            sl = a_ + (z_ - a_) / len(t_) * t_.index("/") if "/" in t_ else 1e9
            for x, k_ in raised(pic, dict(b_, x0=a_ - 2, x1=z_), unit, t_):
                g = dict(f)
                if x < sl + unit * 0.3 and not f["acc"]:
                    g["acc"] = k_
                elif x >= sl and f["bass"] and not f["bacc"]:
                    g["bacc"] = k_
                if g["root"] + g["acc"] in ("Fb", "Cb", "E#", "B#"):
                    continue
                f.update(g)
                f["seen"] = True
        near = [w for w in want if abs(w["x"] - f["x"]) * S < 28]
        if song and song.set and label(f) not in song.set and not any(same(f, c) for c in song.set.values()):
            alike = [
                w
                for w in near
                if w["root"] == f["root"] or difflib.SequenceMatcher(None, label(w), label(f)).ratio() > 0.5
            ]
            plain = lambda c: (c["root"], quality(c["q"]), c["bass"])
            up = [c for c in song.set.values() if plain(c) == plain(f)]  # a sharp or a flat printed apart
            if not [w for w in alike if plain(w) == plain(f)] and len(up) == 1:
                f.update({q: up[0][q] for q in ("root", "acc", "q", "bass", "bacc")})
            elif f.get("seen"):
                pass
            elif alike:
                k = min(alike, key=lambda w: abs(w["x"] - f["x"]))
                f.update({q: k[q] for q in ("root", "acc", "q", "bass", "bacc")})
            else:
                L_ = [c for c in song.set.values() if c["root"] == f["root"]]
                plain_ = f["s"] > 0.85 and re.fullmatch(r"m?(7|9|6|4|2|sus|4sus|7sus|maj7|7M|dim|add9|13|11)?", f["q"])
                warn(
                    f"chord {label(f)} is not in the ChordPro file"
                    + (
                        ", kept as read"
                        if plain_
                        and (f["acc"] or f.get("seen") or not any(c["acc"] for c in L_))
                        and f["acc"] + "x" in ("x", "bx", "#x")
                        and (L_ or f.get("seen") or f["bass"] is None)
                        else ""
                    )
                )
        out.append(f)
    for w in want:
        if any(abs(w["x"] - f["x"]) * S < 30 and same(w, f) for f in out):
            continue
        close = [f for f in out if abs(w["x"] - f["x"]) * S < 14]
        if close:
            continue  # the sheet has another chord there: the sheet wins
        bad = [o for o in odd if o[0] == "bad" and abs(o[2] - w["x"]) * S < 28]
        if bad:
            w["x"] = bad[0][2]
        if any(same(w, f) and abs(w["x"] - f["x"]) * S < 60 for f in out):
            continue
        if not bad and not ink(w["x"]):
            continue
        out.append(w)
        read_chords.added += 1
    # on the beat
    for c in sorted(out, key=lambda c: c["x"]):
        put(c, row, notes, S)
    for o in odd:
        if o[0] == "dir":
            x = o[2]
            ms = [(me, ns) for _, me, ns in row if any(n.x is not None for n in ns)]
            c = [me for me, ns in ms if min(n.x for n in ns if n.x is not None) - 12 / S <= x]
            if c:
                read_chords.dirs.append((c[-1], o[1]))
        if o[0] == "num" and o[2] > left + 3 * unit:
            read_chords.nums.append((row, o[1], o[2]))


read_chords.added = 0
read_chords.dirs = []
read_chords.nums = []

DIR = re.compile(
    r"D\.? ?[SC]\.?(?=al|[^a-zé]|$)(\s*al\s*(Fin(e)?|Coda))?|FINE?(?![A-Z])|\bFine?\b|a[lHI]\s+Coda|REFRAIN|\bRefrain|\bmf\s?(?=[A-Z])|\b(TRIO|Trio|SOLO|Solo)(?![a-z])|\bral+\.?|^p\s(?=[A-Z])",
    0,
)


def raised(pic, b, unit, text=""):
    """the sharps and flats printed higher than their chord, which the text reader misses: [(x, '#' or 'b')]"""
    import numpy as np, cv2

    if pic is None:
        return []
    h = b["y1"] - b["y0"]
    x0, y0, x1, y1 = (int(v) for v in (b["x0"], max(0, b["y0"] - h * 1.1), b["x1"] + unit * 1.6, b["y1"]))
    A = (np.asarray(pic.crop((x0, y0, x1, y1))) < 128).astype("uint8")
    n, lab, st, _ = cv2.connectedComponentsWithStats(A, connectivity=8)
    out = []
    mid = (b["y0"] + b["y1"]) / 2 - y0
    for i in range(1, n):
        x, y, w, q, _a = st[i]
        if not (
            unit * 0.9 < q < unit * 2.6
            and unit * 0.35 < w < unit * 1.3
            and y > 0
            and x + w < A.shape[1]
            and y + q / 2 < mid - unit * 0.15
            and y < mid - unit * 0.75
        ):
            continue
        c = lab[y : y + q, x : x + w] == i
        col = c.mean(0)
        m = max(1, w // 3)
        if col[:m].max() > 0.85 and c[: q // 2, w // 2 :].mean() < 0.12 and c[q // 2 :, w // 2 :].mean() > 0.2:
            out.append((x0 + x + w / 2, "b"))
        elif (
            w > 5
            and col[: w // 2].max() > 0.7
            and col[-(w // 2) :].max() > 0.7
            and col[w // 2 - 1 : w // 2 + 1].mean() < 0.6
            and c[: max(1, q // 8)].mean() < 0.5
        ):
            if (
                re.search(r"\d$", text)
                and "/" not in text
                and not any(st[j][0] >= x + w - 1 and st[j][3] > unit * 0.5 for j in range(1, n))
            ):
                continue  # nothing after it: it's the figure the text ends with
            out.append((x0 + x + w / 2, "#"))
    return out


def split_chords(b):
    """the chords of a box read as one, the words beside them (FINE, D.C.) and the numbers of the endings"""
    t = b["t"].translate(SUP)
    u = (b["x1"] - b["x0"]) / max(1, len(t))
    cut = []
    p = 0
    if aschord(t) and not re.search(r"[a-zé#b]\s?[123]\.$", t):
        return [(tidy(t), b["x0"], b["x1"])]
    M = (
        list(DIR.finditer(t))
        + [m for m in re.finditer(r"(?<![\w/#])\d\s?\.(?=\s*" + RT + ")", t)]
        + [m for m in re.finditer(r"(?<=[\w)°])\s*[-–:'’]\s*(?=\(?" + RT + ")", t)]
    )
    M += list(
        re.finditer(
            r"\s+(?=\(?"
            + RT
            + r"(?!\w*[a-zé]{4}))|\s+(?=(sib|lab|mib|réb|solb)\b)|(?<=[\ddsmbM#])(?="
            + RT
            + r")|\s+(?=S7)|(?<=[m\d])(?=S7)|(?<=/Fa)(?="
            + RT
            + r")|(?<=/Do)(?="
            + RT
            + r")|(?<=/Sol)(?="
            + RT
            + r")",
            t,
        )
    )
    M += [m for m in re.finditer(r"(?<=[a-zé#b])\s?[123]\.(?=\s|$)", t)]
    if not M or not re.search(RT, t):
        return split_1(b)
    for m in sorted(M, key=lambda m: m.start()):
        if m.start() < p:
            continue
        if t[p : m.start()].strip(" -|"):
            cut.append((t[p : m.start()], p))
        if re.search(r"\w", m[0]):
            cut.append((m[0], m.start()))
        p = m.end()
    if t[p:].strip(" -|"):
        cut.append((t[p:], p))
    out = []
    for q, a in cut:
        k = len(q) - len(q.lstrip())
        q = q.strip(" -|")
        x0 = b["x0"] + u * (a + k)
        w = [w for w in (b["w"] or []) if fold(w[0])[:2] == fold(q)[:2] and abs(w[1] - x0) < u * 4]
        if w:
            x0 = min(w, key=lambda w: abs(w[1] - x0))[1]
        out += split_1(dict(b, t=q, x0=x0, x1=x0 + u * len(q), w=[]))
    return out


def split_1(b):
    ws = b["w"] or [(b["t"], b["x0"], b["x1"])]
    t = b["t"]
    if aschord(t):
        return [(t, b["x0"], b["x1"])]
    if len(ws) > 1 and all(
        aschord(w[0]) or re.fullmatch(r"[\d#b♯♭m()]+|(m|sus|maj|dim)\d*(/[A-Z][a-zé]+[#b]?)?", w[0]) for w in ws
    ):
        out = []
        for w in ws:
            if out and not aschord(w[0]):
                out[-1] = (out[-1][0] + w[0], out[-1][1], w[2])
            else:
                out.append(tuple(w))
        return out
    if not re.search(r"\d\s*[.,]", t):  # stuck together, or with a stray mark: Ré, Mib   RémMim   |Ré
        ms = list(
            re.finditer(
                r"(?:Do|R[ée]|Mi|Fa|Sol|La|Si)\s?[#b♯♭]?(?:maj|sus|dim|m)?\s?\d*M?(?:/(?:Do|R[ée]|Mi|Fa|Sol|La|Si)[#b♯♭]?)?(?![a-zé])",
                re.sub(r"(?<=Si)n\b", "m", t),
            )
        )
        ms = [m for m in ms if aschord(m[0])]
        rest = re.sub(r"[\W\d_]", "", t)
        got = sum(len(re.sub(r"[\W\d_]", "", m[0])) for m in ms)
        u = (b["x1"] - b["x0"]) / max(1, len(t))
        if ms and got >= 0.8 * len(rest):
            return [(m[0].strip(), b["x0"] + u * m.start(), b["x0"] + u * m.end()) for m in ms]
    return [(t, b["x0"], b["x1"])]


def put(c, row, notes, S):
    best = None
    for _, me, ns in row:
        E = sorted((n for n in ns if n.x is not None and n.staff == 1 and not n.chord), key=lambda n: n.x)
        if E:
            gap = E[0].x - best[1][-1].x if best else 0
            x = c["x"] + 8 / S
            if x >= E[0].x - max(14, min(27, 0.5 * gap * S)) / S and (
                not best or E[0].x - x <= abs(x - best[1][-1].x) + (14 / S if best[1][-1].dur < 1 else 0)
            ):
                best = (me, E)
    if not best:
        for _, me, ns in row:
            E = sorted((n for n in ns if n.x is not None and n.staff == 1 and not n.chord), key=lambda n: n.x)
            if E:
                best = (me, E)
                break
    if not best:
        return
    me, E = best
    x = c["x"] + 8 / S
    near = min(E, key=lambda n: abs(n.x - x))
    if len(E) == 1 and E[0].dur >= E[0].end:
        near_ok = c["x"] < E[0].x + 12 / S
    else:
        near_ok = abs(near.x - x) * S < 9 or x < E[0].x
    if near_ok:
        on = near.on if x >= E[0].x else E[0].on
    else:
        a = [n for n in E if n.x <= x][-1]
        z = next((n for n in E if n.x > x and n.on > a.on), None)
        nx = [r for r in row if r[1] is me][0]
        k = row.index(nx)
        after = [n.x for r in row[k + 1 : k + 2] for n in r[2] if n.x is not None]
        zx, zo = (z.x, z.on) if z else (min(after) - 14 / S if after else a.x + 60 / S, a.end)
        on = a.on + (zo - a.on) * F(max(0, min(99, int(100 * (x - a.x) / max(1, zx - a.x)))), 100)
        on = F(round(on * 2), 2) if zo - a.on < 2 else F(round(on))
        on = min(max(on, a.on), max(a.on, a.end - F(1, 2)))
    put.list.append((me, on, c))


put.list = []


def twins(trees):
    """a tie read in one voice only: the others hold their note too, when they have the same rhythm and no syllable there"""
    for t in trees:
        P = [p.findall("measure") for p in t.findall("part")]
        for k in range(len(P[0]) - 1 if P else 0):
            two = []  # the last note of a bar and the first of the next, for each voice
            for p in P:
                if k + 1 >= len(p):
                    continue
                A, B = NS.get(id(p[k])) or [], NS.get(id(p[k + 1])) or []
                ch = {id(q[i - 1]) for q in (A, B) for i, n in enumerate(q) if n.chord and i}
                for v in {(n.staff, n.voice) for n in A}:
                    a = [n for n in A if (n.staff, n.voice) == v and not n.chord and not n.grace]
                    b = [n for n in B if (n.staff, n.voice) == v and not n.chord and not n.grace and n.on == 0] or [
                        n
                        for n in B
                        if n.staff == v[0]
                        and n.on == 0
                        and not n.chord
                        and not n.grace
                        and len({m.voice for m in B if m.staff == v[0]}) == 1
                    ]
                    if a and b and not a[-1].rest and not b[0].rest and id(a[-1]) not in ch and id(b[0]) not in ch:
                        two.append((a[-1], b[0]))
            held = {
                (a.on, a.dur)
                for a, b in two
                if any(q.get("type") == "start" for q in a.el.findall("tie"))
                and any(q.get("type") == "stop" for q in b.el.findall("tie"))
                and pit(a) == pit(b)
            }
            for a, b in two:
                if (
                    (a.on, a.dur) in held
                    and pit(a) == pit(b)
                    and (a.el.findtext("pitch/alter") or "0") == (b.el.findtext("pitch/alter") or "0")
                    and b.el.find("lyric") is None
                    and not b.words
                    and not (
                        any(q.get("type") == "start" for q in a.el.iter("slur"))
                        and any(
                            q.get("type") == "stop"
                            for n in NS.get(id(b.me), [])
                            if n.voice == b.voice
                            for q in n.el.iter("slur")
                        )
                    )
                ):
                    unslur(a)
                    tie(a, b)
            for a, b in two:  # a tie that ends on a note of the other voice, or that was read at its end only
                has = lambda n, k: any(q.get("type") == k for q in n.el.findall("tie"))
                if has(a, "start") or a.rest:
                    continue
                o = [
                    n
                    for n in NS.get(id(b.me), [])
                    if n.staff == b.staff
                    and n.on == 0
                    and not n.grace
                    and not n.rest
                    and pit(n) == pit(a)
                    and has(n, "stop")
                ]
                if not o or any(
                    has(n, "start") and pit(n) == pit(a)
                    for n in NS.get(id(a.me), [])
                    if n.staff == a.staff and n.on + n.dur == a.on + a.dur
                ):
                    continue
                unslur(a)
                tie(a, b if pit(b) == pit(a) and not b.el.findall("lyric") else o[0])
            for p in [p for p in P if len(p) > k + 1]:
                A_, B_ = ([n for n in NS.get(id(p[k + d]), []) if not n.rest and not n.grace] for d in (0, 1))
                for v in {
                    (n.staff, pit(n)) for n in B_
                }:  # one tie, ending on both voices' same note: on the one that goes on in its voice
                    E_ = [
                        n
                        for n in A_
                        if n.staff == v[0]
                        and pit(n) == v[1]
                        and any(q.get("type") == "start" for q in n.el.findall("tie"))
                        and n.on + n.dur == max(m.on + m.dur for m in A_)
                    ]
                    F_ = [
                        n
                        for n in B_
                        if n.staff == v[0]
                        and pit(n) == v[1]
                        and n.on == 0
                        and any(q.get("type") == "stop" for q in n.el.findall("tie"))
                    ]
                    if len(F_) > 1 and len(E_) == 1 and any(n.voice == E_[0].voice for n in F_):
                        for n in F_:
                            if n.voice != E_[0].voice:
                                for z in [n.el] + n.el.findall("notations"):
                                    for q in z.findall("tie") + z.findall("tied"):
                                        if q.get("type") == "stop":
                                            z.remove(q)


def read_signs(row, box, gray, unit, ocr, below=None):
    """the segno and coda signs above a line, each in its bar"""
    import signs

    B = [(me, [n.x for n in ns if n.x is not None]) for _, me, ns in row]
    B = [(me, min(x), max(x)) for me, x in B if x]
    if not B:
        return
    F_ = signs.find(gray, box, unit) + [
        f for f in (signs.find(gray, below, unit) if below else []) if f[3] < box[0] - box[2] / 2 and f[4] > box[1]
    ]  # in the margin, beside the line
    for v, k, sc, x, y in F_:
        L, R = signs.beside(ocr, x, y, unit)
        if k == "segno":
            read_signs.found.append(("segno", next((me for me, _, z in B if x <= z + unit * 0.5), B[-1][0]), row))
            continue
        near = L + " " + R
        if (
            v < 0.9
            and not re.search("cod|al\\b", near, re.I)
            or sc < 0.6
            and v < 0.92
            and not re.search("cod", near, re.I)
        ):
            continue
        g = signs.goes(L, R, x < B[0][1] + unit)
        if DEBUG:
            print("sign", k, round(v, 2), sc, round(x), g, repr(L), repr(R))
        if g == "at":
            read_signs.found.append(("coda", next((me for me, _, z in B if x <= z + unit * 0.5), B[-1][0]), row))
        elif g == "to":
            read_signs.found.append(("to", ([me for me, a, _ in B if a - unit <= x] or [B[0][0]])[-1], row))


read_signs.found = []
read_signs.under = []


def finish_signs():
    """with the words read beside them: 'al Coda', 'D.S. al Coda'"""
    D = read_chords.dirs
    R = [r[0] for r in read_words.rows]
    for o, row in read_signs.under:  # over the next line, not under this one
        i = next((i for i, r in enumerate(R) if r is row), None)
        if (
            i is not None
            and i + 1 < len(R)
            and o in D
            and any(t == o[1] and any(m is q for _, q, _ in R[i + 1]) for m, t in D if m is not o[0])
        ):
            D.remove(o)
    D[:] = [(me, re.sub(r"\ba[lIH1]\W{0,3}[φ0OoΦ]?\s?coda", "al Coda", t, flags=re.I)) for me, t in D]
    for k, me, row in read_signs.found:
        ms = [m for _, m, _ in row]
        i = ms.index(me)
        by = [m for m in ms[max(0, i - 1) : i + 2]]
        if k == "to":
            if not any(m in by and re.search("coda", t, re.I) for m, t in D):
                D.append((me, "al Coda"))
        elif k == "coda":
            D[:] = [
                (m, re.sub(r"(coda)\W+coda\W*$", r"\1", t, flags=re.I) if m in by else t)
                for m, t in D
                if not (m in by and re.fullmatch(r"\W*coda\W*", t, re.I))
            ]
            D.append((me, "\u0001coda"))
        else:
            D.append((me, "\u0001segno"))
    seen = []
    for m, t in sorted(D, key=lambda q: -len(q[1])):  # the same words twice, over and beside the sign
        if re.search("al coda", t, re.I) and any(o[0] is m and re.search("al coda", o[1], re.I) for o in seen):
            D.remove((m, t))
        else:
            seen.append((m, t))


def finish_xml(trees, song, info, flag, out):
    if song:
        go_on(song)
    fill(song)
    twins(trees)
    bars(trees, flag)
    # harmonies: in front of the note that sounds then
    by = collections.defaultdict(list)
    for me, on, c in put.list:
        by[id(me)].append((on, c, me))
    for L in by.values():
        me = L[0][2]
        seen = set()
        L = [l for l in L if l[1].get("read") or not any(o[1].get("read") and abs(o[0] - l[0]) < 1 for o in L)]
        for on, c, _ in sorted(L, key=lambda l: (l[0], l[1]["x"])):
            if (on, label(c)) in seen:
                continue
            seen.add((on, label(c)))
            place_h(me, on, c)
    finish_signs()
    for me, t in read_chords.dirs:
        if t[0] == "\u0001" or re.fullmatch(
            r"\W*coda\W*", t, re.I
        ):  # where the song comes back to: before the bar's first note
            k = t[1:] if t[0] == "\u0001" else "coda"
            d = ET.Element("direction", placement="above")
            ET.SubElement(ET.SubElement(d, "direction-type"), k)
            ET.SubElement(d, "sound", {k: "1"})
            me.insert(
                next((i for i, e in enumerate(me) if e.tag in ("note", "harmony", "backup", "forward")), len(me)), d
            )
            continue
        if re.fullmatch(r"\W*al fine?\W*", t, re.I):
            t = (
                "D.S." if any(k == "segno" for k, *_ in read_signs.found) else "D.C."
            ) + " al Fine"  # its first letters were not read
        u = t.upper().replace(" ", "")
        s = {}
        jump = re.search(r"(?<![A-Z])D[.,]? ?[SC](?![A-Z])[.,]?", t) or re.fullmatch(
            r"(.*FOIS)?D[.,]?[SC][.,]?(AL(FINE?|\W*CODA).*)?", u
        )
        if jump and "S" in jump.group(0).upper().replace("FOIS", "").split("AL")[0]:
            s = {"dalsegno": "1"}
        elif jump:
            s = {"dacapo": "yes"}
        elif re.search(r"(?<![A-Za-z-])(FINE?|Fine?|fine)(?![A-Za-z])", t):
            s = {"fine": "yes"}
        elif "CODA" in u:
            s = {"tocoda": "1"} if re.search(r"AL|TO|FOIS", u) else {"coda": "1"}
        if not s:
            continue
        if jump and re.match(r"(?![^D]*(fois|FOIS)).{1,6}D", t[: jump.start() + 1]):
            t = t[jump.start() :]  # a chord read with it
        d = ET.SubElement(me, "direction", placement="above")
        dt = ET.SubElement(d, "direction-type")
        ET.SubElement(dt, "words").text = t
        ET.SubElement(d, "sound", s)
    says = [q for q in ("dalsegno", "tocoda", "segno", "coda") if any(e.get(q) for t in trees for e in t.iter("sound"))]
    if "dalsegno" in says and "segno" not in says:
        flag(
            (
                0,
                0,
                "D.S. is printed, but the sign it goes back to was not found: set it by hand to have the song played in the right order",
            )
        )
    if "tocoda" in says and "coda" not in says:
        flag(
            (
                0,
                0,
                "a coda is printed, but its start was not found: set it by hand to have the song played in the right order",
            )
        )
    endings(flag)
    for t in trees:
        for p in t.findall("part"):
            slurs(p)
        for n in t.iter("note"):  # a note held from both sides: first the end of one tie, then the start of the next
            for o, tag in [(n, "tie")] + [(o, "tied") for o in n.findall("notations")]:
                q = o.findall(tag)
                if len(q) > 1 and q[0].get("type") == "start":
                    i = list(o).index(q[0])
                    for z in q:
                        o.remove(z)
                    for z in sorted(q, key=lambda z: z.get("type") != "stop")[::-1]:
                        o.insert(i, z)
    keys(trees, song)
    base = trees[0]
    P = base.findall("part")
    for t in trees[1:]:
        Q = t.findall("part")
        for i, p in enumerate(P):
            if i >= len(Q):
                n = len(Q[0].findall("measure")) if Q else 0
                for k in range(n):
                    m = ET.SubElement(p, "measure")
                    r = ET.SubElement(m, "note")
                    ET.SubElement(r, "rest", measure="yes")
                    ET.SubElement(r, "duration").text = str(length(Q[0].findall("measure")[k]))
                    ET.SubElement(r, "voice").text = "1"
                continue
            for k, m in enumerate(Q[i].findall("measure")):
                if k == 0:
                    pr = m.find("print")
                    if pr is None:
                        pr = ET.Element("print")
                        m.insert(0, pr)
                    pr.attrib.clear()
                    pr.set("new-page", "yes")
                p.append(m)
        done = len(P[0].findall("measure")) - (len(Q[0].findall("measure")) if Q else 0) if P else 0
        for i in range(len(P), len(Q)):  # a voice that starts on a later page
            p = ET.SubElement(base, "part", id=f"P{i + 1}")
            sp = ET.SubElement(base.find("part-list"), "score-part", id=f"P{i + 1}")
            ET.SubElement(sp, "part-name").text = "Voice"
            for k in range(done):
                m = ET.SubElement(p, "measure")
                o = P[0].findall("measure")[k]
                r = ET.SubElement(m, "note")
                ET.SubElement(r, "rest", measure="yes")
                ET.SubElement(r, "duration").text = str(length(o))
                ET.SubElement(r, "voice").text = "1"
                if o.find("attributes/divisions") is not None:
                    at = ET.Element("attributes")
                    m.insert(0, at)
                    ET.SubElement(at, "divisions").text = o.findtext("attributes/divisions")
            for m in Q[i].findall("measure"):
                p.append(m)
        P = base.findall("part")
    told = set()
    for p in P:
        key = tm = None
        clefs = {}
        for k, m in enumerate(p.findall("measure")):
            m.set("number", str(k + 1))
            a = m.find("attributes")
            if a is not None:
                for tag in ("key", "time", "clef"):
                    pass
                q = a.find("time")
                s = ET.tostring(q).strip() if q is not None else None
                if s and s == tm:
                    a.remove(q)
                tm = s or tm
                q = a.find("key")
                s = ET.tostring(q).strip() if q is not None else None
                if s and s == key:
                    a.remove(q)
                elif s and key and k and m.find("print") is not None:
                    o = p.findall("measure")[k - 1]
                    f1, f2 = int(ET.fromstring(key).findtext("fifths") or 0), int(q.findtext("fifths") or 0)
                    if (
                        not any(b.findtext("bar-style") == "light-light" for b in o.findall("barline"))
                        and k not in told
                        and id(m) not in keys.ok
                    ):
                        told.add(k)
                        flag(
                            (
                                1,
                                0,
                                f"bar {k + 1}: the key signature changes from {f1:+d} to {f2:+d} (sharps +, flats -) at the start of a line",
                            )
                        )
                key = s or key
                for q in a.findall("clef"):
                    c = (q.get("number"), q.findtext("sign"), q.findtext("line"))
                    if clefs.get(c[0]) == c:
                        a.remove(q)
                    clefs[c[0]] = c
            for n in m.findall("note"):
                order(n)
    for p in P:
        for m in p.findall("measure"):
            for d in m.findall("direction"):
                if d.find("direction-type/dynamics") is not None:
                    m.remove(d)
            for q in m.iter("notations"):
                for z in q.findall("dynamics"):
                    q.remove(z)
            for c in m.iter("clef"):
                for z in c.findall("clef-octave-change"):
                    c.remove(z)
    for tag in ("work", "identification"):
        for e in base.findall(tag):
            base.remove(e)
    w = ET.Element("work")
    ET.SubElement(w, "work-number").text = info.get("number", "")
    ET.SubElement(w, "work-title").text = song.title if song else info.get("title", "")
    d = ET.Element("identification")
    if song:
        if song.composer:
            ET.SubElement(d, "creator", type="composer").text = song.composer
        if song.lyricist:
            ET.SubElement(d, "creator", type="lyricist").text = song.lyricist
        if song.rights:
            ET.SubElement(d, "rights").text = song.rights
    ET.SubElement(ET.SubElement(d, "encoding"), "software").text = "jem2xml"
    base.insert(0, w)
    base.insert(1, d)
    for e in list(base.iter()):
        for c in [c for c in e if c.tag is ET.Comment]:
            e.remove(c)
    x = ET.tostring(base, encoding="unicode")
    x = '<?xml version="1.0" encoding="UTF-8"?>\n' + x
    if out:
        open(out, "w", encoding="utf8").write(x)
    return x


def bar(m, side):
    for b in m.findall("barline"):
        if b.get("location", "right") == side:
            return b
    b = ET.Element("barline", location=side)
    m.insert(0, b) if side == "left" else m.append(b)
    return b


def ending(m, side, n, kind):
    b = bar(m, side)
    for o in b.findall("ending"):
        b.remove(o)
    e = ET.Element("ending", number=str(n), type=kind)
    r = b.find("repeat")
    if r is not None:
        b.insert(list(b).index(r), e)
    else:
        b.append(e)


def endings(flag):
    ms = [me for r in read_words.rows for _, me, _ in r[0]]
    at = {}
    for row, n, x in read_chords.nums:
        c = [
            me for _, me, ns in row if any(q.x is not None for q in ns) and max(q.x for q in ns if q.x is not None) > x
        ]
        me = c[0] if c else row[-1][1]
        if me in ms:
            at.setdefault(ms.index(me), n)
    back = [i for i, m in enumerate(ms) if any(r.get("direction") == "backward" for r in m.iter("repeat"))]
    for i in back:
        a = [k for k, n in at.items() if n[0] == "1" and i - 4 <= k <= i]
        b = [k for k, n in at.items() if n[0] in "2345" and i < k <= i + 1]
        p = next((j for j in reversed(back) if j < i), None)
        if a and p is not None and p >= max(a):  # the second ending goes back too: this repeat closes it
            if p + 1 <= i and any(e.get("type") == "start" for e in ms[p + 1].iter("ending")):
                n2 = next(e.get("number") for e in ms[p + 1].iter("ending") if e.get("type") == "start")
                for m in ms[p + 1 : i]:
                    for z in m.findall("barline"):
                        for e in z.findall("ending"):
                            if e.get("type") != "start" or m is not ms[p + 1]:
                                z.remove(e)
                ending(ms[i], "right", n2, "stop")
            continue
        if a or b:
            a0 = max(a) if a else i
            n2 = at[b[0]] if b else "2" if at[a0] == "1" else str(int(at[a0][-1]) + 1)
            n1 = at[a0] if a else ",".join(str(v) for v in range(1, int(n2[0])))
            if a:  # what was read for the same bracket, a bar too early or too late
                for m in ms[max(0, a0 - 2, -1 if p is None else p + 1) : i + 1]:
                    if (
                        m is not ms[a0]
                        and any(e.get("type") == "start" for e in m.iter("ending"))
                        or m is not ms[i]
                        and any(e.get("type") != "start" for e in m.iter("ending"))
                    ):
                        for z in m.findall("barline"):
                            for e in z.findall("ending"):
                                if (
                                    (e.get("type") == "start") == (m is not ms[a0])
                                    or e.get("type") != "start"
                                    and m is not ms[i]
                                ):
                                    z.remove(e)
            ending(ms[a0], "left", n1, "start")
            ending(ms[i], "right", n1, "stop")
            if i + 1 < len(ms):
                kinds = [[e.get("type") for e in m.iter("ending")] for m in ms[i + 1 : i + 5]]
                j = next((j for j, t in enumerate(kinds) if j and t), 0)
                far = (
                    i + 1 + j if j and kinds[0] == ["start"] and kinds[j] in (["stop"], ["discontinue"]) else i + 1
                )  # its bracket goes on
                ending(ms[i + 1], "left", n2, "start")
                ending(ms[far], "right", n2, "discontinue" if far == i + 1 else kinds[far - i - 1][0])
    open_ = None  # a bracket that starts and never ends
    for i, m in enumerate(ms + [None]):
        E = sorted((e for e in m.iter("ending")), key=lambda e: e.get("type") != "start") if m is not None else [None]
        for e in E:
            if e is None or e.get("type") == "start":
                if open_:
                    ending(ms[open_[0]], "right", open_[1], "discontinue")
                open_ = (i, e.get("number")) if e is not None else None
            else:
                open_ = None


L7 = "CDEFGAB"


def pit(n):
    return (
        (int(n.el.findtext("pitch/octave")) * 7 + L7.index(n.el.findtext("pitch/step")))
        if n.el.find("pitch") is not None
        else None
    )


def tie(a, b):
    for n, k in ((a, "start"), (b, "stop")):
        if any(q.get("type") == k for q in n.el.findall("tie")):
            continue
        ET.SubElement(n.el, "tie", type=k)
        o = n.el.find("notations")
        o = ET.SubElement(n.el, "notations") if o is None else o
        o.insert(0, ET.Element("tied", type=k))
        order(n.el)
    b.stop = True


def unslur(a):
    for o in a.el.findall("notations"):
        for z in o.findall("slur"):
            if z.get("type") == "start":
                o.remove(z)


def first(me):
    """voice 1 is written before voice 2"""
    L = list(me)
    k = [i for i, e in enumerate(L) if e.tag == "backup"]
    h = next((i for i, e in enumerate(L) if e.tag == "note"), 0)
    if len(k) != 1 or any(e.tag not in ("note", "forward") for e in L[h : k[0]] + L[k[0] + 1 :]):
        return
    A, B = L[h : k[0]], L[k[0] + 1 :]
    v = [{e.findtext("voice") for e in q if e.tag == "note"} for q in (A, B)]
    if v != [{"2"}, {"1"}]:
        return
    n = sum(int(e.findtext("duration") or 0) for e in B if e.find("chord") is None)
    for e in A + [L[k[0]]] + B:
        me.remove(e)
    L[k[0]].find("duration").text = str(n)
    for i, e in enumerate(B + [L[k[0]]] + A):
        me.insert(h + i, e)


def voices(ns_by_bar):
    """the upper voice is voice 1; a slur between two same notes side by side is a tie"""
    seq = collections.defaultdict(list)
    for k, ns in enumerate(ns_by_bar):
        for st in {n.staff for n in ns}:
            A, B = ([n for n in ns if n.staff == st and n.voice == v and not n.rest and not n.grace] for v in (1, 2))
            both = [
                (max(pit(a) for a in A if a.on == t), max(pit(b) for b in B if b.on == t))
                for t in {a.on for a in A} & {b.on for b in B}
            ]
            if (
                both
                and all(a <= b for a, b in both)
                and any(a < b for a, b in both)
                and len({n.staff for n in ns}) == 1
            ):
                for n in ns:
                    if n.voice in (1, 2):
                        n.voice = 3 - n.voice
                        n.el.find("voice").text = str(n.voice)
                first(ns[0].me)
        for n in ns:
            if not n.grace and not n.chord:
                seq[n.staff, n.voice].append((k, n))
    ch = {id(ns[i - 1]) for ns in ns_by_bar for i, n in enumerate(ns) if n.chord and i}
    for L in seq.values():
        for (k, a), (j, b) in zip(L, L[1:]):
            if (
                a.rest
                or b.rest
                or id(a) in ch
                or id(b) in ch
                or pit(a) != pit(b)
                or not (
                    j == k
                    and a.on + a.dur == b.on
                    or j == k + 1
                    and b.on == 0
                    and a.on + a.dur == max(n.on + n.dur for n in ns_by_bar[k])
                )
            ):
                continue
            x = [(o, z) for o in a.el.findall("notations") for z in o.findall("slur") if z.get("type") == "start"]
            y = [(o, z) for o in b.el.findall("notations") for z in o.findall("slur") if z.get("type") == "stop"]
            if x and y and (a.el.findtext("pitch/alter") or "0") == (b.el.findtext("pitch/alter") or "0"):
                x[0][0].remove(x[0][1])
                y[0][0].remove(y[0][1])
                tie(a, b)


def ties(ns_by_bar):
    prev = {}
    for ns in ns_by_bar:
        now = {}
        cur = None
        for n in sorted((n for n in ns if not n.grace), key=lambda n: n.on):
            if n.rest:
                continue
            p = n.el.findtext("pitch/step"), n.el.findtext("pitch/octave")
            if any(q.get("type") == "stop" for q in n.el.findall("tie")):
                ok = any(q == p and t == n.on for q, t in now.get("L", [])) or any(
                    q == p and t is None for q, t in prev.get("L", []) if n.on == 0
                )
                if not ok:
                    for q in [q for q in n.el.findall("tie") if q.get("type") == "stop"]:
                        n.el.remove(q)
                    for o in n.el.findall("notations"):
                        for q in [q for q in o.findall("tied") if q.get("type") == "stop"]:
                            o.remove(q)
                    n.stop = False
            now.setdefault("L", []).append((p, n.on + n.dur))
        end = max([n.on + n.dur for n in ns] or [F(0)])
        prev = dict(L=[(p, None) for p, t in now.get("L", []) if t == end])
        if not ns:
            prev = {}


def slurs(p):
    ms = p.findall("measure")
    op = {}
    for k, m in enumerate(ms):
        for n in m.findall("note"):
            v = n.findtext("voice") or "1"
            for q in n.findall("notations"):
                for z in q.findall("slur"):
                    if z.get("type") == "stop":
                        o = op.pop(v, None)
                        if o and k - o[0] <= 2:
                            z.set("number", v)
                        else:
                            q.remove(z)
                            if o:
                                o[2].remove(o[1])
                for z in q.findall("slur"):
                    if z.get("type") == "start":
                        o = op.pop(v, None)
                        if o:
                            o[2].remove(o[1])
                        z.set("number", v)
                        op[v] = (k, z, q)
    for k, z, q in op.values():
        q.remove(z)


TY = {"whole": 4, "half": 2, "quarter": 1, "eighth": F(1, 2), "16th": F(1, 4)}


def join(a, b):
    if id(a) in POS and id(b) in POS:
        q, z = POS[id(a)], POS[id(b)]
        POS[id(a)] = (q[0], q[1], (*q[2][:2], z[2][2], q[2][3]))
    div = DIVS.get(id(a), 1)
    A = NS.get(id(a), [])
    B = NS.get(id(b), [])
    end = max([n.on + n.dur for n in A] or [F(0)])
    t = end if not A else A[-1].on + A[-1].dur
    if t < end:
        ET.SubElement(ET.SubElement(a, "forward"), "duration").text = str(int((end - t) * div))
    k = F(div, DIVS.get(id(b), 1))
    for e in list(b):
        if e.tag in ("print", "attributes"):
            continue
        d = e.find("duration")
        if d is not None and k != 1:
            d.text = str(int(int(d.text) * k))
        a.append(e)
    for n in B:
        n.on += end
        n.me = a
        A.append(n)
    NS[id(a)] = A
    for n in A:
        n.end = end + max([m.dur for m in B] or [F(0)])
    for i, (m, on, c) in enumerate(put.list):
        if m is b:
            put.list[i] = (a, on + end, c)


def whole_rest(m, x0, x1):
    """a whole rest is printed there: a short block hanging from a line, not as tall as a bar line"""
    p, u, mid, _ = PICS[id(m)]

    def runs(y):
        R = ink(p, x0, y - 1, x1, y + 1)
        w = [all(r[i] for r in R) for i in range(len(R[0]))] if R else []
        out = []
        a = None
        for i, v in enumerate(w + [False]):
            if v and a is None:
                a = i
            if not v and a is not None:
                out.append((a, i))
                a = None
        return out

    low = runs(mid - 0.22 * u)
    return any(0.7 * u < b - a < 2.2 * u and not any(c < b and d > a for c, d in low) for a, b in runs(mid - 0.75 * u))


def stray(ms, k, T):
    """a whole rest that is not on the page, read before what fills the bar"""
    m = ms[k]
    ns = NS[id(m)]
    z = ns[0]
    b = POS.get(id(m))
    after = [n for n in ns if n is not z]
    if not (
        z.rest
        and z.dur == T
        and z.on == 0
        and after
        and all(n.on >= T for n in after)
        and id(m) in PICS
        and b
        and after[0].x
    ):
        return False
    x = [n.x for n in after if n.x is not None and not n.rest]
    W = PICS[id(m)][0].size[0]
    u = PICS[id(m)][1]
    if not x or whole_rest(m, b[2][0] * W, min(x) + 1.2 * u):
        return False
    m.remove(z.el)
    ns.remove(z)
    div = DIVS[id(m)]
    seen = False
    for n in ns:
        n.on -= T
        n.end = getattr(n, "end", T * 2) - T
    for e in [e for e in m if e.tag in ("backup", "forward")]:
        m.remove(e)
    lay(m, ns)
    for i, (me, on, c) in enumerate(put.list):
        if me is m:
            put.list[i] = (me, max(F(0), on - T), c)
    return True


def lay(m, ns):
    """the notes of a bar written one voice after the other, with the backups and gaps between them"""
    els = [e for e in m if e.tag in ("note", "backup", "forward")]
    at = (
        list(m).index(els[0])
        if els
        else next((i for i, e in enumerate(m) if e.tag == "barline" and e.get("location") != "left"), len(m))
    )
    D = DIVS[id(m)]
    for e in els:
        m.remove(e)
    out = []
    t = F(0)
    v = None

    def gap(tag, d):
        e = ET.Element(tag)
        ET.SubElement(e, "duration").text = str(int(d * D))
        out.append(e)

    for n in sorted(ns, key=lambda n: (n.staff, n.voice)):  # the order inside a voice is kept
        if (n.staff, n.voice) != v:
            if t:
                gap("backup", t)
            t = F(0)
            v = (n.staff, n.voice)
        if not n.chord and n.on > t:
            gap("forward", n.on - t)
            t = n.on
        out.append(n.el)
        if not n.chord and not n.grace:
            t = n.on + n.dur
    for i, e in enumerate(out):
        m.insert(at + i, e)


def cut(P, k, T):
    """two bars read as one: a bar line that was not seen, or that the sheet itself forgets. Returns 'seen', 'forgotten' or None"""
    A = [p.findall("measure")[k] for p in P if k < len(p.findall("measure"))]
    m = A[0]
    ns = NS.get(id(m)) or []
    if len(A) != len(P) or not ns or id(m) not in PICS or id(m) not in POS:
        return None
    got = max(n.on + n.dur for n in ns)
    p, u, mid, _ = PICS[id(m)]
    if got <= T or any(
        e.tag not in ("note", "backup", "forward", "attributes", "print", "barline") and e.tag is not ET.Comment
        for q in A
        for e in q
    ):
        return None
    if any(len(q.findall("attributes")) > 1 for q in A):
        return None

    def fits(c):
        return all(
            n.on >= c or n.on + n.dur <= c
            for q in A
            for n in NS.get(id(q)) or []
            if not (len(NS[id(q)]) == 1 and n.rest)
        )

    def line(l, h):
        """a line over the whole staff, with nothing on it"""
        R = ink(p, l, mid - 1.65 * u, h, mid + 1.65 * u)
        n = len(R)
        if not n:
            return None
        full = [
            i for i in range(len(R[0])) if sum(any(r[max(0, i - 1) : i + 2]) for r in R) > 0.86 * n
        ]  # it may lean a little
        if not full or full[-1] - full[0] > 0.5 * u:
            return None
        x = l + (full[0] + full[-1]) / 2
        S = ink(p, x - 0.9 * u, mid - 1.65 * u, x + 0.9 * u, mid + 1.65 * u)
        side = [r[i] for r in S if sum(r) < 0.8 * len(r) for i in range(len(r)) if abs(i - 0.9 * u) > 0.3 * u]
        return x if sum(side) < 0.06 * max(1, len(side)) else None

    for c in sorted({T, got - T}, key=lambda c: c != T):
        if not 0 < c < got or not fits(c):
            continue
        l = [n.x for n in ns if n.on < c and n.x is not None]
        r = [n for n in ns if n.on >= c and n.x is not None]
        if not l or not r:
            continue
        a = max(l)
        b = min(n.x for n in r)
        s2 = sorted({n.x for n in r})
        how = None
        x = line(a + 0.9 * u, b - 0.9 * u) if b - a > 2.2 * u else None
        if x is None and len(s2) > 1 and got - c > T:
            x = line(a + 0.9 * u, s2[1] - 0.9 * u)  # the line itself read as a note
        if x is not None:
            how = "seen"
        elif got == 2 * T and not any(n.rest and n.dur == T for n in ns):
            how = "forgotten"
            x = (a + b) / 2
        if how:
            break
    else:
        return None
    for part, q in zip(P, A):
        L = NS.get(id(q)) or []
        D = DIVS.get(id(q), 1)
        o = ET.Element("measure", number=q.get("number") or "")
        part.insert(list(part).index(q) + 1, o)
        DIVS[id(o)] = D
        DIVS[id(q)] = D
        KEEP.append(o)
        for z in q.findall("barline"):
            if z.get("location") != "left":
                q.remove(z)
                o.append(z)
        if id(q) in PICS:
            PICS[id(o)] = PICS[id(q)]
        if id(q) in POS:
            f = POS[id(q)]
            W = p.size[0]
            POS[id(q)] = (f[0], f[1], (f[2][0], f[2][1], x / W, f[2][3]))
            POS[id(o)] = (f[0], f[1], (x / W, *f[2][1:]))
        if len(L) == 1 and L[0].rest or not L:  # an empty bar: two of them
            e = ET.Element("note")
            ET.SubElement(e, "rest", measure="yes")
            ET.SubElement(e, "duration").text = str(int(T * D))
            ET.SubElement(e, "voice").text = "1"
            if q.find("note/staff") is not None:
                ET.SubElement(e, "staff").text = q.findtext("note/staff")
            o.insert(0, e)
            NS[id(o)] = []
        else:
            R = [n for n in L if n.on >= c]
            L_ = [n for n in L if n.on < c]
            for n in R:
                n.on -= c
                n.me = o
                n.end = got - c
            for n in L_:
                n.end = c
            NS[id(q)] = L_
            NS[id(o)] = R
            lay(q, L_)
            lay(o, R)
        for row in read_words.rows:
            i = next((i for i, z in enumerate(row[0]) if z[1] is q), None)
            if i is not None:
                row[0].insert(i + 1, (row[0][i][0], o, NS[id(o)]))
                row[0][i] = (row[0][i][0], q, NS.get(id(q)) or [])
        for i, (me, on, h) in enumerate(put.list):
            if me is q and on >= c:
                put.list[i] = (o, on - c, h)
        read_chords.dirs[:] = [(o, *z[1:]) if z[0] is q else z for z in read_chords.dirs]
    return how


def bars(trees, flag):
    """bars that do not add up"""
    T = None
    no = 0
    got_ = {}
    odd_ = []
    notes_ = []
    odd_n = []
    meter(trees)
    for pn, t in enumerate(trees, 1):
        P = t.findall("part")
        for pi, p in enumerate(P):
            ms = p.findall("measure")
            T_ = T
            if pi == 0:  # one bar cut in two by a line that is not a bar line
                span = lambda m: max([n.on + n.dur for n in NS.get(id(m)) or []] or [F(0)])
                k = 1
                Tm = T
                while k + 1 < len(ms):
                    for q in ms[k - 1].iter("time"):
                        Tm = F(int(q.findtext("beats")) * 4, int(q.findtext("beat-type")))
                    a, b = ms[k], ms[k + 1]
                    if (
                        Tm
                        and span(a)
                        and span(b)
                        and span(a) + span(b) == Tm
                        and b.find("attributes/time") is None
                        and not any(z.tag == "barline" for z in list(a) + list(b))
                        and (b.find("print") is None)
                    ):
                        for o in P:
                            om = o.findall("measure")
                            if len(om) <= k + 1:
                                continue
                            join(om[k], om[k + 1])
                            o.remove(om[k + 1])
                        flag((pn, 0, f"bar {no + k + 1}: two halves read as two bars, joined"))
                        ms = p.findall("measure")
                    k += 1
            if pi == 0:  # two bars read as one
                k = 0
                Tm = T
                while k < len(ms):
                    for q in ms[k].iter("time"):
                        if q.findtext("beats"):
                            Tm = F(int(q.findtext("beats")) * 4, int(q.findtext("beat-type")))
                    L = NS.get(id(ms[k])) or []
                    if Tm and L and max(n.on + n.dur for n in L) > Tm:
                        if max(n.on + n.dur for n in L) == 2 * Tm and stray(ms, k, Tm):
                            k += 1
                            continue
                        how = cut(P, k, Tm)
                        if how:
                            ms = p.findall("measure")
                            flag(
                                (
                                    pn,
                                    0,
                                    f"bar {no + k + 1}: "
                                    + (
                                        "two bars read as one, cut at the bar line"
                                        if how == "seen"
                                        else "printed with no bar line after it: cut into two bars"
                                    ),
                                )
                            )
                    k += 1
            for k, m in enumerate(ms):
                q = m.find("attributes/time")
                if q is not None and q.findtext("beats"):
                    T_ = F(int(q.findtext("beats")) * 4, int(q.findtext("beat-type")))
                if id(m) in MISSED:
                    odd_n.append(
                        (pn, 0, f"bar {no + k + 1}{' of staff %d' % (pi + 1) if pi else ''}: no notes read, left empty")
                    )
                if id(m) in HIGH and pi == 0:
                    odd_n.append(
                        (
                            pn,
                            0,
                            f"bar {no + k + 1}: notes an octave above where they're printed, from here on this line: right only under an 8va",
                        )
                    )
                ns = NS.get(id(m)) or []
                div = DIVS.get(id(m), 1)
                if not ns or T_ is None:
                    continue
                got = max(n.on + n.dur for n in ns)
                if got < T_:  # a small note taken for a grace note
                    g = [n for n in ns if n.grace]
                    if len(g) == 1 and got + TY.get(g[0].el.findtext("type"), 0) == T_ and pi == 0:
                        n = g[0]
                        d = T_ - got
                        n.el.remove(n.el.find("grace"))
                        ET.SubElement(n.el, "duration").text = str(int(d * div))
                        n.dur = d
                        n.grace = False
                        for o in ns:
                            if o is not n and o.on >= n.on and ns.index(o) > ns.index(n):
                                o.on += d
                        got = T_
                if got > T_ and triplet(ms, k, T_):
                    got = T_
                    notes_.append(
                        (
                            pn,
                            0,
                            f"bar {no + k + 1}{' of staff %d' % (pi + 1) if pi else ''}: three notes joined as a triplet, so that the bar adds up",
                        )
                    )
                if got != T_ and not (len(ns) == 1 and ns[0].rest):
                    sp = lambda z: max([n.on + n.dur for n in NS.get(id(z)) or []] or [F(0)])
                    whole = got < T_ and any(
                        0 <= j < len(ms) and sp(ms[j]) + got == T_ and ms[max(j, k)].find("print") is not None
                        for j in (k - 1, k + 1)
                    )  # one bar over the end of a line
                    if (got > T_ or not (k == 0 and no == 0)) and not whole:
                        try:
                            why = mend(
                                ms,
                                k,
                                T_,
                                {
                                    (n.on, n.dur * F(3, 2))
                                    for n in (
                                        NS.get(id(P[0].findall("measure")[k])) or []
                                        if pi and k < len(P[0].findall("measure"))
                                        else []
                                    )
                                    if n.el.find("time-modification") is not None
                                },
                                [sp(ms[j]) for j in (k - 1, k + 1) if 0 <= j < len(ms)],
                            )
                            for side in (
                                1,
                                -1,
                            ):  # one bar over the end of a line: the other half says how long this one is
                                j = k + side
                                if why or pi or not 0 < j < len(ms) or ms[max(j, k)].find("print") is None:
                                    continue
                                o = sp(ms[j])
                                if 0 < o < T_ and T_ - o < got and got < T_ and (side == 1 or (0, no + j) in got_):
                                    why = mend(ms, k, T_ - o)
                        except Exception:
                            if DEBUG:
                                raise
                            why = None
                        ns = NS.get(id(m)) or []
                        new = max(n.on + n.dur for n in ns)
                        if DEBUG and why:
                            print(
                                "MEND",
                                pn,
                                "bar",
                                no + k + 1,
                                "staff",
                                pi + 1,
                                float(got),
                                "->",
                                float(new),
                                "of",
                                float(T_),
                                why,
                            )
                        if why and "short" in why:
                            notes_.append(
                                (
                                    pn,
                                    0,
                                    f"bar {no + k + 1}{' of staff %d' % (pi + 1) if pi else ''}: an eighth note printed after a dotted eighth, written as a sixteenth, so that the bar adds up",
                                )
                            )
                        if why and "?" in why:
                            notes_.append(
                                (
                                    pn,
                                    0,
                                    f"bar {no + k + 1}{' of staff %d' % (pi + 1) if pi else ''}: three notes joined as a triplet, so that the bar adds up",
                                )
                            )
                        got = new
                if got != T_ and not any(n.rest and n.dur == got and len(ns) == 1 for n in ns):
                    got_[pi, no + k] = got
                    edge = (
                        no + k == 0
                        or t is trees[-1]
                        and k == len(ms) - 1
                        or m.find("barline") is not None
                        or k
                        and ms[k - 1].find("barline") is not None
                    )
                    if (
                        pi
                        and got < T_
                        and (0, no + k) in got_
                        and got_[0, no + k] == got
                        and not any(o[:2] == (0, no + k) for o in odd_)
                    ):
                        continue
                    if not (edge and got < T_):
                        odd_.append((pi, no + k, got, T_, pn))
            if pi == 0:
                T1 = T_
        T = T1 if P else T
        no += len(P[0].findall("measure")) if P else 0
    ok_ = {
        (k, got)
        for pi, k, got, T_, pn in odd_
        if pi == 0 and got < T_ and any((0, j) in got_ and got_[0, j] + got == T_ for j in (k - 1, k + 1))
    }
    said = {}
    tell = {}
    for t in notes_ + odd_n:
        flag(t)
    for pi, k, got, T_, pn in odd_:
        if got < T_ and any((pi, j) in got_ and got_[pi, j] + got == T_ for j in (k - 1, k + 1)):
            continue  # one bar in two parts, over the end of a line or a repeat
        if (k, got) in ok_ or said.get(k) == got:
            continue  # the other staves of the same bar
        said.setdefault(k, got)
        tell.setdefault((pn, pi), []).append((k + 1, got, T_))
    for (pn, pi), L in tell.items():
        w = " of staff %d" % (pi + 1) if pi else ""
        if len(L) > 3:
            flag(
                (
                    pn,
                    0,
                    f"bars {', '.join(str(l[0]) for l in L)}{w}: do not add up to {' or '.join(sorted({'%g' % float(l[2]) for l in L}))} beats",
                )
            )
        else:
            for k, got, T_ in L:
                flag((pn, 0, f"bar {k}{w}: adds up to {round(float(got), 2):g} beats, not {float(T_):g}"))


def keys(trees, song):
    """a key signature misread on one line: the lines before and after say what it is"""
    L = []  # [bar index, the key elements of all the staves, fifths] at each start of a line or change
    want = None
    if song and song.key:
        m = re.match(r"([A-G])([#b]?)(m(?!aj))?", song.key)
        if m:
            want = (
                {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F": -1}[m[1]]
                + {"#": 7, "b": -7, "": 0}[m[2]]
                - (3 if m[3] else 0)
            )
    lines = []
    k = 0
    cur = None
    for t in trees:
        P = [p.findall("measure") for p in t.findall("part")]
        for i in range(len(P[0]) if P else 0):
            ms = [p[i] for p in P if i < len(p)]
            pr = ms[0].find("print")
            ks = [q for m in ms for q in m.iter("key")]
            f = collections.Counter(int(q.findtext("fifths") or 0) for q in ks)
            new = i == 0 or pr is not None
            if new:
                lines.append(
                    dict(
                        ms=[],
                        f=None,
                        ks=[],
                        mid=False,
                        dbl=k > 0
                        and any(
                            b.findtext("bar-style") in ("light-light", "light-heavy")
                            for b in (last.findall("barline") if last is not None else [])
                        ),
                    )
                )
            if new and f:
                v = {q for q in f}
                lines[-1]["f"] = cur = (
                    want if want in v and len(v) > 1 else cur if cur in v and len(v) > 1 else f.most_common(1)[0][0]
                )
                lines[-1]["ks"] = ks
                lines[-1]["split"] = len(v) > 1
            elif new:
                lines[-1]["f"] = cur
            elif f:
                lines[-1]["mid"] = True
                cur = f.most_common(1)[0][0]
            lines[-1]["ms"] += ms
            lines[-1]["end"] = cur
            last = ms[0]
            k += 1
    fs = [l["f"] for l in lines]
    for i, l in enumerate(lines):
        a = lines[i - 1]["end"] if i else None
        b = next((o for o in fs[i + 1 : i + 2]), None)
        bb = fs[i + 2] if i + 2 < len(fs) else None
        new = l["f"]
        if l["f"] is None:
            continue
        if i and a is not None and l["f"] != a and not l["mid"]:
            if b == a or b is None and not l["dbl"] and a == want:
                new = a
            elif b is not None and b != l["f"] and bb == a:
                new = a
            elif b is not None and b != l["f"] and b != a and bb in (b, None):
                new = b  # the naturals that cancel the old key, read as flats or sharps
        if i == 0 and len(fs) > 2 and b == bb and b != l["f"] and (b == want or l["f"] != want) and not l["mid"]:
            new = b
        if new != l["f"] or l.get("split"):
            for q in l["ks"]:
                q.find("fifths").text = str(new)
            old = l["f"]
            l["f"] = new
            fs[i] = new
            if l["end"] == old:
                l["end"] = new
            if old != new:
                respell(l["ms"], old, new)
        if i and b == l["f"] and (bb is None or bb == b):
            keys.ok |= {id(m) for m in l["ms"]}


keys.ok = set()


def respell(ms, old, new):
    S = "FCGDAEB"
    alt = lambda f, s: 1 if f > S.index(s) else -1 if -f > 6 - S.index(s) else 0
    for m in ms:
        seen = set()
        for n in m.iter("note"):
            p = n.find("pitch")
            if p is None:
                continue
            s = p.findtext("step")
            o = p.findtext("octave")
            a = int(p.findtext("alter") or 0)
            if n.find("accidental") is not None:
                seen.add((s, o))
                continue
            if (s, o) in seen or alt(old, s) == alt(new, s) or a != alt(old, s):
                continue
            e = p.find("alter")
            if e is None:
                e = ET.Element("alter")
                p.insert(1, e)
            e.text = str(alt(new, s))


def triplet(ms, k, T):
    """three equal notes that must fill the time of two: the 3 over them was not seen"""
    m = ms[k]
    ns = NS.get(id(m)) or []
    got = max(n.on + n.dur for n in ns)
    d = got - T
    runs = []
    for v in {(n.staff, n.voice) for n in ns}:
        L = [n for n in ns if (n.staff, n.voice) == v and not n.chord and not n.grace]
        if not L or L[-1].on + L[-1].dur <= T:
            continue
        i = 0
        R = []
        while i < len(L):
            j = i
            while j + 1 < len(L) and L[j + 1].dur == L[i].dur and L[j + 1].on == L[j].on + L[j].dur:
                j += 1
            R.append((i, j))
            i = j + 1
        c = [
            (i, j)
            for i, j in R
            if L[i].dur == d
            and j - i == 2
            and L[i].el.find("dot") is None
            and L[i].el.find("time-modification") is None
            and not all(n.rest for n in L[i : j + 1])
            and (L[i].on / d).denominator == 1
        ]
        if L[-1].on + L[-1].dur != got or len(c) != 1:
            return False
        runs.append((v, L[c[0][0]].on))
    if not runs or d not in (1, F(1, 2), F(1, 4)):
        return False
    div = DIVS[id(m)]
    t = 0
    for e in m:  # every voice must be written from the start of the bar
        if e.tag == "backup":
            if t != int(e.findtext("duration")):
                return False
            t = 0
        elif e.tag == "forward" or e.tag == "note" and e.find("chord") is None:
            t += int(e.findtext("duration") or 0)
    for e in m.iter("duration"):
        e.text = str(int(e.text) * 3)
    a = m.find("attributes")
    if a is None:
        a = ET.Element("attributes")
        pr = m.find("print")
        m.insert(0 if pr is None else list(m).index(pr) + 1, a)
    q = a.find("divisions")
    if q is None:
        q = ET.Element("divisions")
        a.insert(0, q)
    q.text = str(div * 3)
    DIVS[id(m)] = div * 3
    if k + 1 < len(ms):
        a = ms[k + 1].find("attributes")
        if a is None:
            a = ET.Element("attributes")
            pr = ms[k + 1].find("print")
            ms[k + 1].insert(0 if pr is None else list(ms[k + 1]).index(pr) + 1, a)
        if a.find("divisions") is None:
            q = ET.Element("divisions")
            q.text = str(div)
            a.insert(0, q)
    new = {}
    for v, o in runs:
        for n in ns:
            if (n.staff, n.voice) != v or n.grace:
                continue
            i = (n.on - o) / d
            if 0 <= i < 3:
                n.on = o + i * d * F(2, 3)
                n.dur = d * F(2, 3)
                n.el.find("duration").text = str(int(n.dur * div * 3))
                t = ET.SubElement(n.el, "time-modification")
                ET.SubElement(t, "actual-notes").text = "3"
                ET.SubElement(t, "normal-notes").text = "2"
                if not n.chord and i in (0, 2):
                    q = n.el.find("notations")
                    if q is None:
                        q = ET.SubElement(n.el, "notations")
                    ET.SubElement(q, "tuplet", type="start" if i == 0 else "stop", number="1")
            elif i >= 3:
                n.on -= d
            new[id(n)] = 1
    t = F(0)
    D = div * 3
    for e in m:
        if e.tag == "note" and e.find("chord") is None and e.find("grace") is None:
            t += F(int(e.findtext("duration")), D)
        elif e.tag == "forward":
            t += F(int(e.findtext("duration")), D)
        elif e.tag == "backup":
            e.find("duration").text = str(int(t * D))
            t = F(0)
    for i, (me, on, c) in enumerate(put.list):
        if me is m:
            o = runs[0][1]
            put.list[i] = (me, on if on <= o else o + (on - o) * F(2, 3) if on < o + 3 * d else on - d, c)
    for n in ns:
        n.end = T
    return True


PICS = {}
EDGE = {}
HEADS = {}


def ink(p, x0, y0, x1, y1):
    """what is dark in this part of the page, a list of rows"""
    x0, y0, x1, y1 = (max(0, int(round(v))) for v in (x0, y0, x1, y1))
    w = x1 - x0
    if w < 1 or y1 <= y0:
        return []
    d = p.crop((x0, y0, x1, y1)).tobytes()
    return [[v < 140 for v in d[i : i + w]] for i in range(0, len(d), w)]


def blots(R):
    """the separate dark shapes in a part of the page"""
    H = len(R)
    W = len(R[0]) if R else 0
    done = set()
    out = []
    for y in range(H):
        for x in range(W):
            if not R[y][x] or (y, x) in done:
                continue
            C = [(y, x)]
            done.add((y, x))
            i = 0
            while i < len(C):
                a, b = C[i]
                i += 1
                for c in (a - 1, a, a + 1):
                    for d in (b - 1, b, b + 1):
                        if 0 <= c < H and 0 <= d < W and R[c][d] and (c, d) not in done:
                            done.add((c, d))
                            C.append((c, d))
            out.append(C)
    return out


def three(m, x0, x1):
    """a small 3 printed over or under these notes"""
    if id(m) not in PICS:
        return []
    p, u, mid, _ = PICS[id(m)]
    at = []
    for y0, y1 in ((mid - 11.5 * u, mid - 1.9 * u), (mid + 1.9 * u, mid + 10 * u)):
        for C in blots(ink(p, x0, y0, x1, y1)):
            ys = [c[0] for c in C]
            xs = [c[1] for c in C]
            h = max(ys) - min(ys) + 1
            w = max(xs) - min(xs) + 1
            if not (0.7 * u <= h <= 1.7 * u and 0.4 * h <= w <= 0.95 * h):
                continue
            S = set(C)
            t, l = min(ys), min(xs)
            # three strokes one over the other, joined at the right, open at the left
            col = lambda f: [(t + k, l + int(w * f)) in S for k in range(h)]
            runs = lambda c: sum(1 for k, v in enumerate(c) if v and (k == 0 or not c[k - 1]))
            row = lambda f: [k for k in range(w) if (t + int(h * f), l + k) in S]
            a, b = row(0.27), row(0.7)
            if (
                any(runs(col(f)) == 3 for f in (0.45, 0.55))
                and a
                and b
                and runs([k in a for k in range(w)]) <= 2
                and a[-1] > 0.6 * w
                and b[-1] > 0.65 * w
                and min(row(0.36) or [0]) > 0.4 * w
                and min(row(0.55) or [0]) > 0.4 * w
            ):
                at.append(x0 + l + w / 2)
    return at


def dotted(n, loose=True):
    """a dot is printed at the right of this note or rest: a small round spot with white around it, or resting on a line"""
    if id(n.me) not in PICS or n.x is None:
        return False
    p, u, mid, base = PICS[id(n.me)]
    X = getattr(n, "rx", n.x)
    if n.rest:
        y = mid
        a, b, c = 0.2, 2.8, 0.9
    else:
        s = "CDEFGAB".index(n.el.findtext("pitch/step")) + 7 * int(n.el.findtext("pitch/octave")) - base
        y = mid - (s - 4) * u / 2
        a, b, c = 0.6, 2.5, 0.85
    R = ink(p, X + a * u, y - c * u, X + b * u, y + c * u)
    if not R:
        return False
    W = len(R[0])
    line = {k for k, r in enumerate(R) if sum(r) > 0.8 * W}
    for more in (
        set(),
        {k for k, r in enumerate(R) if (r + [False]).index(False) > 0.35 * u},
    ):  # the short line through a low note can touch its dot
        gone = line | more
        for C in blots([[False] * W if k in gone else r for k, r in enumerate(R)]):
            ys = [c[0] for c in C]
            xs = [c[1] for c in C]
            t, h = min(ys), max(ys) - min(ys) + 1
            w = max(xs) - min(xs) + 1
            on = t - 1 in gone or max(ys) + 1 in gone
            if min(xs) == 0 or max(xs) == W - 1 or t == 0 or max(ys) == len(R) - 1:
                continue
            if 0.25 * u <= w <= 0.65 * u and (0.12 if on else 0.25) * u <= h <= 0.65 * u and len(C) > 0.6 * w * h:
                return True
    return loose and not n.rest and n.el.findtext("type") != "whole" and disc(p, u, X, y)


def disc(p, u, X, y):
    """a dot that lies on a staff line or touches its note: a full round spot, white above, below and at its right"""
    x0, y0 = int(round(X - 0.6 * u)), int(round(y - 1.3 * u))
    R = ink(p, x0, y0, X + 3 * u, y + 1.3 * u)
    if not R or x0 < 0 or y0 < 0:
        return False
    H, W = len(R), len(R[0])
    line = {k for k, r in enumerate(R) if sum(r) > 0.8 * W}
    near = line | {k + d for k in line for d in (-1, 1)}
    r = 0.2 * u
    B = range(-int(u * 0.6), int(u * 0.6) + 1)
    IN = [(a, b) for a in B for b in B if a * a + b * b <= r * r]
    OUT = [
        (a, b)
        for a in B
        for b in B
        if (0.42 * u) ** 2 <= a * a + b * b <= (0.56 * u) ** 2 and (b > 0 or abs(a) > -b * 1.7)
    ]
    for cx in range(int(1.0 * u), min(W - int(0.6 * u), int(2.7 * u))):
        for cy in range(int(0.65 * u), min(H, int(1.95 * u) + 1)):
            i = [(cy + a, cx + b) for a, b in IN if 0 <= cy + a < H and cy + a not in line]
            if len(i) < 0.22 * len(IN) or sum(R[a][b] for a, b in i) < 0.93 * len(i):
                continue
            o = [(cy + a, cx + b) for a, b in OUT if 0 <= cy + a < H and 0 <= cx + b < W and cy + a not in near]
            if not o or sum(R[a][b] for a, b in o) > 0.06 * len(o):
                continue
            rows = [
                k for k in range(int(cy - r), int(cy + r) + 2) if 0 <= k < H and k not in near
            ]  # white between the note and the dot
            if any(all(not R[k][c] for k in rows) for c in range(max(0, int(cx - 0.62 * u)), int(cx - r))):
                return True
    # a dot that shows only at one side of its line
    for up in (0, 1):
        Q = R[::-1] if up else R
        gone = {H - 1 - k for k in line} if up else line
        for e in sorted(gone):
            if e + 1 in gone or not 0.55 * u <= e + 2 <= 2.05 * u or e + 2 >= H:
                continue
            for C in blots(Q[e + 2 :]):
                ys = [c[0] for c in C]
                xs = [c[1] for c in C]
                w = max(xs) - min(xs) + 1
                top = [c[1] for c in C if c[0] == 0]
                if (
                    min(ys)
                    or max(ys) + 1 > 0.32 * u
                    or not 0.22 * u <= len(top) <= 0.5 * u
                    or w > 0.55 * u
                    or not 1.05 * u <= (min(xs) + max(xs)) / 2 <= 2.8 * u
                    or max(xs) >= W - 1
                ):
                    continue
                if all(Q[e + 1][x] for x in top) and not any(
                    Q[e + 2][x] for x in range(max(0, min(xs) - 2), min(W, max(xs) + 3)) if x not in top
                ):
                    return True
    return False


def rest8(p, u, mid, x0, x1, quarter=False):
    """where an eighth rest is printed between two places of the staff: a dot high at the left and a stroke going down from it, in the two spaces of the middle"""
    y0 = int(round(mid - 2.6 * u))
    R = ink(p, x0, y0, x1, mid + 2.6 * u)
    out = []
    x0 = max(0, int(round(x0)))
    if not R or len(R[0]) < 0.8 * u:
        return out
    H, W = len(R), len(R[0])
    e = 5 if quarter else 2
    line = {k for k, r in enumerate(R) if sum(r) > 0.62 * W}
    line |= {k + z for k in line for z in (-1, 1) if 0 <= k + z < H and sum(R[k + z]) > 0.3 * W}
    G = [[False] * W if k in line else list(r) for k, r in enumerate(R)]
    for k in sorted(line):  # the ink that goes through a line
        a = next((j for j in range(k, -1, -1) if j not in line), None)
        b = next((j for j in range(k, H) if j not in line), None)
        if a is None or b is None:
            continue
        for x in range(W):
            G[k][x] = (
                R[k][x]
                and any(R[a][z] for z in range(max(0, x - e), min(W, x + e + 1)))
                and any(R[b][z] for z in range(max(0, x - e), min(W, x + e + 1)))
            )
    for C in blots(G):
        ys = [c[0] for c in C]
        xs = [c[1] for c in C]
        t, l = min(ys), min(xs)
        h = max(ys) - t + 1
        w = max(xs) - l + 1
        if quarter:  # a tall crooked stroke over the middle of the staff, with no straight stem in it
            if (
                2.2 * u <= h <= 3.3 * u
                and 0.65 * u <= w <= 1.35 * u
                and abs(t + h / 2 + y0 - mid) < 0.45 * u
                and l > 0
                and l + w < W
                and max(sum(1 for y, x in C if x == z) for z in set(xs)) < 0.62 * h
                and 0.25 * w * h < len(C) < 0.62 * w * h
            ):
                out.append(x0 + l + w / 2)
            continue
        if (
            not (
                1.35 * u <= h <= 2.8 * u
                and 0.6 * u <= w <= 1.65 * u
                and -1.2 * u <= t + y0 - mid <= -0.4 * u
                and 0.5 * u <= t + h + y0 - mid <= 2.1 * u
            )
            or l == 0
            or l + w >= W
        ):
            continue
        S = set(C)
        row = lambda f: [x for x in range(w) if (t + int(h * f), l + x) in S]
        a, b = sorted({x for f in (0.08, 0.13, 0.18, 0.25) for x in row(f)}), row(0.75)
        if (
            len(C) > 0.55 * w * h
            or not a
            or not b
            or a[0] > 0.35 * w
            or b[-1] - b[0] > 0.5 * w
            or a[-1] < 0.6 * w
            or b[-1] > 0.8 * w
        ):
            continue
        out.append(x0 + l + w / 2)
    return out


def bare(n):
    """nothing at all is printed just at the right of this note"""
    p, u, mid, base = PICS[id(n.me)]
    if n.rest:
        return False
    q = "CDEFGAB".index(n.el.findtext("pitch/step")) + 7 * int(n.el.findtext("pitch/octave")) - base
    y = mid - (q - 4) * u / 2
    R = ink(p, n.x + 0.85 * u, y - 0.7 * u, n.x + 1.9 * u, y + 0.7 * u)
    return bool(R) and sum(sum(r) for r in R if sum(r) < 0.8 * len(r)) < 0.03 * len(R) * len(R[0])


def spaces(n, w=1.1):
    """how much ink there is in each space of the staff where this rest stands"""
    p, u, mid, base = PICS[id(n.me)]
    out = []
    for k in (-1.5, -0.5, 0.5, 1.5):
        R = [
            r
            for r in ink(
                p,
                getattr(n, "rx", n.x) - w * u,
                mid + k * u - 0.28 * u,
                getattr(n, "rx", n.x) + w * u,
                mid + k * u + 0.28 * u,
            )
            if sum(r) < 0.8 * len(r)
        ]
        out.append(sum(map(sum, R)) / max(1, sum(map(len, R))))
    return out


def mend(ms, k, T, others=(), beside=()):
    """a bar that does not add up, put right where the page or the other voice says how: a dot, a gap, a rest that is not there, triplets"""
    m = ms[k]
    ns = NS.get(id(m)) or []
    div = DIVS.get(id(m), 1)
    V = {}
    why = []
    kinds = [e.tag for e in m if e.tag is not ET.Comment]
    body = [i for i, t in enumerate(kinds) if t in ("note", "backup", "forward")]
    if not body or any(t not in ("note", "backup", "forward") for t in kinds[body[0] : body[-1] + 1]):
        return None
    for n in ns:
        L = V.setdefault((n.staff, n.voice), [])
        if n.chord and L:
            L[-1]["c"].append(n)
        elif n.grace:
            L.append(dict(n=n, c=[], on=n.on, dur=F(0), gap=F(0), g=True, tup=None))
        else:
            e = max([q["on"] + q["dur"] for q in L] or [F(0)])
            L.append(dict(n=n, c=[], on=n.on, dur=n.dur, gap=n.on - e, g=False, tup=None))
    if any(q["gap"] < 0 for L in V.values() for q in L):
        return None
    end = lambda L: sum((q["gap"] + q["dur"] for q in L), F(0))
    old = {v: [(q["on"], q["dur"], q) for q in L if not q["g"]] for v, L in V.items()}
    most = max(map(end, V.values()))
    mate = lambda v, q: [
        z
        for w, L in V.items()
        if w != v and w[0] == v[0]
        for z in L
        if z["on"] == q["on"] and not z["g"] and not z["n"].rest and not q["n"].rest
    ]

    def shape(q, ty, dots):
        for n in [q["n"]] + q["c"]:
            n.new = (ty, dots)
        q["new"] = (ty, dots)
        q["dur"] = F(TY[ty]) * (F(2) - F(1, 2**dots))

    ty = lambda q: q["n"].el.findtext("type")
    dots = lambda q: len(q["n"].el.findall("dot"))
    plain = lambda q: q["n"].el.find("time-modification") is None and ty(q) in TY
    seen = id(m) in PICS
    changed = False

    def over(v, L, d):
        g = [q for q in L if q["gap"] >= d and not q["g"]]
        c = [(q, z) for q in L if not q["g"] and plain(q) for z in mate(v, q) if q["dur"] - z["dur"] == d and plain(z)]
        if len({id(q) for q, _ in c}) > 1:  # several: the one after which the two voices go on together

            def after(q):
                W = next((w for w in V.values() if any(z is q for z in w)), [])
                i = next(i for i, z in enumerate(W) if z is q)
                return next((z["n"].x for z in W[i + 1 :] if not z["g"] and not z["n"].rest), None)

            u = PICS[id(m)][1] if seen else 14
            c = [(q, z) for q, z in c if None not in (after(q), after(z)) and abs(after(q) - after(z)) < u * 1.3]
        if len(c) >= 1 and len({id(q) for q, _ in c}) == 1:
            q, z = c[0]
            shape(q, ty(z), dots(z))
            return "voices"
        if len(g) == 1:
            g[0]["gap"] -= d
            return "gap"
        if sum(q["gap"] for q in L) == d:
            for q in L:
                q["gap"] = F(0)
            return "gap"
        z = [q for q in L if not q["g"]]
        md = [
            q["n"].el.find("time-modification") is not None for q in z
        ]  # the end of a triplet that was not seen as part of it
        for i in range(1, len(z)):
            for j in range(i + 1, len(z) + 1):
                if (
                    md[i - 1]
                    and not any(md[i:j])
                    and not (j < len(z) and md[j])
                    and sum(q["dur"] for q in z[i:j]) == 3 * d
                    and all(plain(q) for q in z[i:j])
                    and (sum(q["dur"] for q in z[:j]) - d).denominator == 1
                ):
                    for q in z[i:j]:
                        q["dur"] = q["dur"] * F(2, 3)
                        q["tup"] = "in"
                    return "triplet"

        def empty(q):
            i = L.index(q)
            p, u, mid, _ = PICS[id(m)]
            if (
                max(spaces(q["n"])) >= 0.03
                or not 0 < i < len(L) - 1
                or None in (L[i - 1]["n"].x, L[i + 1]["n"].x)
                or L[i - 1]["n"].rest
                or L[i + 1]["n"].rest
            ):
                return False
            R = ink(p, L[i - 1]["n"].x + 1.2 * u, mid - 1.6 * u, L[i + 1]["n"].x - 1.1 * u, mid + 1.6 * u)
            return sum(1 for w in R if any(w) and sum(w) < 0.6 * len(w)) < 0.6 * u

        if seen and v[0] == 1:
            r = [
                q
                for q in L
                if q["n"].rest
                and q["dur"] == d
                and q["n"].x is not None
                and (
                    empty(q)
                    or q is L[0]
                    and q["n"].x < EDGE.get(id(m), 0)
                    or q is L[0]
                    and len(L) > 1
                    and L[1]["n"].x is not None
                    and getattr(q["n"], "rx", 0) > L[1]["n"].x
                    or any(
                        abs(h[0] - getattr(q["n"], "rx", q["n"].x)) < PICS[id(m)][1] * 0.7 for h in HEADS.get(id(m), ())
                    )
                )
            ]
            if len(r) == 1:
                L.remove(r[0])
                return "no rest"
            r = [q for q in L if not q["g"] and dots(q) == 1 and plain(q) and q["dur"] / 3 == d]
            s = [q for q in r if q["n"].x is not None and not dotted(q["n"]) and bare(q["n"])]
            if len(s) == 1 or len(r) == 1 and v[1] != 1 and not dotted(r[0]["n"]):
                shape((s or r)[0], ty((s or r)[0]), 0)
                return "dot off"
            r = []
            for i, q in enumerate(L):
                if (
                    not (0 < i < len(L) - 1 and q["n"].rest and ty(q) == "quarter" and not dots(q) and d == F(1, 2))
                    or L[i - 1]["n"].rest
                    or L[i + 1]["n"].rest
                    or None in (L[i - 1]["n"].x, L[i + 1]["n"].x)
                ):
                    continue
                p, u, mid, _ = PICS[id(m)]
                R = ink(p, L[i - 1]["n"].x + 1.2 * u, mid - 2.4 * u, L[i + 1]["n"].x - 1.1 * u, mid + 2.4 * u)
                h = [z for z, w in enumerate(R) if any(w) and sum(w) < 0.5 * len(w)]
                if h and 1.5 * u < h[-1] - h[0] < 2.45 * u:
                    r.append(q)
            if len(r) == 1:
                shape(r[0], "eighth", 0)
                return "rest"
        # triplets whose 3 was not seen: every set of them that makes the bar right, each one with a 3 printed over its middle or the same one in the other voice
        A = [q for q in L if not q["g"]]
        sets = []

        def go(i, t, left, c):
            if left == 0:
                sets.append(list(c))
                return
            if i >= len(A) or left <= 0 or len(sets) > 50:
                return
            q = A[i]
            if not q["gap"] and plain(q) and not dots(q) and t.denominator == 1:
                for u in (F(2), F(1)):
                    j = i
                    s = F(0)
                    while j < len(A) and s < u * 3 / 2 and plain(A[j]) and not dots(A[j]) and not A[j]["gap"]:
                        s += A[j]["dur"]
                        j += 1
                    if (
                        s == u * 3 / 2
                        and 2 <= j - i <= 4
                        and all(z["dur"] in (u / 2, u, u / 4) for z in A[i:j])
                        and not all(z["n"].rest for z in A[i:j])
                        and left >= u / 2
                        and (loose or sign(A, i, j, t))
                    ):
                        go(j, t + u, left - u / 2, c + [(i, j, u)])
            go(i + 1, t + q["gap"] + q["dur"], left, c)

        go(0, F(0), d, [])
        if not sets and seen and v[0] == 1 and d > F(1, 2):
            loose.append(1)
            go(0, F(0), d, [])
            loose.clear()
            n_ = [sum(sign(A, *z[:2], A[z[0]]["on"]) for z in c) for c in sets]
            sets = [c for c, x in zip(sets, n_) if x and x == max(n_)]
            if len(sets) != 1:
                sets = []
        if not sets:  # three equal notes and no 3 seen: said in the report
            c = [
                (i, i + 3, A[i]["dur"] * 2)
                for i in range(len(A) - 2)
                if len({z["dur"] for z in A[i : i + 3]}) == 1
                and A[i]["dur"] == d
                and (d >= 1 or len(V) == 1)
                and all(plain(z) and not dots(z) and not z["n"].rest for z in A[i : i + 3])
                and not any(z["gap"] for z in A[i : i + 3])
                and (A[i]["on"] / d).denominator == 1
            ]
            if len(c) == 1:
                sets = (c,)
                unsure.append(1)
        if len(sets) != 1:
            return None
        for z in sets[0]:
            triple(A, *z)
        return "triplet"

    def more(v, L, d):
        z = [q for q in L if not q["g"]]
        p, u, mid, _ = PICS[id(m)]
        at = lambda q: getattr(q["n"], "rx", q["n"].x)

        # a note or a rest where nothing is printed
        def nothing(q):
            if at(q) is None or q["c"]:
                return False
            if q["n"].rest:  # nothing from the note before it to the note after it: its own place is only a guess
                i = z.index(q)
                l = at(z[i - 1]) + 1.2 * u if i else at(q) - 1.5 * u
                h = at(z[i + 1]) - u if i + 1 < len(z) else at(q) + 1.5 * u
                return (
                    l < h
                    and max(spaces(q["n"], 0.8)) < 0.03
                    and (
                        h - l < 0.5 * u
                        or sum(
                            1 for r in ink(p, l, mid - 1.6 * u, h, mid + 1.6 * u) if any(r) and sum(r) < 0.6 * len(r)
                        )
                        < 0.6 * u
                    )
                )
            y = (
                mid
                - (
                    "CDEFGAB".index(q["n"].el.findtext("pitch/step"))
                    + 7 * int(q["n"].el.findtext("pitch/octave"))
                    - PICS[id(m)][3]
                    - 4
                )
                * u
                / 2
            )
            R = [
                r
                for r in ink(p, at(q) - 0.6 * u, y - 0.45 * u, at(q) + 0.6 * u, y + 0.45 * u)
                if sum(r) < 0.97 * len(r)
            ]
            return sum(map(sum, R)) < 0.12 * max(1, sum(map(len, R)))

        r = [
            q
            for q in z
            if q["dur"] == d
            and (
                nothing(q)
                or q is z[-1]
                and len(z) > 1
                and q["n"].rest
                and None not in (at(q), at(z[-2]))
                and at(q) - at(z[-2]) < 1.3 * u
            )
        ]
        if len(r) == 1:
            L.remove(r[0])
            return "nothing there"
        # nothing but triplets
        w_ = {(ty(q), dots(q)) for q in z}
        if (
            len(w_) == 1
            and len(z) in (3, 6, 9, 12)
            and not any(q["gap"] or q["n"].rest or dots(q) for q in z)
            and ty(z[0]) in TY
            and F(TY[ty(z[0])]) * 2 * len(z) / 3 == T
            and (
                any(q["n"].el.find("time-modification") is not None for q in z)
                or None not in (at(z[0]), at(z[-1]))
                and three(m, at(z[0]) - u, at(z[-1]) + u)
            )
        ):
            for q in z:
                for n in [q["n"]] + q["c"]:
                    for e in n.el.findall("time-modification"):
                        n.el.remove(e)
                    for w in n.el.findall("notations"):
                        for e in w.findall("tuplet"):
                            w.remove(e)
                q["dur"] = F(TY[ty(q)])
            for i in range(0, len(z), 3):
                triple(z, i, i + 3, 0)
            return "triplet"
        # an eighth rest read as a quarter one
        r = [
            q
            for q in z
            if q["n"].rest
            and ty(q) == "quarter"
            and not dots(q)
            and d == F(1, 2)
            and at(q) is not None
            and (
                any(abs(x - at(q)) < u for x in rest8(p, u, mid, at(q) - 1.7 * u, at(q) + 1.7 * u))
                or 0 < z.index(q) < len(z) - 1
                and None not in (at(z[z.index(q) - 1]), at(z[z.index(q) + 1]))
                and rest8(p, u, mid, at(z[z.index(q) - 1]) + 0.8 * u, at(z[z.index(q) + 1]) - 0.6 * u)
            )
        ]
        if len(r) == 1:
            shape(r[0], "eighth", 0)
            return "rest"
        # the rest that ends the bar before, taken in with this one
        if (
            len(z) > 2
            and z[0]["n"].rest
            and z[1]["n"].rest
            and z[0]["dur"] == d
            and plain(z[0])
            and None not in (at(z[0]), at(z[1]))
            and at(z[1]) - at(z[0]) < 1.7 * u
        ):
            L.remove(z[0])
            return "no rest"
        # what follows a dotted note goes with it: 8. 16
        r = [
            b
            for a, b in zip(z, z[1:])
            if plain(a)
            and plain(b)
            and dots(a) == 1
            and not dots(b)
            and b["dur"] == 2 * d
            and a["dur"] == 3 * d
            and not b["gap"]
            and not b["n"].rest
        ]
        if len(r) == 1 and d == F(1, 4):
            shape(r[0], "16th", 0)
            return "short"
        # the dot printed there is the other voice's
        r = [
            q
            for q in z
            if dots(q) == 1
            and plain(q)
            and not q["n"].rest
            and q["dur"] / 3 == d
            and any(
                dots(o) == 1 and w != v and w[0] == v[0] and o["on"] == q["on"] and not o["n"].rest and dotted(o["n"])
                for w, W in V.items()
                for o in W
                if not o["g"]
            )
        ]
        if len(r) == 1:
            shape(r[0], ty(r[0]), 0)
            return "dot off"
        # a note that fills the bar, and another voice after it
        if (
            len(z) > 1
            and z[0]["dur"] == T
            and not z[0]["n"].rest
            and d < T
            and not any(w[0] == v[0] and w != v and end(W) > T - d for w, W in V.items() if W and W[0]["dur"] != T)
        ):
            i = L.index(z[0]) + 1
            w = (v[0], max(k[1] for k in V) + 1)
            V2 = L[i:]
            del L[i:]
            for q in V2:
                for n in [q["n"]] + q["c"]:
                    n.voice = w[1]
                    if n.el.find("voice") is None:
                        ET.SubElement(n.el, "voice")
                    n.el.find("voice").text = str(w[1])
            V2[0]["gap"] += T - d
            V[w] = V2
            old[w] = [(q["on"], q["dur"], q) for q in V2 if not q["g"]]
            old[v] = [o for o in old[v] if not any(o[2] is q for q in V2)]
            return "voice"
        return None

    def sign(A, i, j, t):
        if (t, A[i]["dur"]) in others and (t + A[i]["dur"] * F(2, 3), A[i + 1]["dur"]) in others:
            return True
        if any(
            z["on"] == t
            and z["n"].el.find("time-modification") is not None
            and z["n"].dur * F(3, 2) == A[i]["dur"]
            and z["n"].staff == A[i]["n"].staff
            for w in V.values()
            for z in w
        ):
            return True
        x = [z["n"].x for z in A[i:j] if z["n"].x is not None]
        if not seen or len(x) < 2:
            return False
        a, b = min(x), max(x)
        u = PICS[id(m)][1]
        return any(abs(z - (a + b) / 2) < max((b - a) * 0.3, u * 1.2) for z in three(m, a - u, b + u))

    def triple(A, i, j, u):
        for x in range(i, j):
            thirds[A[x]["on"]] = A[x]["dur"]
        for x in range(i, j):
            A[x]["dur"] = A[x]["dur"] * F(2, 3)
            A[x]["tup"] = "start" if x == i else "stop" if x == j - 1 else "in"

    thirds = {}
    unsure = []
    loose = []
    for v, L in list(V.items()):
        d = end(L) - T
        if d <= 0:
            continue
        was = dict(thirds)
        r = None
        if was:  # a note of this voice inside the triplet of the other one
            O = {
                z["on"]: sum((q["gap"] + q["dur"] for q in w[:i] if not q["g"]), F(0)) + z["gap"]
                for w in V.values()
                if w is not L
                for i, z in enumerate(w)
                if z["on"] in was and z["tup"]
            }
            h = [q for q in L if not q["g"] and q["on"] in O and q["dur"] == was[q["on"]]]
            if h and end(L) - sum(q["dur"] for q in h) / 3 - T <= sum(q["gap"] for q in L):
                keep_ = [(q["gap"], q["dur"]) for q in L]
                t = F(0)
                for q in L:
                    if q["g"]:
                        continue
                    if q in h:
                        q["gap"] = O[q["on"]] - t
                        q["dur"] = q["dur"] * F(2, 3)
                        q["tup"] = "in"
                    t += q["gap"] + q["dur"]
                if end(L) == T and all(q["gap"] >= 0 for q in L):
                    why.append("triplet")
                    continue
                for q, (a_, b_) in zip(L, keep_):
                    q["gap"], q["dur"] = a_, b_
                    q["tup"] = None
        r = over(v, L, d)
        if not r and seen and v[0] == 1:
            r = more(v, L, d)
        if r:
            why.append(r)
    if most < T and seen:
        for v, L in V.items():
            for w, W in V.items():
                if (
                    v == w
                    or v[0] != 1
                    or w[0] != 1
                    or len(W) < 2
                    or not L
                    or W[-1]["g"]
                    or L[-1]["g"]
                    or not L[-1]["dur"]
                    or why
                ):
                    continue
                q = W[-1]
                b = end(W) - q["dur"] - q["gap"]
                if (
                    end(L) + q["dur"] == T
                    and b < end(L)
                    and None not in (q["n"].x, W[-2]["n"].x, L[-1]["n"].x)
                    and q["n"].x - W[-2]["n"].x
                    > 1.6
                    * max(
                        [z["n"].x - y["n"].x for y, z in zip(W[:-1], W[1:-1]) if None not in (y["n"].x, z["n"].x)]
                        or [99]
                    )
                ):
                    W.pop()
                    q["gap"] = F(0)
                    L.append(q)
                    why.append("other voice")
                    for n in [q["n"]] + q["c"]:
                        n.voice = v[1]
                        n.el.find("voice").text = str(v[1])
                    old[w] = [o for o in old[w] if o[2] is not q]
                    old[v].append((q["on"], q["dur"], q))
        most = max(map(end, V.values()))
    if most < T and seen:
        for v, L in V.items():
            d = T - end(L)
            if end(L) != most or v[0] != 1:
                continue
            if any(q["g"] for q in L):  # small notes that are not small
                g = [q for q in L if q["g"]]
                s = sum(F(TY.get(ty(q), 9)) for q in g)
                if len(g) == 1 and s < d and not mate(v, g[0]):
                    r = [
                        q
                        for q in L
                        if not q["g"] and not dots(q) and plain(q) and q["dur"] / 2 == d - s and dotted(q["n"])
                    ]
                    if len(r) == 1:
                        g[0]["g"] = False
                        g[0]["dur"] = s
                        g[0]["n"].real = True
                        shape(r[0], ty(r[0]), 1)
                        why.append("grace")
                        break
            r = [
                q
                for q in L
                if not q["g"]
                and not dots(q)
                and plain(q)
                and q["dur"] / 2 == d
                and any(dotted(n) for n in [q["n"]] + q["c"])
            ]
            z = [q for q in r if any(dotted(n, False) for n in [q["n"]] + q["c"])]
            if len(z) == 1:
                r = z
            if len(r) == 1:
                shape(r[0], ty(r[0]), 1)
                why.append("dot")
                break
            c = [
                (q, z)
                for q in L
                if not q["g"] and plain(q)
                for z in mate(v, q)
                if z["dur"] - q["dur"] == d and plain(z)
            ]
            if len({id(q) for q, _ in c}) == 1:
                q, z = c[0]
                shape(q, ty(z), dots(z))
                why.append("voices")
                break
            if d == F(1, 2):  # an eighth rest that was not read
                p, u, mid, _ = PICS[id(m)]
                at = lambda q: getattr(q["n"], "rx", q["n"].x)
                z = [q for q in L if not q["g"]]
                X = [at(q) for q in z]
                found = []
                if None not in X and X == sorted(X):
                    a_ = EDGE.get(id(m)) or X[0] - 4 * u
                    every = [at(q) for W in V.values() for q in W if at(q) is not None]
                    for i, (l, h) in enumerate(zip([a_] + X, X + [X[-1] + 3.5 * u])):
                        found += [
                            (i, x)
                            for x in rest8(p, u, mid, l + (0.7 * u if i else 0), h - (0.7 * u if i < len(X) else 0))
                            if not any(abs(x - y) < 0.8 * u for y in every)
                        ]
                if len(found) == 1:
                    i, x = found[0]
                    e = ET.Element("note")
                    ET.SubElement(e, "rest")
                    ET.SubElement(e, "duration").text = "1"
                    ET.SubElement(e, "voice").text = str(v[1])
                    ET.SubElement(e, "type").text = "eighth"
                    if m.find("note/staff") is not None:
                        ET.SubElement(e, "staff").text = str(v[0])
                    n = N()
                    n.el = e
                    n.me = m
                    n.dur = d
                    n.rest = True
                    n.grace = n.chord = n.stop = False
                    n.voice = v[1]
                    n.staff = v[0]
                    n.on = F(0)
                    n.x = x
                    n.y = mid
                    n.words = {}
                    n.fill = []
                    n.end = T
                    L.insert(
                        L.index(z[i]) if i < len(z) else len(L),
                        dict(n=n, c=[], on=F(-1), dur=d, gap=F(0), g=False, tup=None),
                    )
                    why.append("rest seen")
                    break
            r = [
                q
                for q in L
                if q is L[-1]
                and q["n"].rest
                and q["n"].x is not None
                and max(spaces(q["n"])) < 0.03
                and end(L) - q["dur"] + 0 in {T - b for b in beside}
            ]
            if len(r) == 1:
                L.remove(r[0])
                why.append("no rest")
                break
    if not why or max(map(end, V.values())) != T:
        for n in ns:
            vars(n).pop("new", None)
            vars(n).pop("real", None)
        return None
    # written again, voice after voice
    a = m.find("attributes")
    D = div
    for L in V.values():
        for q in L:
            for f in (q["dur"], q["gap"]):
                D = D * (f * D).denominator
    if D != div:
        if a is None:
            a = ET.Element("attributes")
            pr = m.find("print")
            m.insert(0 if pr is None else list(m).index(pr) + 1, a)
        q = a.find("divisions")
        if q is None:
            q = ET.Element("divisions")
            a.insert(0, q)
        q.text = str(D)
        DIVS[id(m)] = D
        if k + 1 < len(ms):
            a = ms[k + 1].find("attributes")
            if a is None:
                a = ET.Element("attributes")
                pr = ms[k + 1].find("print")
                ms[k + 1].insert(0 if pr is None else list(ms[k + 1]).index(pr) + 1, a)
            if a.find("divisions") is None:
                q = ET.Element("divisions")
                q.text = str(div)
                a.insert(0, q)
    els = [e for e in m if e.tag in ("note", "backup", "forward")]
    at = list(m).index(els[0])
    for e in els:
        m.remove(e)
    out = []
    before = F(0)
    keep = []

    def gap(tag, d):
        e = ET.Element(tag)
        ET.SubElement(e, "duration").text = str(int(d * D))
        return e

    for i, (v, L) in enumerate(V.items()):
        if i and before:
            out.append(gap("backup", before))
        t = F(0)
        for q in L:
            if q["gap"]:
                out.append(gap("forward", q["gap"]))
                t += q["gap"]
            q["to"] = t
            for n in [q["n"]] + q["c"]:
                n.on = t
                if getattr(n, "real", False):
                    n.grace = False
                    g = n.el.find("grace")
                    n.el.remove(g)
                    ET.SubElement(n.el, "duration")
                if not n.grace:
                    n.dur = q["dur"]
                    n.el.find("duration").text = str(int(q["dur"] * D))
                if hasattr(n, "new"):
                    y, dd = n.new
                    del n.new
                    for z in n.el.findall("dot"):
                        n.el.remove(z)
                    if n.el.find("type") is None:
                        ET.SubElement(n.el, "type")
                    n.el.find("type").text = y
                    for _ in range(dd):
                        n.el.insert(list(n.el).index(n.el.find("type")) + 1, ET.Element("dot"))
                if q["tup"]:
                    z = ET.SubElement(n.el, "time-modification")
                    ET.SubElement(z, "actual-notes").text = "3"
                    ET.SubElement(z, "normal-notes").text = "2"
                    if not n.chord and q["tup"] != "in":
                        w = n.el.find("notations")
                        if w is None:
                            w = ET.SubElement(n.el, "notations")
                        ET.SubElement(w, "tuplet", type=q["tup"], number="1")
                order(n.el)
                out.append(n.el)
                keep.append(n)
            t += q["dur"]
        before = t
    for i, e in enumerate(out):
        m.insert(at + i, e)
    ns[:] = keep
    stop = max(map(end, V.values()))
    for n in ns:
        n.end = stop

    def moved(on):
        for exact in (True, False):
            for L in old.values():
                for o, d, q in reversed(L):
                    if "to" in q and (o == on if exact else o <= on < o + d):
                        return q["to"] + (on - o) * (q["dur"] / d if d else 0)
        return min(on, stop)

    for i, (me, on, c) in enumerate(put.list):
        if me is m:
            put.list[i] = (me, moved(on), c)
    return why + ["?"] * bool(unsure)


def meter(trees):
    """the time signature: the same for all the staves, and one that the bars agree with"""
    col = []
    T = None  # the bars of the whole song: [the same bar of each staff]
    for t in trees:
        P = [p.findall("measure") for p in t.findall("part")]
        for k in range(len(P[0]) if P else 0):
            col.append([p[k] for p in P if k < len(p)])
    span = lambda m: max([n.on + n.dur for n in NS.get(id(m)) or []] or [F(0)])

    def put_(m, b, u):
        a = m.find("attributes")
        if a is None:
            a = ET.Element("attributes")
            pr = m.find("print")
            m.insert(0 if pr is None else list(m).index(pr) + 1, a)
        for q in a.findall("time"):
            a.remove(q)
        q = ET.Element("time")
        ET.SubElement(q, "beats").text = str(b)
        ET.SubElement(q, "beat-type").text = str(u)
        i = next((i for i, e in enumerate(a) if e.tag not in ("divisions", "key")), len(a))
        a.insert(i, q)

    start = []
    for i, ms in enumerate(col):
        q = ms[0].find("attributes/time")
        if q is not None and q.findtext("beats"):
            start.append((i, int(q.findtext("beats")), int(q.findtext("beat-type"))))
        else:
            for m in ms[1:]:
                a = m.find("attributes")
                for z in a.findall("time") if a is not None else []:
                    a.remove(z)
    seg = [(i, b, u, start[j + 1][0] if j + 1 < len(start) else len(col)) for j, (i, b, u) in enumerate(start)]
    for i, b, u, e in seg:
        T = F(b * 4, u)
        L = [span(ms[0]) for ms in col[i + 1 : e - 1]]
        n = collections.Counter(L)
        top = n.most_common(1)[0] if n else (T, 0)
        new = None
        o = (
            [v for v in n if u == 2 and v != T and v in (4, 6)] if n[T] + max(span(col[i][0]) == T, 0) >= 2 else []
        )  # two time signatures side by side, 3/2 2/2: the bars say which
        if o:
            pass
        elif (
            top[0] != T
            and top[0]
            and top[1] >= 4
            and top[1] >= 0.6 * len(L)
            and n[T] <= 0.2 * len(L)
            and (e - i > 8 or n[T] == 0)
        ):
            v = top[0]
            w = u if v * u / 4 == int(v * u / 4) else 8
            if u == 8 and v == 3:
                new = (6, 8)
            elif v == int(v) and u != 2:
                new = (int(v), 4) if u == 4 or v not in (3, 6) else (int(v * 2), 8)
            else:
                new = (int(v * w / 4), w)
        for m in col[i]:
            put_(m, *(new or (b, u)))
        if o and n[T] + n[o[0]] >= 0.8 * len(L):
            now = T
            for k in range(i + 1, e):
                v = span(col[k][0])
                if v != now and v in (T, o[0]):
                    for m in col[k]:
                        put_(m, int(v / 2), 2)
                    now = v


ORDER = "grace chord pitch rest duration tie voice type dot accidental time-modification stem notehead staff beam notations lyric".split()


def order(n):
    n[:] = sorted(n, key=lambda e: ORDER.index(e.tag) if e.tag in ORDER else 99 if e.tag is ET.Comment else 50)


def length(m):
    t = best = 0
    for e in m:
        d = int(e.findtext("duration") or 0)
        if e.tag == "backup":
            t -= d
        elif e.tag == "forward" or e.tag == "note" and e.find("chord") is None:
            t += d
        best = max(best, t)
    return best


def place_h(me, on, c):
    ns = [n for n in ns_of(me) if n.voice == min(k.voice for k in ns_of(me)) and not n.chord]
    div = read_div(me)
    t = [n for n in ns if n.on <= on < n.on + n.dur] or ns[-1:]
    if not t:
        return
    n = t[-1]
    h = ET.fromstring(harmony(c, int((on - n.on) * div)))
    me.insert(list(me).index(n.el), h)


NS = {}


def ns_of(me):
    return NS.get(id(me), [])


def read_div(me):
    return DIVS.get(id(me), 1)


DIVS = {}
_rm = read_measure


def read_measure(me):
    r = _rm(me)
    NS[id(me)] = r
    DIVS[id(me)] = _rm.div
    return r


def reset():
    for c in (
        part_rows,
        NS,
        DIVS,
        PICS,
        EDGE,
        HEADS,
        MISSED,
        HIGH,
        KEEP,
        read_words.where,
        read_words.rows,
        read_words.piano,
        read_words.bare,
        read_words.low,
        read_words.over,
        POS,
        keys.ok,
        read_chords.dirs,
        read_chords.nums,
        read_signs.found,
        read_signs.under,
        put.list,
        locate.last,
    ):
        c.clear()
    read_chords.added = 0
