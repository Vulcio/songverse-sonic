"""Runs with homr's Python. For each page picture: homr's notes (page.musicxml), the staves and note heads it saw
(page.json) and the text on the page. Pages of one song follow each other, so the time signature carries over."""

import sys, os, re, json, time
import xml.etree.ElementTree as ET


def cpus():
    """The processors this process may use: in a container, fewer than the machine has."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def use_threads(ort, count):
    """Every model runs on this many threads. Left to itself, ONNX Runtime counts the machine's cores and ties a thread to
    each: in a container given only some of them that fails, one error a thread, and the count is wrong. homr has no
    setting for it, so its sessions are made here. Before homr and RapidOCR are imported."""
    session = ort.InferenceSession

    class Session(session):
        def __init__(self, path_or_bytes, sess_options=None, *args, **kwargs):
            options = sess_options or ort.SessionOptions()
            options.intra_op_num_threads = count
            super().__init__(path_or_bytes, options, *args, **kwargs)

    ort.InferenceSession = Session


class Reader:
    def __init__(self):
        import logging
        import onnxruntime as ort

        ort.set_default_logger_severity(3)
        use_threads(ort, cpus())
        import homr.main as h
        from homr.music_xml_generator import XmlGeneratorArguments, last_time_signatures
        from homr.onnx_providers import cuda_available
        from rapidocr import RapidOCR
        import homr.download_utils as du

        print("  loading the note reader (the first time, it downloads its models)", flush=True)  # progress
        if hasattr(du, "eprint"):
            du.eprint = quiet
        gpu = cuda_available()
        h.download_weights(gpu, gpu, False)
        h.eprint = quiet
        for m in list(sys.modules.values()):
            if getattr(m, "__name__", "").startswith("homr") and hasattr(m, "eprint"):
                m.eprint = quiet
        self.h, self.last = h, last_time_signatures
        self.seen = {}
        one = h.detect_single_staffs
        self.cfg = h.ProcessingConfig(False, False, True, False, -1, gpu, gpu, False, False)
        self.arg = XmlGeneratorArguments(False, None, None)

        def keep(path, config):
            r = one(path, config)
            f = r.to_input_image
            self.seen["heads"] = [
                [*map(float, f((n.box.center[0], n.box.center[1]))), int(n.position), n.stem is not None]
                for s in r.staffs
                for n in s.get_notes()
            ]
            return r

        # systems with fewer staves than others: the top staves, instead of every staff one after the other
        import homr.staff_parsing as sp

        assign = sp._assign_parts
        sp._assign_parts = lambda staffs: assign(staffs) or [tuple(range(len(r.staffs))) for r in staffs]
        h.detect_single_staffs = keep
        self.text = RapidOCR(params={"Global.log_level": "error"})

    def __call__(self, pages):
        """the pages of one song: the time signature carries over"""
        times = None
        for f in pages:
            base = os.path.splitext(f)[0]
            if os.path.exists(base + ".json"):
                upright(base, self.text)
                if os.path.exists(base + ".musicxml"):
                    times = self.last(ET.parse(base + ".musicxml").getroot())
                continue
            self.seen.clear()
            err = None
            try:
                x = self.h.process_image(f, self.cfg, self.arg, times)
                times = self.last(ET.parse(x).getroot())
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            o = self.text(f, use_det=True, use_cls=True, use_rec=True, return_word_box=True)
            out = []  # said each time: the reader keeps what the last call asked for
            for i, (b, t) in enumerate(zip(o.boxes if o.boxes is not None else [], o.txts or [])):
                w = [
                    (str(q[0]), [[float(v) for v in p] for p in q[2]])
                    for q in (o.word_results[i] if o.word_results else [])
                ]
                out.append(
                    dict(
                        x0=float(min(p[0] for p in b)),
                        y0=float(min(p[1] for p in b)),
                        x1=float(max(p[0] for p in b)),
                        y1=float(max(p[1] for p in b)),
                        t=t,
                        s=float(o.scores[i]),
                        w=[(a, min(p[0] for p in q), max(p[0] for p in q)) for a, q in w],
                    )
                )
            st = []
            if os.path.exists(base + ".txt"):
                with open(base + ".txt") as g:
                    st = [[float(v) for v in l.split()[1:]] for l in g if l.strip()]
            with open(base + ".json.part", "w", encoding="utf8") as g:
                json.dump(dict(text=out, staves=st, heads=self.seen.get("heads", []), error=err), g, ensure_ascii=False)
            os.replace(base + ".json.part", base + ".json")
            upright(base, self.text)
            for e in (".txt", "_teaser.png"):
                if os.path.exists(base + e):
                    os.remove(base + e)


def upright(base, text):
    """the text reader takes some words for upside down (tou - jours read as touuu - urs): read the unsure ones once more, as they stand"""
    import cv2, numpy as np

    with open(base + ".json", encoding="utf8") as g:
        d = json.load(g)
    if d.get("upright"):
        return
    im = None
    for t in d["text"]:
        w = t.get("w") or []
        back = any(q[1] < p[1] for p, q in zip(w, w[1:]))
        if t["s"] >= 0.9 and not back or t["y1"] - t["y0"] > 1.8 * (t["x1"] - t["x0"]):
            continue
        if im is None:
            im = cv2.imdecode(np.fromfile(base + ".png", np.uint8), cv2.IMREAD_COLOR)  # a path with accents too
        x0, x1 = max(0, int(t["x0"]) - 3), int(t["x1"]) + 4
        c = im[max(0, int(t["y0"]) - 3) : int(t["y1"]) + 4, x0:x1]
        if not c.size:
            continue
        r = text(c, use_det=False, use_cls=False, use_rec=True, return_word_box=True)
        if not r.txts or not r.txts[0].strip() or r.scores[0] < (0.6 if back else t["s"] + 0.02):
            continue
        size = lambda q: sum(ch.isalnum() for ch in q)
        if not back and (
            size(r.txts[0]) < size(t["t"])
            or re.match(r"(Do|R[ée]|Mi|Fa|Sol|La|Si)(?![a-zé])", t["t"])
            and not re.match(r"(Do|R[ée]|Mi|Fa|Sol|La|Si)(?![a-zé])", r.txts[0])
        ):
            continue  # lost a letter or a small 7
        i = r.word_results[0]
        u = c.shape[1] / i.line_txt_len if i.line_txt_len else 0
        t.update(
            t=r.txts[0],
            s=float(r.scores[0]),
            w=[("".join(q), float(x0 + u * min(k)), float(x0 + u * (max(k) + 1))) for q, k in zip(i.words, i.word_cols)]
            if u
            else [],
            was=t["t"],
        )
    d["upright"] = 1
    with open(base + ".json.part", "w", encoding="utf8") as g:
        json.dump(d, g, ensure_ascii=False)
    os.replace(base + ".json.part", base + ".json")


def quiet(*a, **k):
    pass
