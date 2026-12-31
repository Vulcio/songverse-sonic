"""Signs of music drawn as shapes, for a PDF whose program put no music font in it (an old Finale on a Mac): each shape is
compared with Finale's own signs."""

import collections

WIDE, HIGH = 12, 16
# sign: width, height, left edge and lower edge from where it's placed (in spaces of the staff), how many outlines it has,
# and its shape in 12 by 16 points
SIGNS = {
    "16-rest": (1.32, 2.89, -0.01, -2.04, 1, 0x3e03f33fe1f2004104f8cfd8ff87900100200200600400c0),
    "8-rest": (1.02, 1.82, 0.0, -0.97, 1, 0x781fc3fc6fce7f600400c00c008008018010010030020020),
    "C": (1.66, 1.98, 0.02, -1.0, 1, 0x1f838630f71ff1ff1ff0ef00f00f00f01f0070230610c1f0),
    "F": (2.79, 3.05, 0, -2.35, 3, 0x3e047043b63bf3873873b03b032030060040080100600800),
    "G": (2.65, 6.96, -0.03, -2.59, 4, 0x0300480880880700e0380678c86d014013000001c81e80d0),
    "black": (1.15, 1.01, 0.0, -0.51, 1, 0x0780fc1fe3fe7ff7ffffffffffeffeffeffcff87f87f01c0),
    "coda": (2.17, 2.56, -0.12, -0.32, 5, 0x0400400f011830830c30cf0f70c30c30c3081980f0040040),
    "cut": (1.66, 3.15, 0.02, -1.65, 2, 0x0600601f03e663fe3fe3ee20e20e216223e4060060060060),
    "d2": (1.56, 1.98, -0.0, -0.99, 1, 0x1ff71fe1ff0ff8ff8f79f23e0701803c17f27feffe8fc838),
    "d4": (1.59, 1.96, 0.03, -0.96, 1, 0x0fc0f80f00e41ec1dc3bc33c63c43cffffff03c03c03c0fe),
    "d6": (1.3, 2.0, -0.01, -1.04, 2, 0x07818e31e71e71ef04f00f7cf8ef87f0770770738e18c070),
    "d8": (1.23, 2.0, 0.0, -1.01, 3, 0x1f870c606e02f067c67ec3f87fec3fc1fc07c0760630c0f0),
    "dot": (0.31, 0.3, 0.12, -0.09, 1, 0x0f01f83fc7feffeffffffffffffffffff7fe7fe3fc1f80f0),
    "fermata": (2.65, 1.6, 0.01, -0.09, 2, 0x1f01f83f83fc3fc0000000028018018618618e18e1861060),
    "flag-down": (1.14, 3.3, 0.0, -1.16, 1, 0x00400300100100100100300600c030fe0fc0f00c00800800),
    "flag-up": (1.04, 3.14, 0.0, -2.0, 1, 0x800c00e00f00fc03f003800c006002003001001001003002),
    "flag16-up": (1.19, 3.57, 0.0, -2.38, 2, 0x800c00f00fe0878c06f02fe1030004006002001001001002),
    "flat": (0.86, 2.69, 0.0, -0.72, 2, 0xc00c00c00c00c00c00c00c00c7cc1ec0fc1ec38ce0e00800),
    "half": (1.31, 1.06, 0.0, -0.54, 2, 0x07c1fe3f37e17c1781701e03c0680e81e83e87ccfc7f07e0),
    "natural": (0.66, 3.02, -0.0, -1.5, 2, 0xc00c00c00c00fffffff83c03c03c3fffffff003003003003),
    "q-rest": (1.1, 3.13, 0.01, -1.51, 1, 0x1800e007007c0fe1fc7f03e00e00601f8ffef80700180020),
    "segno": (2.08, 2.78, 0.05, 0.0, 3, 0x7c3462c64cece18f167f63f04fc6fc58e1472636e346683c),
    "sharp": (0.95, 2.73, 0.0, -1.35, 2, 0x20c30c30c31ffffffff8c30c30c33ffffffcf0c30c30c300),
    "whole": (1.72, 1.06, -0.02, -0.53, 2, 0x1f03f870c70ee0fe0ff0ff0ff0ff0ff0ff0f70e30c1fc0f8),
}


def contours(e, move):
    """a path's outlines as polygons"""
    out = []
    for q in e:
        a = {k: float(v) for k, v in q.attrib.items() if k in ("x", "y", "x1", "y1", "x2", "y2", "x3", "y3")}
        if q.tag == "moveto":
            out.append([move(a["x"], a["y"])])
        elif not out:
            continue
        elif q.tag == "lineto":
            out[-1].append(move(a["x"], a["y"]))
        elif q.tag == "curveto":
            x0, y0 = out[-1][-1]
            (x1, y1), (x2, y2), (x3, y3) = (move(a[f"x{i}"], a[f"y{i}"]) for i in (1, 2, 3))
            for t in (0.25, 0.5, 0.75, 1):
                u = 1 - t
                out[-1].append(tuple(
                    u**3 * p + 3 * u * u * t * q1 + 3 * u * t * t * q2 + t**3 * q3
                    for p, q1, q2, q3 in ((x0, x1, x2, x3), (y0, y1, y2, y3))
                ))
    return [c for c in out if len(c) > 2]


def around(shape):
    xs = [x for c in shape for x, _ in c]
    ys = [y for c in shape for _, y in c]
    return min(xs), min(ys), max(xs), max(ys)


def mask(shape):
    """the shape in 12 by 16 points, holes left out"""
    from PIL import Image, ImageChops, ImageDraw

    x0, y0, x1, y1 = around(shape)
    k = 4
    out = Image.new("1", (WIDE * k, HIGH * k))
    for c in shape:
        one = Image.new("1", out.size)
        ImageDraw.Draw(one).polygon(
            [((x - x0) / (x1 - x0) * (WIDE * k - 1), (y - y0) / (y1 - y0) * (HIGH * k - 1)) for x, y in c], fill=1
        )
        out = ImageChops.logical_xor(out, one)
    small = out.convert("L").resize((WIDE, HIGH), Image.BOX)
    return int("".join("1" if v > 127 else "0" for v in small.tobytes()), 2)


def thick(bits):
    """the same shape one point larger all around"""
    left = sum(1 << (WIDE * r) for r in range(HIGH))
    side = bits | (bits & ~left) >> 1 | (bits & ~(left << (WIDE - 1))) << 1
    return side | side >> WIDE | side << WIDE & (1 << WIDE * HIGH) - 1


def sign(shape, space):
    """(its name, how large it is beside a usual one, where it's placed) of a shape, or None"""
    x0, y0, x1, y1 = around(shape)
    w, h = (x1 - x0) / space, (y1 - y0) / space
    best = None
    own = None
    for name, (rw, rh, left, low, holes, bits) in SIGNS.items():
        a, b = w / rw, h / rh
        if not (0.6 < a < 1.2 and 0.6 < b < 1.2 and 0.85 < a / b < 1.18) or holes != len(shape):
            continue
        own = own if own is not None else mask(shape)
        # points of one with none of the other's at or beside them
        off = (own & ~thick(bits)).bit_count() + (bits & ~thick(own)).bit_count()
        same = 1 - off / (own.bit_count() + bits.bit_count())
        if same > 0.9 and (best is None or same > best[0]):
            k = (a + b) / 2
            best = same, name, k, (x0 - left * space * k, y1 + low * space * k)
    return best and best[1:]


def staff_space(lines):
    """from line to line of a staff: the gap found most between long level lines"""
    ys = sorted({round(y, 1) for y, wide in lines if wide > 100})
    gaps = collections.Counter(round(b - a, 1) for a, b in zip(ys, ys[1:]) if 3.5 < b - a < 9)
    if sum(gaps.values()) < 4:
        return None
    common = gaps.most_common(1)[0][0]
    near = [g for g in gaps.elements() if abs(g - common) < 0.25]
    return sum(near) / len(near)
