"""The segno and the coda sign on a picture: found by their shape, above a line of music."""

import re, base64

SHAPES = {  # 12 pixels between two staff lines
    "segno C": "iVBORw0KGgoAAAANSUhEUgAAABgAAAAaCAAAAACI1MMvAAAB0UlEQVQoFW3BT0jTYRzA4c/XOTuE4EESIekP08qaSFAktdSaVIfIpMMoaJZiyRgoNIJkEqGjZEGEDE1KiUhCrB0MKbNNBiLUgqwmIlRgJSZLykh3yLffu62bzyOKtYmCudan84UX3SYMyw55tA6DKN7bl9fPQfVjAZpv9daiiVoqIZpdFoXgCYiUHxkmSZSvpcPDnQtwzcsf60JsI0miSt8OnCJe9CN3rBh3Z089KaJyfrpvQ3zamk240j5CmqiCL6YXFWi/rQsfNpEm6sxDsgJ1GBq7Ao14g2c9GES93gPYbpQxai8PyUwRzFgAUXj8GA40N8XfbWV286r5Wy4gilXnA5Jqe4GXweNVGESBar/6F83WvYP/RGF445pAM990kyYx/86mDHDeJ8nVSYqUTNLn5HNxfpcvjOH6ZZKkYJbuBo4+Gz3EmOcVmKe3oMlIx3Z/Vv/p83cBFbi0wpV2NFHA4jbTVA7a+OGVihCaKKDu3mANiU+WTGjx7Y6iiYJwZfUTPh78ui+SSfBkzSCaKBLW71P5tHnheRUBV78DTRTetp566DsHx4bmbXmRDDRRsdL9ISCxdxLyFncNbyBJlGt8wIJhqXXoV6GjIYsUUaztH9evpAHLqiH4AAAAAElFTkSuQmCC",
    "coda": "iVBORw0KGgoAAAANSUhEUgAAABsAAAAgCAAAAADGAlznAAAB+0lEQVQoFW3BX2jNYRjA8e/jWJaYmUSWwlzsLeLshIm0XaCpmdxMabEbOWqtiFcSvUSNNXezcjNX1PK3hLlZEZNFxuk4Ke8uWNvahfYnR2yP3zk79d74fEQJ/vplZQSiBN44SyBK4I2zBKIE3jhLIEqB9r9988jUbm5YQoEocwaSn4jNxGYocUnmiJLXdyArV+rirrp5mNY28kTJyeyY4vJpb5zNbMtyvYUcUSJ/tqapfD/PG2c510HRq01ERIncagFn8cZZBnZCfQ8RUSKJFNzfhzfOMrt8mti3FYAokEoAn9fjjbOw/QPcSAKiQNtFYHwR3jgL9S9gz2NAFNjfC0zNxxtn4fA9WDhaBKJAIgWxafDGWTjeDaQqQPTgOINZiCUgO1heDkNjgFlMp2jFD/6vT3R8lr1pWPoRhnadaoUzd4EnGykTBXa/hJIx8MZZaOoBhstAFLhwDeQXeOMsNDyHNV8AUaC/BhgpxRtnIZ6Go12AKKBrR+B1Fd44i5b+hmc1gCiR8+3QcQJvnMUbWJcSQJTI6IZJap/ijbN0noTuQ0REyelpgr5qb5ydjH+n8TY5ouRdusqqByXGHTvSS+3DBeSIMqfrbFYq06t/Tsaa24vJE6Ugc/Pd14ni6rrGlRSIEnjjLIEogTfOEogSeOMsgSjBxJ0tVQT/ADenw5nkPOmiAAAAAElFTkSuQmCC",
    "segno A": "iVBORw0KGgoAAAANSUhEUgAAABYAAAAiCAAAAAB+NHZcAAACuUlEQVQoFW3B60tTYRgA8Od5z/vubOaad+1iZW3eV2aWZas0S6hY0M2yKIoKpL/HT0FZRBcpukkpFcEgt2xlmjJ1Ybo1kyynzdzl7Jz36UNf/f2QYDlIetqUjIQz7dkKgKYYaZUxXSCRjPl945YDrjyhaOxntCQDDYFEsb7OoRhznmkqEjL2IbY/SwqGlAq+9QRjacuxCw6hj3/MabTpXEFKBUY1r3dOPXS1iv/2/GqoFGAIJO1LuGr4YSDTfaIYf7zMbs4FABNS2vumuTw4Ztm2QcjB9zV1GRJAQdI+PC112zRmUSj54mdTKZcKIJKcejp1cHsW1xmL9BQ0FIDkCEjyr+eWrWnnOsm0gck6h0qEUkFKa/M3ela6jxdiyJtbZgKr2ZQ2IZHUX3eObLzUaAsMrV6K8M2lOWkzkpRsquvJQsOp0m8Li54RU0trGZiQpMET7zt9yh4n2H1PolB1rdnKkMAwIOrr9mKu/UL47oRSe9GViUhg6PF5GuvyLxa27h31YlN9MWdIkIx4vm4qH370Va8470xgidUszUiw+LpjusTtuPcuYXO27VopAIkjwfzDjhlx5phnMDyt7j7nEgoARzLmeu+Ectzlf3DSG8zY31qZJQCRZPL7p+n8omi+IzHi+Rh3nd26AgCJSMaXeGC2ppgtDb/qSbafzAOBBAQ6m3tjc1nJSE8+eFbfXsEsSGBIjY/7tzg5/jEgeHPmSgtXkUhDGe+PNubJxMBkjsP/rOVktookdUVO+QobzIv+R0Fri/1xQZvdgkRAqf7vNSVq6FZXlPZd7k+errIgAVGot2hPhhq5fj+u7joykXd4vYIEOn1+t6NWsN/Pb0+IrWuFu97MkcCg8VDlKsVIBLr7Zjesqz66RqpIQIkUqJwZqIV9A1m7q/M5U5CACOE/I6UxswBARILl/ANQzlcQu9ADsAAAAABJRU5ErkJggg==",
    "segno B": "iVBORw0KGgoAAAANSUhEUgAAABkAAAAkCAAAAABZZs7MAAAC2klEQVQoFXXB60/WdQDG4c/95fRwKhGLoLmFKHTCF8zVXFS2uVBbyorFllaz0+a0VCA3prGkxYtQZMJmm67DqDZWy3UYq6Qpa/MFWWFR4iYtIxIyQdcjJx9+d09/gNclcx0yhih+JUpfkCEZYSRABqbP9fZOFW2qzBIwnpMjkmSYP9XZdyGR/VDdygx8/oP15SJJxqP7uyYMWTW7l0F3a9v9EiAzfXj/n0Qydx6qDHOd/U1lQYDsSzs+mQGTUru3RIMtqzZmIUDmm/pB0hNRVtnL1bnxjweeWR4QINP16khsRd7sko0V6TrTvnZNDATIDG89nrphy8LcgjT0W++DS4MQIPvy1qNzBbteyMZcOzl77w0gATJTHW0Xue3AwzGHyTei7YsDRiAT9df3J0LlnspMet5c90RKyIsFQIZ/jhz5I5HxwFOrcpr7Nsd/UtW6fIEM0YWWrjguerqwffrG0ausaF2ZDjLMJz5tPmOHRRljUWQoba3KABnsy+8cHDFJsnDRvupMkDFEo22HZwyYpGUHVmeAjEkMdZ04nTD/C8RebLglgAz/9n14bCISSU65ubxiU2kaIBMNNPbNIgxCizY0FhuBTKK3/mxkhBRZKmx+MkaSTKJ316/zMrHKwp4JE+5pr0gDZPzXoXfHyJ/PfG1Nd9fQrPVYS0kKyDg69/ZJVf083PjI3GedP865qLkmlyCDr42P61LH4u1LU66c+PrL39Mf310aJEMkNLPvi5eqs2a/O/v30YGovKkqGxkMTG672nxX+Kp1KIpPeeGWbQWSAcOxnctfX3L6lW/nkMh+tqEoyICZbztYW39Td8M4KD87/tyOgiBjzFjTqb1Vqe81XpRT7ouN7KzNlYzN5Psdd7TcHo7X/xI5FOev3lwcJGP8/Z6BuufziL/VORqlLlhfVxYIMknDnyceLUk1Yx/1/FBas7Y4DSRjbCtgmfnzg7fenelIBJnr+A/4RU4Qns3ScQAAAABJRU5ErkJggg==",
    "segno D": "iVBORw0KGgoAAAANSUhEUgAAABMAAAAlCAAAAACFGI2gAAACNElEQVQoFWXBa0yNARjA8f9zKsrJXFbHpXVZW9rCFnOvsJW1lCa5hFpl08asdZatEJUvWXI9ajJpQo01NreJTSjrg7akaZYPWjbOokxkTpfzeN/yrd9PlClEmULUkbpA+G+waiAl2iLqY7On2SyYxkpOJVSEI5pzeyT9eKBgeJm4oDwFRJ1ZTT4ncmcAvVnt9qM+IPo95x6LngXBcGll9NVAQLQ36gser9ahdwoGn67BINq6wY28XktX/vOSIx4YRD8n97C6fv730stbrvhhEh3vvMuuxWMN+bbqKAsmUSa83dd3bL8vE0QxjWY1bi8LYpKoCnD9QGhVTEeVO2cNILr78DLpTnUWH/qT/Ujja2wgKtbNGdVNade8PqW36araCBAV8HJPfxPBSFm9e2eRD4gKhlmF28LkZ4tGzwFEBZM1LjvOyiRRz3FMnkHpB+cxQbS8QBSTddO5EEyiy3siRz/8UgzhjREWQNQz1uHd8KDdhWFldaSAaEDlVnhf8+ijglfymWAQLSryBn6/qHs8DHOP5noh+s0f03jfxdqfSML5MES1+6wrb7kF/VFww0WIIwnRr3ubWfogGOiP62KmIxPRtphxaN6IofgkvpcyEX2cCN4tKzA07iDEkYRo5/ohlj1ciKEuk/gL4YgO2uuIvTUPGN5zf05h3jREtcPeaq3IFvpP1/xNrrKBKPRUPHEGL/n9bmB2crkfIAq4Wm5+GMI3ICljGgZRTKM9TvxDfZkgyhT/AMAM2QFWyZUGAAAAAElFTkSuQmCC",
}
_T = {}


def shapes():
    import cv2, numpy as np

    if not _T:
        for k, v in SHAPES.items():
            a = 255 - cv2.imdecode(np.frombuffer(base64.b64decode(v), np.uint8), 0).astype(np.float32)
            for sc in (0.55, 0.65, 0.75, 0.9, 1.05) if k == "coda" else (0.75, 0.9, 1.05, 1.2):
                _T[k, sc] = cv2.GaussianBlur(
                    cv2.resize(a, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR),
                    (0, 0),
                    0.8,
                )
    return _T


def find(gray, box, unit):
    """[(score, 'segno' or 'coda', size, x, y)] above the staff of this box, in the picture's pixels"""
    import cv2, numpy as np

    top = box[1] - 2 * unit
    y0 = max(0, int(top - 9 * unit))
    y1 = int(top + 0.4 * unit)
    if unit < 5 or y1 - y0 < 4 * unit:
        return []
    a = 255 - np.asarray(gray.crop((0, y0, gray.size[0], y1))).astype(np.float32)
    a = cv2.GaussianBlur(cv2.resize(a, None, fx=12 / unit, fy=12 / unit, interpolation=cv2.INTER_AREA), (0, 0), 0.8)
    I = cv2.integral(a)
    out = []
    for (k, sc), q in shapes().items():
        h, w = q.shape
        if h >= a.shape[0]:
            continue
        m = cv2.matchTemplate(a, q, cv2.TM_CCOEFF_NORMED)
        ink = (I[h:, w:] - I[:-h, w:] - I[h:, :-w] + I[:-h, :-w]) / q.sum()
        m[(ink < 0.5) | (ink > 2)] = 0  # nothing or a black mass there
        for _ in range(3):
            _, v, _, (x, y) = cv2.minMaxLoc(m)
            if v < (0.86 if k == "coda" else 0.79):
                break
            out.append((float(v), k.split()[0], sc, (x + w / 2) * unit / 12, y0 + (y + h / 2) * unit / 12))
            m[max(0, y - 12) : y + 12, max(0, x - 12) : x + 12] = 0
    keep = []
    for o in sorted(out, reverse=True):
        if not any(abs(o[3] - p[3]) < 3 * unit and abs(o[4] - p[4]) < 3 * unit for p in keep):
            keep.append(o)
    return keep


def beside(ocr, x, y, unit):
    """the words just before and just after a sign, on its line or the line above or below"""
    L = R = ""
    for b in sorted(ocr, key=lambda b: b["x0"]):
        c = (b["y0"] + b["y1"]) / 2
        if abs(c - y) > 1.6 * unit or b["x1"] < x - 5 * unit or b["x0"] > x + 5 * unit:
            continue
        t = b["t"]
        w = max(1, b["x1"] - b["x0"])
        k = max(0, min(len(t), round(len(t) * (x - b["x0"]) / w)))
        L += " " + t[:k]
        R += " " + t[k:]
    odd = lambda t: re.sub(r"[^\x00-\u024f\u2019]", " ", t).strip()  # the sign itself, read as a letter
    return odd(L), odd(R)


def goes(L, R, starts):
    """a coda sign: 'to' where one leaves for the coda, 'at' where the coda starts"""
    if re.search(r"coda\W+coda\W*$", L, re.I):
        return "at"
    if (
        re.search(r"(\b(a|al|aI|a1|aH|à la)|fois)\W*\w?$", L)
        or re.search(r"\b(al|to)\W*co?d?a?\W*$", L, re.I)
        or re.search(r"^\W*(al|l)\W*coda", R, re.I)
    ):
        return "to"
    return "at" if starts or re.search("cod", L + R, re.I) else ""
