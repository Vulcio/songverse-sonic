"""Sheet music PDFs (issue #28): what the API takes and gives, with the converter played by a small server."""
import asyncio
import importlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("boto3")
from fastapi.testclient import TestClient  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
KEY = {"X-API-Key": "k"}
PDF = b"%PDF-1.4 a sheet"


@pytest.fixture()
def converter():
    """What it was sent, and what it answers."""
    class Handler(BaseHTTPRequestHandler):
        def answer(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.answer(200, {"status": "ok", "converter": {"name": "jem2xml", "version": 14}})

        def do_POST(self):
            server.got.append((self.headers.get("X-API-Key"), self.rfile.read(int(self.headers["Content-Length"]))))
            self.answer(*server.reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.got = []
    server.reply = (200, {"converter": {"name": "jem2xml", "version": 14}, "musicxml": "<score-partwise/>",
                          "review": {"version": 1, "places": []}})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def load(monkeypatch, tmp_path, url):
    monkeypatch.setenv("DEMUX_API_KEY", "k")
    monkeypatch.setenv("DEMUX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMUX_SCORES_URL", url)
    monkeypatch.setenv("DEMUX_SCORES_KEY", "between-us")
    importlib.reload(importlib.import_module("scores"))
    main = importlib.reload(importlib.import_module("main"))
    main.init_db()
    return main


@pytest.fixture()
def main(monkeypatch, tmp_path, converter):
    yield load(monkeypatch, tmp_path, f"http://127.0.0.1:{converter.server_port}")
    monkeypatch.undo()
    importlib.reload(sys.modules["scores"])


def send(main, **data):
    return TestClient(main.app).post("/api/v1/scores", headers=KEY, data=data, files={"file": ("0217 Nous.pdf", PDF)})


def test_a_pdf_becomes_a_sheet_and_its_report(main, converter):
    client = TestClient(main.app)
    sent = send(main, chordpro="{title: Nous}")
    assert sent.status_code == 202, sent.text
    score = sent.json()
    assert (score["status"], score["source_name"], score["files"]) == ("queued", "0217 Nous", [])
    assert client.get(f"/api/v1/scores/{score['id']}/files/score.musicxml", headers=KEY).status_code == 404

    main.process_score(score["id"])
    key, body = converter.got[0]
    assert key == "between-us" and PDF in body and b"{title: Nous}" in body and b"0217 Nous" in body
    done = client.get(f"/api/v1/scores/{score['id']}", headers=KEY).json()
    assert done["status"] == "completed" and done["converter"] == {"name": "jem2xml", "version": 14}
    files = {f["name"]: client.get(f["download_url"], headers=KEY) for f in done["files"]}
    assert files["score.musicxml"].text == "<score-partwise/>"
    assert files["review.json"].json() == {"version": 1, "places": []}
    # Only its results: not the PDF it was sent.
    assert client.get(f"/api/v1/scores/{score['id']}/files/score.pdf", headers=KEY).status_code == 404

    assert client.delete(f"/api/v1/scores/{score['id']}", headers=KEY).json()["deleted"] is True
    assert client.get(f"/api/v1/scores/{score['id']}", headers=KEY).status_code == 404
    assert not (main.SCORES_DIR / score["id"]).exists()


def test_the_worker_converts_it(main):
    sid = send(main).json()["id"]

    async def until_done():
        main.work_queue = asyncio.PriorityQueue()
        main.queued_work.clear()
        await main.enqueue_score(sid)
        await main.enqueue_score(sid)
        assert main.work_queue.qsize() == 1
        work = asyncio.create_task(main.worker())
        await asyncio.wait_for(main.work_queue.join(), 20)
        work.cancel()

    asyncio.run(until_done())
    assert main.get_score(sid)["status"] == "completed"


def test_what_the_converter_refuses_is_said(main, converter):
    converter.reply = (422, {"detail": "This PDF is protected by a password"})
    sid = send(main, callback_url="https://songverse.example/hook", callback_secret="s").json()["id"]
    main.process_score(sid)
    failed = main.public_score(main.get_score(sid))
    assert (failed["status"], failed["error"], failed["files"]) == ("failed", "This PDF is protected by a password", [])
    with main.db() as conn:
        told = conn.execute("SELECT * FROM notifications WHERE job_id=?", (sid,)).fetchone()
    assert told["event"] == "score.failed" and told["secret"] == "s"
    assert json.loads(told["payload_json"])["score"] == failed


def test_an_answer_that_is_not_one_fails_it(main, converter):
    for reply in ((200, {"musicxml": 3}), (200, []), (500, ["no"])):
        converter.reply = reply
        sid = send(main).json()["id"]
        main.process_score(sid)
        assert main.get_score(sid)["status"] == "failed" and main.get_score(sid)["error"]


def test_a_converter_that_is_away(monkeypatch, tmp_path):
    main = load(monkeypatch, tmp_path, "http://127.0.0.1:9")
    assert main.health()["scores"] == {"enabled": True, "available": False, "converter": None}
    sid = send(main).json()["id"]
    main.process_score(sid)
    assert "can't be reached" in main.get_score(sid)["error"]


def test_health_says_which_converter(main):
    assert main.health()["scores"] == {"enabled": True, "available": True, "converter": {"name": "jem2xml", "version": 14}}
    assert main.models()["scores"]["available"] is True


def test_off_unless_set(monkeypatch, tmp_path):
    main = load(monkeypatch, tmp_path, "")
    assert main.health()["scores"] == {"enabled": False, "available": False, "converter": None}
    assert send(main).status_code == 400


def test_what_is_refused(main, monkeypatch):
    client = TestClient(main.app)
    assert client.post("/api/v1/scores", files={"file": ("a.pdf", PDF)}).status_code == 401
    assert client.post("/api/v1/scores", headers=KEY, files={"file": ("a.pdf", b"RIFF")}).status_code == 400
    assert send(main, chordpro="x" * (256 * 1024 + 1)).status_code == 400
    assert send(main, callback_url="http://127.0.0.1/hook").status_code == 400
    monkeypatch.setattr(main.scores, "MAX_UPLOAD", 4)
    assert send(main).status_code == 413
    assert list(main.SCORES_DIR.iterdir()) == []


def test_a_restart_converts_it_again_and_a_running_one_stays(main):
    sid = send(main).json()["id"]
    with main.db() as conn:
        conn.execute("UPDATE scores SET status='processing' WHERE id=?", (sid,))
    assert TestClient(main.app).delete(f"/api/v1/scores/{sid}", headers=KEY).status_code == 409
    main.init_db()
    assert main.get_score(sid)["status"] == "queued"


@pytest.fixture()
def server(monkeypatch):
    """The converter's own service (scores/server.py), its program replaced: it needs homr and PyMuPDF."""
    monkeypatch.syspath_prepend(str(ROOT / "scores"))
    monkeypatch.setenv("SCORES_KEY", "between-us")
    sys.modules.pop("server", None)
    return importlib.import_module("server")


def test_the_converters_service(server, monkeypatch):
    client = TestClient(server.app)
    assert client.get("/health").json()["converter"] == {"name": "jem2xml", "version": server.VERSION}
    file = {"file": ("0217.pdf", PDF)}
    assert client.post("/convert", files=file).status_code == 401
    key = {"X-API-Key": "between-us"}
    seen = []

    async def converts(source, out, *more):
        seen.append(more)
        Path(out).mkdir()
        (Path(out) / "score.musicxml").write_text("<é/>", encoding="utf8")
        (Path(out) / "review.json").write_text("{}")
        return 0, ""

    monkeypatch.setattr(server, "run", converts)
    done = client.post("/convert", headers=key, files=file, data={"name": "--odd name", "chordpro": "{t: Nous}"})
    assert done.json()["musicxml"] == "<é/>" and done.json()["review"] == {}
    assert seen[0][0] == "--name=--odd name" and seen[0][1].startswith("--chordpro=")

    async def refuses(*args):
        return 3, "This PDF has no pages\n"

    monkeypatch.setattr(server, "run", refuses)
    refused = client.post("/convert", headers=key, files=file)
    assert (refused.status_code, refused.json()["detail"]) == (422, "This PDF has no pages")


def test_a_repeated_chorus_is_read_as_written_out(server, tmp_path, monkeypatch):
    for package in ("pymupdf", "fontTools"):
        pytest.importorskip(package)
    monkeypatch.syspath_prepend(str(ROOT / "scores" / "lib"))
    image = importlib.import_module("image")
    song = tmp_path / "song.cho"
    song.write_text("{start_of_verse}\n[C]Un\n{end_of_verse}\n{start_of_chorus: Refrain}\n[F]Oh\n{end_of_chorus}\n{chorus}\n{start_of_verse}\nDeux\n{end_of_verse}\n{chorus: Fin}\n")
    assert image.Song(song).text == "unohohdeuxoh"


def test_the_converters_service_stops_a_long_one(server, monkeypatch, tmp_path):
    (tmp_path / "convert.py").write_text("import time; time.sleep(60)")
    monkeypatch.setattr(server, "HERE", tmp_path)
    monkeypatch.setattr(server, "TIMEOUT", 0.5)
    long = TestClient(server.app).post("/convert", headers={"X-API-Key": "between-us"}, files={"file": ("a.pdf", PDF)})
    assert long.status_code == 422 and "more than" in long.json()["detail"]


def test_every_model_runs_on_the_containers_processors(monkeypatch):
    """Not on the machine's: ONNX Runtime ties a thread to each of those, and fails for the ones a container isn't given."""
    import types

    monkeypatch.syspath_prepend(str(ROOT / "scores" / "lib"))
    import omr

    class InferenceSession:
        def __init__(self, path_or_bytes, sess_options=None, providers=None):
            self.options, self.providers = sess_options, providers

    ort = types.SimpleNamespace(InferenceSession=InferenceSession, SessionOptions=types.SimpleNamespace)
    omr.use_threads(ort, 3)
    assert ort.InferenceSession("notes.onnx", providers=["CPU"]).options.intra_op_num_threads == 3
    own = types.SimpleNamespace(intra_op_num_threads=0, kept=True)  # RapidOCR gives its own options
    session = ort.InferenceSession("words.onnx", own, providers=["CPU"])
    assert (session.options, session.providers) == (own, ["CPU"])
    assert (own.intra_op_num_threads, own.kept) == (3, True)
    assert 1 <= omr.cpus() <= (os.cpu_count() or 1)


@pytest.fixture()
def reader(monkeypatch):
    """The reader of sheets that are pictures."""
    pytest.importorskip("PIL")
    monkeypatch.syspath_prepend(str(ROOT / "scores" / "lib"))
    return pytest.importorskip("image")


def boxes(*lines):
    """Text as it's read on a page: a line each, its boxes one after the other."""
    return [
        {"x0": 100 * i, "x1": 100 * i + 60, "y0": 50 * y, "y1": 50 * y + 30, "t": t, "s": 1.0, "w": []}
        for y, line in enumerate(lines)
        for i, t in enumerate(line)
    ]


def test_chords_printed_in_english(reader):
    page = boxes(["D", "G", "Em", "BmEm", "F#m7/C#"], ["A", "toi la gloire"], ["A", "Bb"])
    read = [b["t"] for b in reader.english([page])[0]]
    # "A" alone is a chord on a line of chords, and a word in a verse.
    assert read == ["Ré", "Sol", "Mim", "Sim", "Mim", "Fa#m7/Do#", "A", "toi la gloire", "La", "Sib"]
    french = [boxes(["Ré", "Sol", "Mim", "La"], ["D", "D", "D"], ["la gloire"])]
    assert reader.english(french) == french


def test_a_chord_over_a_double_sharp(reader):
    assert reader.aschord("Ré#/Fax")["bacc"] == "x"
    assert reader.aschord("Sol#/S#")["bass"] == "B"
    assert reader.aschord("SiPM7")["acc"] == "b"
    assert "<bass-alter>2</bass-alter>" in reader.harmony(reader.aschord("Ré#/Fax"), 0)


def test_a_letter_in_brackets_isnt_sung(reader):
    assert reader.syllables("comm(e)") == ["comm(e)"]
    assert len(reader.syllables("(Alléluia")) > 2


def test_each_bar_has_its_own_length(reader):
    import xml.etree.ElementTree as ET

    bar = lambda time="": ET.fromstring(f"<measure>{time}</measure>")
    time = "<attributes><time><beats>{}</beats><beat-type>4</beat-type></time></attributes>".format
    bars = [bar(time(4)), bar(), bar(time(3)), bar(time(4))]
    lengths = reader.own_time([[(0, bars[0], []), (1, bars[1], [])], [(2, bars[2], []), (3, bars[3], [])]])
    assert [lengths[id(b)] for b in bars] == [4, 4, 3, 4]


def test_a_word_goes_on_at_the_next_line(reader, tmp_path):
    chart = tmp_path / "song.cho"
    chart.write_text("Al-lé-lu-ia gloire\n", encoding="utf8")
    song = reader.Song(str(chart))  # A0 l1 -2 l3 é4 -5 l6 u7 -8 i9 a10
    syllable = lambda t: {"t": t, "go": False, "cont": False}

    def lines(last, first, end, start):
        reader.read_words.rows[:] = [
            (None, [], 1, None, [(1, [last], (0, end))]),
            (None, [], 1, None, [(1, [first], (start, start + 1))]),
        ]
        reader.go_on(song)
        reader.read_words.rows.clear()
        return last["go"], first["cont"]

    assert lines(syllable("lu"), syllable("ia"), 7, 9) == (True, True)
    assert lines(syllable("ia"), syllable("gloire"), 10, 11) == (False, False)  # another word
    assert lines(syllable("lé"), syllable("ia"), 4, 9) == (False, False)  # some of it wasn't read


class Sibelius:
    """A page as Sibelius draws one: signs by their places in its fonts, a staff of 4.9 points from line to line."""

    def __init__(self, page):
        self.page, self.items, self.top = page, [], 0

    def sign(self, x, y, ch, font="Helsinki", wide=6.2, size=19.6):
        sig, letter = self.page.sibelius(font, ch) or (None, ch)
        self.items.append(self.page.Glyph(x, y, size, font, None, letter, sig, x + wide))

    def text(self, x, y, text, font="TimesNewRomanPSMT", size=10.6, wide=5):
        for i, ch in enumerate(text):
            self.sign(x + i * wide, y, ch, font, wide, size)

    def line(self, x0, y0, x1, y1, kind="stroke"):
        box = (x0, y0, x1, y1)
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)] if kind == "fill" or min(x1 - x0, y1 - y0) > 5 else [(x0, y0), (x1, y1)]
        self.items.append(self.page.Path(kind, corners, 0, box, False))

    def staff(self, top, lines=5, gap=4.9):
        self.top = top
        for i in range(lines):
            self.line(82, top + i * gap, 541, top + i * gap)

    def bar_line(self, x, thick=False):
        self.line(x, self.top, x, self.top + 19.6)
        if thick:
            self.line(x + 2.5, self.top, x + 5.3, self.top + 19.6, "fill")

    def quarter(self, x, step, ch="e", font="HelsinkiSpecial"):
        """`step`: how many places above the bottom line."""
        y = self.top + 19.6 - step * 2.45
        self.sign(x, y, ch, font)
        self.line(x + 5.8, y - 17, x + 5.8, y - 1)


@pytest.fixture()
def drawn(monkeypatch):
    pytest.importorskip("pymupdf")
    for path in ("scores/lib", "scores"):
        monkeypatch.syspath_prepend(str(ROOT / path))
    import page as pages
    import score
    import write

    def convert(page):
        monkeypatch.setattr(score, "open_pdf", lambda path: [None])
        monkeypatch.setattr(score, "Fonts", lambda doc: None)
        monkeypatch.setattr(score, "read_page", lambda doc, n, fonts: (page.items, 612, 792))
        return write.convert("song.pdf")

    return Sibelius(pages), convert


def test_a_sheet_made_with_sibelius(drawn):
    import xml.etree.ElementTree as ET

    page, convert = drawn
    page.text(250, 70, "Quel beau nom", "Papyrus", 27, 12)
    page.staff(150)
    page.sign(85, 164.7, "&")
    page.sign(105, 159.8, "4", size=23.7)
    page.sign(105, 169.6, "4", size=23.7)
    page.line(130, 112, 143, 126)
    page.text(133, 123, "A", "TimesNewRomanPS-BoldMT", 10.8)
    page.text(140, 140, "E‹7", "OpusChords", 12.9)
    page.text(220, 140, "D(„ˆˆ2)/F©", "OpusChords", 12.9)
    for x, step, word in ((140, 0, "Quel"), (170, 1, "beau"), (200, 2, "nom"), (230, 3, "Oh")):
        page.quarter(x, step)
        page.text(x, 195, word, wide=4)
    page.bar_line(270)
    page.text(280, 140, "A5", "OpusChords", 12.9)
    for x in (280, 310, 340):
        page.sign(x, 165.7, "V", "HelsinkiSpecial")
        page.line(x + .5, 164, x + .5, 177)
    page.sign(370, 159.8, "Œ")
    page.bar_line(400)
    page.text(440, 140, "G", "OpusChords", 12.9)  # nothing under it
    page.bar_line(530, thick=True)
    page.staff(260, lines=6, gap=7.2)  # the guitar's strings
    page.staff(400)
    page.sign(85, 414.7, "&")
    for x in (140, 300):  # how a chord is played
        for step in (0, 2, 4, 6):
            page.quarter(x, step, "E")
    page.bar_line(530)

    xml, report, info = convert(page)
    root = ET.fromstring(xml.encode())
    assert root.findtext(".//work-title") == "Quel beau nom"
    bars = root.findall(".//measure")
    assert [[n.findtext("pitch/step") or "rest" for n in b.findall("note")] for b in bars] == [
        ["E", "F", "G", "A"], ["B", "B", "B", "rest"], ["rest"]]
    assert [n.findtext("lyric/text") for n in bars[0].findall("note")] == ["Quel", "beau", "nom", "Oh"]
    assert [n.findtext("notehead") for n in bars[1].findall("note")] == ["slash", "slash", "slash", None]
    chords = [(h.findtext("root/root-step"), h.find("kind").get("text"), h.findtext("bass/bass-step"),
               h.findtext("bass/bass-alter")) for h in root.iter("harmony")]
    assert chords == [("E", "m7", None, None), ("D", "add2", "F", "1"), ("A", "5", None, None), ("G", "", None, None)]
    assert [r.text for r in root.iter("rehearsal")] == ["A"]
    assert bars[-1].findtext("barline/bar-style") == "light-heavy"
    assert [text for _, _, text in report] == ["chords printed after the end to show how they are played, left out"]


def test_a_sheet_made_with_musescore(drawn):
    """Triplets without their figure, an "8va" and a clef that changes within the line."""
    import xml.etree.ElementTree as ET

    page, convert = drawn
    sign = lambda x, y, code: page.items.append(
        page.page.Glyph(x, y, 19.6, "Leland", None, chr(code), page.page.musescore("Leland", chr(code)), x + 5.8))
    y = lambda step: page.top + 19.6 - step * 2.45

    def note(x, step, stem=17):
        sign(x, y(step), 0xE0A4)
        page.line(x + 5.8, y(step) - stem, x + 5.8, y(step) - 1)

    page.staff(150)
    sign(85, y(2), 0xE050)
    sign(105, y(6), 0xE084)
    sign(105, y(2), 0xE084)
    for i in range(12):
        note(125 + i * 12, i % 3)
        if i % 3 == 0:  # one beam over the three
            page.line(130.8 + i * 12, y(0) - 17, 154.8 + i * 12, y(0) - 14.6, "fill")
    page.bar_line(275)
    sign(290, 140, 0xE510)
    page.line(300, 136, 375, 136)
    for x in (290, 310, 330, 350):
        note(x, 3)
    page.bar_line(385)
    sign(390, y(6), 0xE062)
    for x in (410, 440, 470, 500):
        note(x, 3)
    page.bar_line(530, thick=True)

    xml, report, _ = convert(page)
    bars = ET.fromstring(xml.encode()).findall(".//measure")
    pitches = [[n.findtext("pitch/step") + n.findtext("pitch/octave") for n in b.findall("note")] for b in bars]
    assert pitches == [["E4", "F4", "G4"] * 4, ["A5"] * 4, ["C3"] * 4]
    assert {n.findtext("time-modification/actual-notes") for n in bars[0].findall("note")} == {"3"}
    assert bars[2].findtext("attributes/clef/sign") == "F"
    assert report == []


def test_where_a_sheet_sends_back_to(drawn):
    """Endings "1.-3." and "4." side by side, a coda on the line that sends to it, and what isn't printed at all."""
    import xml.etree.ElementTree as ET

    page, convert = drawn

    def music(top, coda=None, segno=None):
        page.staff(top)
        page.sign(85, top + 14.7, "&")
        for x in (110, 220, 330, 440):
            for i in range(4):
                page.quarter(x + i * 24, i)
            page.bar_line(x + 105 if x < 440 else 530)
        for x, ch in ((coda, "\ufb01"), (segno, "%")):
            if x:
                page.items.append(page.page.Glyph(x, top - 8, 19.6, "Petrucci", None, ch, page.page.finale("Petrucci", ch, 1), x + 9))

    def bracket(x0, x1, number):
        y = page.top - 24
        page.line(x0, y, x1, y)
        page.line(x0, y, x0, y + 6)
        page.text(x0 + 4, y + 14, number, wide=4)

    music(150, segno=90)
    page.text(480, 142, "al Coda", wide=4)
    page.sign(110, 159.8, "4", size=23.7)
    page.sign(110, 169.6, "4", size=23.7)
    page.items.append(page.page.Glyph(512, 142, 19.6, "Maestro", None, "\xab", page.page.finale("Maestro", "\xab", 1), 521))
    music(300)
    bracket(220, 323, "1.-3.")
    bracket(326, 433, "4.")
    music(450, coda=328)
    page.line(323, 450, 323, 469.6)  # a double line before the coda
    page.text(270, 442, "D.S. al Coda", wide=4)
    page.text(480, 442, "D.C. al fine", wide=4)

    xml, report, _ = convert(page)
    bars = ET.fromstring(xml.encode()).findall(".//measure")
    at = lambda tag: [i + 1 for i, b in enumerate(bars) if b.find(f".//direction-type/{tag}") is not None]
    endings = [(i + 1, e.get("number")) for i, b in enumerate(bars) for e in b.iter("ending") if e.get("type") == "start"]
    assert endings == [(6, "1, 2, 3"), (7, "4")]
    assert at("segno") == [1]
    assert at("coda") == [11]
    assert [t for _, _, t in report if "few words" not in t] == [
        'bar 12: d.c. al fine: no "Fine" is printed on the sheet'
    ]


def test_chords_beside_other_words(drawn):
    """Names on a line that also has "D.S. al Fine", an ending's number or a name cut by its sharp; a word that starts as one."""
    import xml.etree.ElementTree as ET

    page, convert = drawn
    for top, names in (
        (150, ((110, "La"), (220, "Mim"), (330, "Si"))),
        (300, ((110, "Do"), (119, "#"), (126, "m"), (220, "1.La"), (400, "D.S. al Fine"))),
        (450, ((110, "Ré Mim"), (220, "Répéter"), (330, "Sol7 b 9"))),
    ):
        page.staff(top)
        page.sign(85, top + 14.7, "&")
        for x in (110, 220, 330, 440):
            for i in range(4):
                page.quarter(x + i * 24, i)
                page.text(x + i * 24, top + 45, "la", "Times", 12, 4)
            page.bar_line(x + 105 if x < 440 else 530)
        for x, name in names:
            page.text(x, top - 10, name, "Times", 9, 4)

    xml, _, _ = convert(page)
    bars = ET.fromstring(xml.encode()).findall(".//measure")
    chords = [(i + 1, h.findtext("root/root-step"), h.findtext("root/root-alter"), h.find("kind").get("text"))
              for i, b in enumerate(bars) for h in b.iter("harmony")]
    assert chords == [
        (1, "A", None, ""), (2, "E", None, "m"), (3, "B", None, ""),
        (5, "C", "1", "m"), (6, "A", None, ""),
        (9, "D", None, ""), (9, "E", None, "m"), (11, "G", None, "7b9"),
    ]


def test_a_staff_drawn_as_one_path(monkeypatch):
    pymupdf = pytest.importorskip("pymupdf")
    monkeypatch.syspath_prepend(str(ROOT / "scores" / "lib"))
    import page as pages

    doc = pymupdf.open()
    shape = doc.new_page().new_shape()
    for i in range(5):
        shape.draw_line((70, 150 + 5 * i), (540, 150 + 5 * i))
    shape.finish(width=0.4, closePath=False)
    shape.commit()
    items, _, _ = pages.read_page(doc, 0, pages.Fonts(doc))
    assert [round(i.bbox[1]) for i in items] == [150, 155, 160, 165, 170]


def test_bars_heard_an_octave_off(reader):
    """The heads on the page say where the notes are, unless an "8va" runs over them."""
    import types
    import xml.etree.ElementTree as ET

    from PIL import Image, ImageDraw

    unit, mid = 14, 200
    places = [(60 + 40 * i, 3 + i) for i in range(4)]  # x, and steps above the bottom line
    heads = [(x, mid - (step - 4) * unit / 2, step + 1) for x, step in places]

    def heard(gray, up):
        notes = []
        for x, step in places:
            letter, octave = "CDEFGAB"[(30 + step) % 7], (30 + step) // 7
            el = ET.fromstring(f"<note><pitch><step>{letter}</step><octave>{octave + up}</octave></pitch></note>")
            notes.append(types.SimpleNamespace(staff=1, x=x, rest=False, grace=False, el=el))
        bar = ET.Element("measure")
        reader.HIGH.clear()
        reader.right_octave([(0, bar, notes)], heads, unit, 30, mid, 1, gray)
        return [int(n.el.findtext("pitch/octave")) for n in notes], id(bar) in reader.HIGH

    plain = Image.new("L", (400, 400), 255)
    right = heard(plain, 0)[0]
    assert heard(plain, 1) == heard(plain, -1) == (right, False)
    dashed = plain.copy()
    for x in range(40, 220, 20):
        ImageDraw.Draw(dashed).line((x, 110, x + 12, 110), fill=0, width=2)
    assert heard(dashed, 1) == ([o + 1 for o in right], True)
    slur = plain.copy()
    ImageDraw.Draw(slur).line((40, 110, 220, 110), fill=0, width=2)
    assert heard(slur, 1) == (right, False)


def test_a_sheet_whose_signs_are_shapes(monkeypatch, tmp_path):
    """An old Finale's PDF: no music font, each sign a filled outline, and two voices at one place."""
    import math

    pymupdf = pytest.importorskip("pymupdf")
    for path in ("scores/lib", "scores"):
        monkeypatch.syspath_prepend(str(ROOT / path))
    import write

    doc = pymupdf.open()
    page = doc.new_page()
    space, top = 4.55, 150
    ink = {"color": None, "fill": (0, 0, 0)}

    def oval(x, y, wide, high, tilt=0.0):
        """Placed by its left edge and its middle, in eight curves."""
        shape, cos, sin = page.new_shape(), math.cos(tilt), math.sin(tilt)
        far = math.hypot(wide * cos, high * sin)
        at = lambda u, v: pymupdf.Point(x + far + u * cos + v * sin, y - u * sin + v * cos)
        k = 4 / 3 * math.tan(math.pi / 16)
        for i in range(8):
            a, b = i * math.pi / 4, (i + 1) * math.pi / 4
            p = lambda t, d=0: at(wide * (math.cos(t) - d * math.sin(t)), high * (math.sin(t) + d * math.cos(t)))
            shape.draw_bezier(p(a), p(a, k), p(b, -k), p(b))
        shape.finish(**ink)
        shape.commit()

    def note(x, step, up=True, dotted=False):
        y = top + 4 * space - step * space / 2
        oval(x, y, 0.65 * space, 0.42 * space, 0.5)
        stem = x + 1.13 * space if up else x + 0.1
        page.draw_line((stem, y - 0.6), (stem, y - 16) if up else (stem, y + 16), width=0.4)
        if dotted:
            oval(x + 1.6 * space, y - (space / 2 if step % 2 == 0 else 0), 0.155 * space, 0.155 * space)

    for i in range(5):
        page.draw_line((70, top + i * space), (540, top + i * space), width=0.4)
    for x in (300, 540):
        page.draw_line((x, top + 0.3), (x, top + 4 * space - 0.3), width=0.4)
    for x in (100, 150, 200, 250):
        note(x, 4)
    note(320, 4)
    note(320, 2, up=False, dotted=True)  # the dot between the two is the lower one's
    for x in (370, 420, 470):
        note(x, 3)
    doc.save(tmp_path / "song.pdf")

    xml, _, info = write.convert(str(tmp_path / "song.pdf"))
    assert len(info["bars"]) == 2
    first, second = (bar["ev"] for bar in info["parts"][0])
    assert [[h[0] for h in e.heads] for e in first] == [[4]] * 4
    assert sorted((e.heads[0][0], e.dots) for e in second) == [(2, 1), (3, 0), (3, 0), (3, 0), (4, 0)]
    assert "<dot/>" in xml
