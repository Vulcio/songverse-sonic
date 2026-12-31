# The sheet music converter

Turns a sheet music PDF into MusicXML, with a report of the places to check. Songverse Sonic calls it as a
separate program when `DEMUX_SCORES_URL` is set (see [Sheet music](../README.md#sheet-music)); it's off by default.

## Licence: AGPL-3.0, for this folder only

Everything in `scores/` is under the [GNU AGPL-3.0](LICENSE), because it uses PyMuPDF. The rest of the
repository stays MIT: it only sends this program a PDF over HTTP. If you change this folder and share it, or
let others use it over a network, you must offer them your changed source.

| Used | Licence |
| --- | --- |
| [PyMuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0, or a commercial licence from Artifex |
| [homr](https://github.com/liebharc/homr) | AGPL-3.0, with a permission for programs that call it |
| homr's models | CC BY-SA 4.0 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) and its models | Apache-2.0 |
| onnxruntime, fontTools, FastAPI | MIT |
| Pillow | MIT-CMU |

Uses homr (https://github.com/liebharc/homr), licensed under AGPL-3.0.

## How it reads a PDF

- **Music drawn by a notation program:** the notes, words and chords are read from what the PDF draws
  (`lib/page.py`, `lib/score.py`, `lib/write.py`). It knows the music fonts it was made with,
  Sibelius's and MuseScore's, and the signs an old Finale drew as plain shapes (`lib/outlined.py`); with others,
  the report says which symbols it doesn't know. Notes under an "8va" are written as they sound, without its line.
- **Pages that are pictures:** homr recognises the notes and RapidOCR reads the text (`lib/omr.py`), then
  `lib/image.py` puts words, chords, repeats and signs in place. The song's ChordPro file, when given,
  corrects them.

It was made for one songbook of about 1,500 songs, mostly one voice with chords, then tried on 27 sheets
of two other styles: piano and voice, drawn or scanned. A scanned piano part keeps mistakes in its quickest notes. Chords are read as Do, Ré, Mi or as D, G, Em on pages that are pictures and in sheets
made with Sibelius, and only as Do, Ré, Mi in the ones other notation programs draw. Dense piano music with three voices on a staff, or notes crossing between the staves, still comes out with wrong
bars, and only the first voice's words are read on a picture of a choir's score. The report says what it wasn't sure of; a sheet with nothing reported can still have a mistake.

## Use it

```sh
pip install -r requirements.txt
python convert.py song.pdf out/ --chordpro song.cho     # out/score.musicxml and out/review.json
uvicorn server:app --port 8001                          # GET /health, POST /convert (file, chordpro, name)
```

It converts one PDF at a time and keeps nothing. Its port is for Sonic alone: don't publish it.

| Setting | Default | |
| --- | --- | --- |
| `SCORES_KEY` | none | When set, `POST /convert` needs it as `X-API-Key` |
| `SCORES_TIMEOUT_SECONDS` | 900 | A PDF that takes longer is stopped |
| `SCORES_MAX_PAGES` | 30 | |
| `SCORES_MAX_UPLOAD_MB` | 50 | |

`VERSION` in `convert.py` goes up when what comes out changes: clients use it to offer converting again.
