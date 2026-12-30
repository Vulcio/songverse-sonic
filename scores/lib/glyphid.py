import io, hashlib, struct, logging

logging.getLogger("fontTools").setLevel(logging.ERROR)
from fontTools.ttLib import TTFont


def glyphs(buf):
    """glyph number -> (signature, bounds in em, contours) for a TrueType font, reading only head/loca/glyf"""
    T = TTFont(io.BytesIO(buf), lazy=True)
    u = T["head"].unitsPerEm
    n = T["maxp"].numGlyphs
    T.setGlyphOrder([f"g{i}" for i in range(n)])
    G = T["glyf"]
    out = {}
    for i in range(n):
        try:
            g = G[f"g{i}"]
            if g.numberOfContours == 0:
                continue
            c, e, fl = g.getCoordinates(G)
        except Exception:
            continue
        P = [(round(x * 1000 / u), round(y * 1000 / u)) for x, y in c]
        if not P:
            continue
        xs = [p[0] for p in P]
        ys = [p[1] for p in P]
        out[i] = (
            hashlib.md5(repr(sorted(P)).encode()).hexdigest()[:8],
            (min(xs), min(ys), max(xs), max(ys)),
            (P, list(e)),
        )
    return out
