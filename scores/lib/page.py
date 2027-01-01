"""What a PDF page really shows: its glyphs and paths, with what's clipped away or painted over left out."""

import re, xml.etree.ElementTree as ET, collections
import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)
from pymupdf import mupdf as m
from fontTools.ttLib.standardGlyphOrder import standardGlyphOrder as MAC
from fontTools.agl import toUnicode
from glyphid import glyphs as outline
import outlined

Glyph = collections.namedtuple("Glyph", "x y size font gid ch sig x1")
Path = collections.namedtuple("Path", "kind pts curves bbox white")
# music symbols by outline, so a PDF's own numbering of its font doesn't matter
SYMBOL = {
    "3aecbecd": "q-rest",
    "0532dcb9": "8-rest",
    "bcf4328c": "16-rest",
    "20f54c3c": "G",
    "f12c9828": "G",
    "22ab63c9": "black",
    "9a0e68a1": "black",
    "3496f240": "half",
    "733016a2": "half",
    "f5d17a94": "whole",
    "1e3249b5": "flag-up",
    "d5fa0370": "flag-up",
    "dec32d73": "flag-down",
    "b4ba0344": "flag-down",
    "14aa7619": "dots",
    "ec01c804": "sharp",
    "eccc8b15": "sharp",
    "72fe225a": "flat",
    "c3c98d64": "flat",
    "1d05f1cc": "natural",
    "5955cb62": "segno",
    "410ac3a1": "coda",
    "fa32ed72": "tuplet3",
    "5fcc3cab": "tuplet2",
    "7a09e08e": "tuplet4",
    "1a7bb759": "F",
    "173da517": "cross",
    "4f7ccd08": "16-rest",
    "4c3bea83": "d9",
    "a8c93f57": "natural",
    "46e003e0": "C",
    "c5336049": "cut",
    "09d12c20": "fermata",
    "ce7e3036": "d5",
    "b08a911c": "cross",
    "218c17bc": "whole",
    "9dff7374": "mark",
    "43ed82be": "mark",
    "d4459d02": "mark",
    "ec26af88": "d1",
    "4268c985": "d2",
    "1d52140c": "d3",
    "ca89aa70": "d4",
    "cb6f66f8": "d6",
    "4a07d7ad": "d8",
}


# Finale's fonts, by character: Maestro (old codes) and the standard music codes (SMuFL)
class Cross(str):
    pass  # a head drawn as a cross: spoken, or a clap


class Stroke(Cross):
    pass  # a stroke across the staff: strummed, the rhythm alone


OLD = {
    "c0": Cross("black"),
    "28": "mark",
    "29": "mark",
    "55": "fermata",
    "43": "cut",
    "cf": "black",
    "fa": "half",
    "77": "whole",
    "2e": "dot",
    "26": "G",
    "3f": "F",
    "6a": "flag-up",
    "4a": "flag-down",
    "72": "flag16-up",
    "52": "flag16-down",
    "ce": "q-rest",
    "e4": "8-rest",
    "c5": "16-rest",
    "ee": "half-rest",
    "b7": "whole-rest",
    "23": "sharp",
    "62": "flat",
    "49": "sharp",
    "6e": "natural",
    "25": "segno",
    "de": "coda",
    "63": "C",
    **{"3%d" % i: "d%d" % i for i in range(10)},
}
SMUFL = {
    0xE0A4: "black",
    0xE0A3: "half",
    0xE0A2: "whole",
    0xE1E7: "dot",
    0xE050: "G",
    0xE240: "flag-up",
    0xE241: "flag-down",
    0xE242: "flag16-up",
    0xE243: "flag16-down",
    0xE4E5: "q-rest",
    0xE4E6: "8-rest",
    0xE4E7: "16-rest",
    0xE510: "8va",
    0xE511: "8va",
    0xE512: "8va",
    0xE514: "15ma",
    0xE515: "15ma",
    0xE51C: "8va",
    0xE4E8: "32-rest",
    0xE244: "flag32-up",
    0xE245: "flag32-down",
    0xE263: "double-sharp",
    0xE264: "flat-flat",
    0xE267: "flat",  # a natural first, to end a double flat
    0xE268: "sharp",
    0xE4E4: "half-rest",
    0xE4E3: "whole-rest",
    0xE4F4: "whole-rest",  # off the staff, on a line of its own
    0xE4F5: "half-rest",
    0xE262: "sharp",
    0xE260: "flat",
    0xE261: "natural",
    0xE044: "dots",
    0xE047: "segno",
    0xE048: "coda",
    0xE08A: "C",
    0xE883: "tuplet3",
    0xE882: "tuplet2",
    0xE884: "tuplet4",
    0xE062: "F",
    0xE0A9: Cross("black"),
    **{0xE080 + i: "d%d" % i for i in range(10)},
}
MAESTRO = {
    **dict(
        zip(
            (6, 9, 17, 38, 43, 44, 68, 69, 75, 79, 83, 88, 139, 148, 153, 160, 161, 182, 192, 204),
            "#&.CIJbcjnrw∑¿≈Œœ‰Ó˙",
        )
    ),
    **{19 + i: str(i) for i in range(10)},
    171: "\xab",
}  # its glyphs by place, for PDFs that name none


# Sibelius's fonts come in families (Opus, Helsinki, Reprise, Inkpen2) that put the same sign at the same place: the common
# ones where Maestro has them, and others in "Special"
SIBELIUS = re.compile(r"(Opus|Helsinki|Reprise|Inkpen2?)(Special|Chords)?(Sans)?(Std)?$")
SPECIAL = {
    "65": "black",
    "45": "half",
    "25": "whole",
    "aa": "dot",
    "56": Stroke("black"),
    "2b": Stroke("half"),
}
HARMONICS = {"4f": Cross("black"), "e2": Cross("half")}
# a chord's name: signs of its own for what's written small beside its letter
CHORD_NAMES = {"‹": "m", "¨": "b", "©": "#", "ˆ": "d", "„": "a", "“": "sus", "Œ": "m", "Š": "j", "º": "°"}


def sibelius(font, ch):
    """(the sign, its letter) of a character in one of Sibelius's fonts; None for another font"""
    m_ = SIBELIUS.match(font)
    if not m_:
        return None
    if m_[2] == "Chords":
        return None, CHORD_NAMES.get(ch, ch)
    try:
        code = "%x" % ch[0].encode("mac_roman")[0] if ch else ""
    except UnicodeEncodeError:
        return None, ""  # drawn a second time, by its place in the font
    return SPECIAL.get(code) if m_[2] else HARMONICS.get(code) or OLD.get(code), ""


# MuseScore's music fonts have the standard codes, but for its version 2, which numbered its own signs
MUSESCORE = re.compile(r"(MScore|Leland|Emmentaler|Bravura|Gonville|Petaluma|FinaleMaestro|FinaleBroadway|MuseJazz)(-?\d+)?$")
MUSESCORE2 = {
    0xE100: "whole-rest",
    0xE101: "half-rest",
    0xE107: "q-rest",
    0xE109: "8-rest",
    0xE10A: "16-rest",
    0xE10E: "sharp",
    0xE113: "natural",
    0xE114: "flat",
    0xE12B: "whole",
    0xE12C: "half",
    0xE12D: "black",
    0xE127: "dot",
    0xE190: "flag-up",
    0xE191: "flag16-up",
    0xE194: "flag-down",
    0xE197: "flag16-down",
    0xE19C: "F",
    0xE19E: "G",
}


def musescore(font, ch):
    c = ord(ch[0]) if ch else 0
    if 0x30 <= c <= 0x39:
        return "d" + ch[0]
    return "dot" if c == 0xE043 else MUSESCORE2.get(c) or SMUFL.get(c)


def own_signs(g):
    """drawn by a program other than Finale: its staves can be of any size, and its frames name the song's parts"""
    return bool(g.font == "Outlines" or SIBELIUS.match(g.font) or MUSESCORE.match(g.font))


def chord_font(g):
    m_ = SIBELIUS.match(g.font)
    return bool(m_ and m_[2] == "Chords")


def finale(font, ch, gid):
    if font == "Maestro" and (not ch or "\ue000" <= ch[0] <= "\uf8ff" or ch == "\ufffd") and gid in MAESTRO:
        ch = MAESTRO[gid]
    c = ord(ch[0]) if ch else 0
    if font.startswith("FinaleMaestro") or 0xE000 <= c < 0xF000:
        return SMUFL.get(c)
    if gid == 177:
        return "8-rest"
    if font == "Maestro" and ch == "\xab":
        return "coda"  # its other one, that OLD's other fonts don't have
    if c < 0x100 and "%x" % c in OLD:
        return OLD["%x" % c]
    try:
        return OLD.get("%x" % ch[0].encode("mac_roman")[0])  # the font's codes read as Mac letters
    except (UnicodeEncodeError, IndexError):
        return OLD.get("%x" % (c & 0xFF))


def trace(page):
    b = m.fz_new_buffer(1 << 20)
    o = m.FzOutput(b)
    dev = m.fz_new_trace_device(o)
    p = page.this
    p = p if isinstance(p, m.FzPage) else m.FzPage(p)
    m.fz_run_page(p, dev, m.FzMatrix(), m.FzCookie())
    m.fz_close_device(dev)
    m.fz_close_output(o)
    t = m.fz_buffer_extract(b).decode("utf8", "replace")
    t = re.sub(
        r'<metatext\b.*?">\s*\n|</?(metatext|structure|set_default_colorspaces|layer)\b[^>]*>', "", t, flags=re.S
    )
    t = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", t)
    t = re.sub(r"&#x?[0-9a-fA-F]+;", lambda k: k.group(0) if _okref(k.group(0)) else "", t)
    return ET.iterparse(__import__("io").BytesIO(("<r>" + t + "</r>").encode()), events=("end",))


def _okref(r):
    v = int(r[3:-1], 16) if r[2] in "xX" else int(r[2:-1])
    return v in (9, 10, 13) or 32 <= v < 0xD800 or 0xE000 <= v < 0xFFFE


def mat(s):
    return [float(v) for v in s.split()]


def apply(M, x, y):
    return M[0] * x + M[2] * y + M[4], M[1] * x + M[3] * y + M[5]


def points(e, M):
    pts = []
    curves = 0
    for q in e:
        a = q.attrib
        if q.tag in ("moveto", "lineto"):
            pts.append(apply(M, float(a["x"]), float(a["y"])))
        elif q.tag == "curveto":
            curves += 1
            pts += [apply(M, float(a["x%d" % i]), float(a["y%d" % i])) for i in (1, 2, 3)]
        elif q.tag in ("curvetov", "curvetoy"):
            curves += 1
            k = sorted(a)
            pts += [apply(M, float(a["x%d" % i]), float(a["y%d" % i])) for i in (1, 2, 3) if "x%d" % i in a]
        elif q.tag == "rect":
            x0, y0, x1, y1 = (float(a[k]) for k in ("x0", "y0", "x1", "y1"))
            pts += [apply(M, *p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return pts, curves


def straight(e, M):
    """the lines of a path made of nothing but separate ones; none for a single line, or another drawing"""
    q = list(e)
    if len(q) < 4 or len(q) % 2 or any(a.tag != "moveto" or b.tag != "lineto" for a, b in zip(q[::2], q[1::2])):
        return []
    return [[apply(M, float(k.attrib["x"]), float(k.attrib["y"])) for k in pair] for pair in zip(q[::2], q[1::2])]


def shown(b, c):
    """at least half of a box is inside the clip"""
    ix = min(b[2], c[2]) - max(b[0], c[0])
    iy = min(b[3], c[3]) - max(b[1], c[1])
    return not (ix < -0.3 or iy < -0.3 or ix < 0.5 * (b[2] - b[0]) - 0.3 or iy < 0.5 * (b[3] - b[1]) - 0.3)


def box(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def open_pdf(path):
    """opens a PDF; some saved again on a Mac point their fonts at the wrong place, and their notes and letters vanish"""
    doc = pymupdf.open(path)
    byname = {}
    bad = []
    for x in range(1, doc.xref_length()):
        try:
            o = doc.xref_object(x)
        except Exception:
            continue
        n = re.search(r"/BaseFont /(\S+)", o)
        if not n:
            continue
        if "/Subtype /CIDFontType" in o:
            byname[n[1]] = x
        elif "/Subtype /Type0" in o:
            d = re.search(r"/DescendantFonts \[ (\d+) 0 R", o)
            if d:
                bad.append((x, n[1], int(d[1])))
    for x, n, d in bad:
        if (
            "/CIDFontType" not in doc.xref_object(d)
            and not re.match(r"\s*\[\s*\d+ 0 R", doc.xref_object(d))
            and n in byname
        ):
            doc.xref_set_key(x, "DescendantFonts", "[%d 0 R]" % byname[n])
    return doc


class Fonts:
    def __init__(self, doc):
        self.sig = collections.defaultdict(list)
        seen = set()
        for p in doc:
            for x in p.get_fonts(full=True):
                if x[0] in seen:
                    continue
                seen.add(x[0])
                buf = doc.extract_font(x[0])[3]
                if not buf:
                    continue
                try:
                    self.sig[x[3].split("+")[-1][:20]].append(
                        {k: v[0] for k, v in outline(buf).items() if v[0] in SYMBOL}
                    )
                except Exception:
                    pass

    def symbol(self, font, gid):
        for table in self.sig.get(font.split("+")[-1][:20], []):
            if gid in table:
                s = SYMBOL[table[gid]]
                return Cross("black") if s == "cross" else s


def read_page(doc, pno, fonts):
    page = doc[pno]
    W, H = page.rect.width, page.rect.height
    clips = [(0, 0, W, H)]
    items = []
    root = None
    depth_text = None
    shapes = {}

    def inside(x, y):
        c = clips[-1]
        return c[0] - 0.5 <= x <= c[2] + 0.5 and c[1] - 0.5 <= y <= c[3] + 0.5

    # iterparse gives an element at its end: right for our flat elements (paths, texts, clips)
    for _, e in trace(page):
        t = e.tag
        if t.startswith("clip_") or t == "begin_mask":
            c = clips[-1]
            if t == "clip_path":
                pts, _n = points(e, mat(e.attrib["transform"]))
                if pts:
                    b = box(pts)
                    c = (max(c[0], b[0]), max(c[1], b[1]), min(c[2], b[2]), min(c[3], b[3]))
            clips.append(c)
        elif t == "pop_clip":
            if len(clips) > 1:
                clips.pop()
        elif t in ("fill_path", "stroke_path"):
            if t == "stroke_path" and (lines := straight(e, mat(e.attrib["transform"]))):
                # a staff's five lines in one path
                items += [Path("stroke", pts, 0, box(pts), False) for pts in lines if shown(box(pts), clips[-1])]
                continue
            pts, curves = points(e, mat(e.attrib["transform"]))
            if (
                not curves
                and len(pts) > 16
                and t == "fill_path"
                and max(p[0] for p in pts) - min(p[0] for p in pts) > 6
            ):
                curves = 1  # a slur drawn with many short lines
            if not pts:
                continue
            b = box(pts)
            wide = float(e.attrib.get("linewidth", 0)) * abs(mat(e.attrib["transform"])[0]) if t == "stroke_path" else 0
            if 2.2 < wide < 5 and b[2] - b[0] < 0.1 and b[3] - b[1] > 10:  # a thick bar line drawn with one stroke
                t = "fill_path"
                b = (b[0] - wide / 2, b[1], b[2] + wide / 2, b[3])
                pts = [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]
            col = [float(v) for v in e.attrib.get("color", "0").split()]
            cs = e.attrib.get("colorspace", "")
            white = sum(col) == 0 if "CMYK" in cs else min(col) > 0.95
            if white:
                if t == "fill_path" and b[2] - b[0] > 15 and b[3] - b[1] > 8:
                    items = [i for i in items if not (b[0] <= mid(i)[0] <= b[2] and b[1] <= mid(i)[1] <= b[3])]
                continue
            if not shown(b, clips[-1]):
                continue
            if t == "fill_path" and curves > 5 and b[3] - b[1] < 50:
                M = mat(e.attrib["transform"])
                shapes[len(items)] = outlined.contours(e, lambda x, y: apply(M, x, y))
            items.append(
                Path(
                    "fill" if t == "fill_path" else "dash" if curves and e.attrib.get("dash") else "stroke",
                    pts,
                    curves,
                    b,
                    white,
                )
            )
        elif t == "fill_text":
            M = mat(e.attrib["transform"])
            for sp in e.iter("span"):
                T = mat(sp.attrib["trm"])
                font = sp.attrib["font"].split("+")[-1]
                size = abs(T[3]) ** 1 * (M[2] ** 2 + M[3] ** 2) ** 0.5 if T[3] else abs(T[0])
                for g in sp.iter("g"):
                    x, y = apply(M, float(g.attrib["x"]), float(g.attrib["y"]))
                    adv = float(g.attrib.get("adv", 0)) * abs(T[0] or T[1]) * (M[0] ** 2 + M[1] ** 2) ** 0.5
                    if not inside(x + adv / 2, y - (0.5 if size > 30 else size * 0.3)):
                        continue
                    raw = g.attrib.get("glyph", "")
                    gid = int(raw) if raw.isdigit() else None
                    ch = g.attrib.get("unicode", "")
                    sym = fonts.symbol(font, gid) if gid is not None and "Times" not in font and size > 20 else None
                    if (
                        not sym
                        and (not ch or ch == "\ufffd" or "\ue000" <= ch[0] <= "\uf8ff")
                        and gid is not None
                        and "Times" in font
                        and gid < 258
                    ):
                        ch = toUnicode(MAC[gid]) or " "
                    if "Maestro" in font or font == "Petrucci" or font.startswith("Finale") and "Lyrics" not in font and "Text" not in font:
                        sym = finale(font, ch, gid)
                    if own := sibelius(font, ch):
                        sym, ch = own
                    if MUSESCORE.match(font) and not font.startswith("Finale"):
                        sym = musescore(font, ch)
                    elif re.fullmatch(r"\w+[ _]?Text", font) and (SMUFL.get(ord(ch[0]) if ch else 0) or "")[-2:] in ("va", "ma"):
                        sym = SMUFL[ord(ch[0])]
                    if "BroadwayCopyist" in font:
                        sym = {"#": "sharp", "b": "flat"}.get(ch, sym)
                    items.append(Glyph(x, y, size, font, gid, ch, sym, x + adv))
    if not any(isinstance(i, Glyph) and i.sig in ("G", "F", "black", "half") for i in items):
        items = named(items, shapes)
    for f in {
        i.font for i in items if isinstance(i, Glyph) and "Times" in i.font
    }:  # a font whose letters are only their places in it (6L for Si)
        L = [i for i in items if isinstance(i, Glyph) and i.font == f and i.gid is not None and 3 < i.gid < 258]
        if len(L) > 8 and sum(bool(i.ch) and ord(i.ch[0]) == i.gid for i in L) > 0.8 * len(L):
            items = [
                i._replace(ch=toUnicode(MAC[i.gid]) or " ")
                if isinstance(i, Glyph) and i.font == f and i.gid is not None and i.gid < 258
                else i
                for i in items
            ]
    return list(dict.fromkeys(_round(i) for i in items)), W, H


def named(items, shapes):
    """the signs drawn as shapes, on a page without a music font, by their names"""
    space = outlined.staff_space(
        [(i.bbox[1], i.bbox[2] - i.bbox[0]) for i in items if isinstance(i, Path) and i.bbox[3] - i.bbox[1] < 1]
    )
    if not space:
        return items
    out = list(items)
    for n, shape in shapes.items():
        found = shape and outlined.sign(shape, space)
        if found:
            name, k, (x, y) = found
            out[n] = Glyph(x, y, 4 * space * k, "Outlines", None, "", name, items[n].bbox[2])
    return out


def enlarge(items, k):
    """a page printed smaller, as large as the others"""
    if k == 1:
        return items
    by = lambda b: tuple(round(v * k, 1) for v in b)
    return [
        i._replace(x=round(i.x * k, 1), y=round(i.y * k, 1), x1=round(i.x1 * k, 1), size=round(i.size * k, 1))
        if isinstance(i, Glyph)
        else i._replace(pts=tuple(by(q) for q in i.pts), bbox=by(i.bbox))
        for i in items
    ]


def mid(i):
    return (
        ((i.x + i.x1) / 2, i.y - 1)
        if isinstance(i, Glyph)
        else ((i.bbox[0] + i.bbox[2]) / 2, (i.bbox[1] + i.bbox[3]) / 2)
    )


def _round(i):
    if isinstance(i, Glyph):
        return i._replace(x=round(i.x, 1), y=round(i.y, 1), x1=round(i.x1, 1), size=round(i.size, 1))
    return i._replace(pts=tuple((round(x, 1), round(y, 1)) for x, y in i.pts), bbox=tuple(round(v, 1) for v in i.bbox))
