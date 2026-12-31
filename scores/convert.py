"""A sheet music PDF -> MusicXML, with a report of the places to check beside it.

    python convert.py song.pdf out/ [--chordpro song.cho] [--name "JEM0217 Nous"]

Writes out/score.musicxml and out/review.json. A PDF whose music is drawn (made by a notation program) is read from what
it draws; one whose pages are pictures goes through homr, which recognises the notes, and RapidOCR, which reads the words
and chords. A song's ChordPro file corrects the words read on a picture, and checks those of a drawn one.
"""

import argparse
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
# ONNX Runtime, which homr and RapidOCR use, sends Microsoft usage data unless this is set before it's loaded.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

NAME = "jem2xml"
# A new version is offered for the songs an older one converted: raise it when what comes out changes.
VERSION = 16
MAX_PAGES = int(os.getenv("SCORES_MAX_PAGES", "30"))
# What a picture's report only mentions: put right by the converter, or a slip of the ChordPro file.
FOR_INFORMATION = ("printed under th", "to have the song played", "written as a sixteenth", "cut at the bar line", "cut into two bars")


class NotConverted(Exception):
    """Why this PDF gives no sheet, in words for the person who sent it."""


def odd_words(info, chordpro):
    """How many words a drawn song has, and those its ChordPro file doesn't."""
    from image import Song, fold

    text = Song(chordpro).text
    odd = []
    seen = 0
    for part in info["parts"]:
        for verse in range(1, 9):
            word = shown = ""
            for bar in part:
                for e in sorted(bar["ev"], key=lambda e: (e.on or 0, e.x)):
                    if verse not in e.words:
                        continue
                    syllable = e.words[verse]
                    word += "".join(c for c in "".join(fold(c) for c in syllable["t"]) if c.isalnum())
                    shown += syllable["t"]
                    if not syllable["go"]:
                        if word:
                            seen += 1
                            if word not in text:
                                odd.append(shown)
                        word = shown = ""
    return seen, odd


def partly_pictures(pdf, drawn_pages):
    """Some pages drawn and others a picture: read whole as pictures, or those pages would be missing."""
    import pymupdf

    def covered(page):
        images = (pymupdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info())
        return any(r.get_area() > 0.5 * page.rect.get_area() for r in images)

    with pymupdf.open(pdf) as doc:
        return any(n not in drawn_pages and covered(page) for n, page in enumerate(doc, 1))


def drawn(pdf, chordpro):
    """(MusicXML, report) of a PDF whose music is drawn, or None when its pages are pictures."""
    import review
    from write import convert

    xml, found, info = convert(pdf)
    if not xml or sum(len(b["ev"]) for b in info["bars"]) < 8:
        return None
    if partly_pictures(pdf, {staff.page for staff in info["staves"]}):
        return None
    notes = [t for t in found if "printed" in t[2] or "small notes for" in t[2]]
    checks = [t for t in found if t not in notes]
    if chordpro:
        seen, odd = odd_words(info, chordpro)
        if seen and len(odd) > max(3, seen * 0.25):
            checks.append((0, 0, "most words differ from the ChordPro file: " + ", ".join(odd[:8])))
        elif odd:
            notes.append((0, 0, "words not in the ChordPro file: " + ", ".join(odd[:12])))
    return xml, review.review("digital", review.digital(info, pdf), checks, notes)


def pictures(pdf, chordpro, name, work):
    """(MusicXML, report) of a PDF whose pages are pictures of music."""
    import omr
    from page import open_pdf

    pages = []
    for n, page in enumerate(open_pdf(pdf), 1):
        pages.append(os.path.join(work, f"page-{n:02d}.png"))
        if not os.path.exists(pages[-1]):
            page.get_pixmap(dpi=200, alpha=False).save(pages[-1])
    omr.Reader()(pages)
    return from_readings(pages, chordpro, name)


def from_readings(pages, chordpro, name):
    """The same, from each page's picture and what was read on it (page.json, page.musicxml)."""
    import image
    import review
    from PIL import Image

    image.reset()
    read = []
    errors = []
    numbers = []
    for n, path in enumerate(pages, 1):
        with open(path[:-3] + "json", encoding="utf8") as f:
            page = json.load(f)
        picture = Image.open(path).convert("L")
        W, H = picture.size
        if page["error"]:
            if "NoStaff" not in page["error"]:
                errors.append((n, 0, "page not read: " + page["error"]))
            continue
        numbers.append(n)
        root = ET.parse(path[:-3] + "musicxml", ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()
        staves = [[v * s for v, s in zip(line, (W, H, W, H))] for line in page["staves"]]
        read.append((root, (W, H), staves, page["text"], picture, page["heads"]))
    if not read:
        raise NotConverted("No music was found on this PDF's pages" + (": " + errors[0][2] if errors else ""))
    number = re.search(r"\d+", name)
    about = dict(number=str(int(number[0])) if number else "", title=name)
    xml, found = image.convert_pages(read, chordpro, about)
    places = [[b and (numbers[b[0] - 1], *b[1:]) for b in part] for part in image.convert_pages.places]

    def page_of(place):
        bar = re.match(r"bar (\d+)\b", place[2])
        at = places[0][int(bar[1]) - 1] if bar and places and int(bar[1]) <= len(places[0]) else None
        return at[0] if at else numbers[place[0] - 1] if place[0] else 0

    found = [(page_of(t), *t[1:]) for t in found]
    if not chordpro:
        found.append((0, 0, "no ChordPro file: words and chords as read on the picture"))
    notes = [t for t in found if for_information(t[2])]
    return xml, review.review("picture", places, errors + [t for t in found if t not in notes], notes)


def for_information(said):
    if any(words in said for words in FOR_INFORMATION):
        return True
    if said.startswith("chord "):
        return "kept as read" in said
    return ("joined" in said and not said.startswith("verse")) or ("ChordPro file" in said and "no ChordPro" not in said)


def check_pdf(pdf):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    try:
        doc = pymupdf.open(pdf, filetype="pdf")
    except Exception as exc:
        raise NotConverted("This file isn't a PDF that can be read") from exc
    with doc:
        if doc.needs_pass:
            raise NotConverted("This PDF is protected by a password")
        if not doc.page_count:
            raise NotConverted("This PDF has no pages")
        if doc.page_count > MAX_PAGES:
            raise NotConverted(f"This PDF has {doc.page_count} pages: at most {MAX_PAGES} are converted")


def convert_song(pdf, chordpro=None, name=None, work=None):
    """(MusicXML, report) of one song. NotConverted when there's no music to read."""
    check_pdf(pdf)
    name = name or os.path.splitext(os.path.basename(pdf))[0]
    found = drawn(pdf, chordpro)
    if not found:
        with tempfile.TemporaryDirectory() as own:
            found = pictures(pdf, chordpro, name, work or own)
    xml, report = found
    ET.fromstring(xml.encode("utf8"))
    report["converter"] = dict(name=NAME, version=VERSION)
    return xml, report


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pdf")
    parser.add_argument("output")
    parser.add_argument("--chordpro")
    parser.add_argument("--name", help="the song's file name, when the PDF was given another")
    a = parser.parse_args()
    os.makedirs(a.output, exist_ok=True)
    try:
        xml, report = convert_song(a.pdf, a.chordpro, a.name)
    except NotConverted as exc:
        print(exc, file=sys.stderr)
        sys.exit(3)
    report["musicxml"] = "score.musicxml"
    with open(os.path.join(a.output, "score.musicxml"), "w", encoding="utf8") as f:
        f.write(xml)
    with open(os.path.join(a.output, "review.json"), "w", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
