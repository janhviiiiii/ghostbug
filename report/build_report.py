"""Build the project report (report/GhostBug_Report.docx).

    .venv\\Scripts\\python report\\capture.py        # screenshots, diagrams, videos, data.json
    .venv\\Scripts\\python report\\build_report.py   # this file
    powershell -File report\\finalize.ps1             # optional: fill the contents with Word, export PDF

Needs python-docx. Open the result in Word and accept "update fields" to fill in
the table of contents and the lists of figures and tables.
"""

from __future__ import annotations

import csv
import json
import re
import statistics
import struct
import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "report"
MEDIA = REPORT / "media"
SCREENS, DIAGRAMS, VIDEOS = MEDIA / "screens", MEDIA / "diagrams", MEDIA / "videos"
DATA = REPORT / "_data"
OUT = REPORT / "GhostBug_Report.docx"

sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

FONT = "Times New Roman"
MONO = "Consolas"
TEAL = RGBColor(0x1F, 0x6F, 0x72)
MAX_W, MAX_H = 6.0, 8.3  # inches available for a figure


# ======================================================================== helpers
class Report:
    def __init__(self) -> None:
        self.doc = Document()
        self.chapter = 0
        self.fig = 0
        self.tab = 0
        self._styles()

    # ---------------------------------------------------------------- styles
    def _styles(self) -> None:
        st = self.doc.styles
        normal = st["Normal"]
        normal.font.name = FONT
        normal.font.size = Pt(12)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        pf = normal.paragraph_format
        pf.line_spacing = 1.5
        pf.space_after = Pt(6)
        for name, size in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 12)):
            s = st[name]
            s.font.name = FONT
            s.font.size = Pt(size)
            s.font.bold = True
            s.font.color.rgb = RGBColor(0, 0, 0)
            rpr = s.element.get_or_add_rPr()
            fonts = rpr.find(qn("w:rFonts"))
            if fonts is None:
                fonts = OxmlElement("w:rFonts")
                rpr.append(fonts)
            for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                fonts.set(qn(attr), FONT)
            for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
                fonts.attrib.pop(qn(attr), None)
            s.paragraph_format.space_before = Pt(18 if name == "Heading 1" else 12)
            s.paragraph_format.space_after = Pt(8)
            s.paragraph_format.keep_with_next = True
        st["Heading 1"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for name in ("Figure Caption", "Table Caption"):
            s = st.add_style(name, 1)
            s.base_style = st["Normal"]
            s.font.size = Pt(11)
            s.font.bold = True
            s.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            s.paragraph_format.space_after = Pt(10)
        st["Table Caption"].paragraph_format.keep_with_next = True
        code = st.add_style("Code Block", 1)
        code.base_style = st["Normal"]
        code.font.name = MONO
        code.font.size = Pt(8.5)
        code.paragraph_format.line_spacing = 1.0
        code.paragraph_format.space_after = Pt(0)
        code.paragraph_format.space_before = Pt(0)
        for name in ("List Bullet", "List Number"):
            st[name].font.name = FONT
            st[name].font.size = Pt(12)

    # ---------------------------------------------------------------- text
    def p(self, text: str = "", *, bold=False, italic=False, align=None, size=None, after=None, before=None, style=None):
        par = self.doc.add_paragraph(style=style)
        if text:
            self._rich(par, text, bold=bold, italic=italic, size=size)
        if align == "c":
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif align == "j" or (align is None and style is None):
            par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        elif align == "r":
            par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        if after is not None:
            par.paragraph_format.space_after = Pt(after)
        if before is not None:
            par.paragraph_format.space_before = Pt(before)
        return par

    @staticmethod
    def _rich(par, text: str, bold=False, italic=False, size=None) -> None:
        """**bold**, *italic* and `code` inside a line."""
        for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)", text):
            if not part:
                continue
            run_bold, run_italic, mono = bold, italic, False
            if part.startswith("**"):
                part, run_bold = part[2:-2], True
            elif part.startswith("`"):
                part, mono = part[1:-1], True
            elif part.startswith("*") and len(part) > 2:
                part, run_italic = part[1:-1], True
            r = par.add_run(part)
            r.bold, r.italic = run_bold, run_italic
            if mono:
                r.font.name = MONO
                r.font.size = Pt(10.5)
            elif size:
                r.font.size = Pt(size)

    def bullets(self, items, style="List Bullet") -> None:
        for it in items:
            par = self.doc.add_paragraph(style=style)
            par.paragraph_format.space_after = Pt(3)
            self._rich(par, it)

    def steps(self, items) -> None:
        for i, it in enumerate(items, 1):
            par = self.doc.add_paragraph()
            par.paragraph_format.left_indent = Cm(0.9)
            par.paragraph_format.first_line_indent = Cm(-0.6)
            par.paragraph_format.space_after = Pt(3)
            self._rich(par, f"{i}.  {it}")

    def code(self, text: str, caption: str | None = None) -> None:
        if caption:
            self.p(caption, italic=True, size=10.5, after=2, style=None, align="l")
        lines = text.rstrip("\n").split("\n")
        par = self.doc.add_paragraph(style="Code Block")
        for k, line in enumerate(lines):
            r = par.add_run(line)
            if k < len(lines) - 1:
                r.add_break()
        ppr = par._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), "F2F5F5")
        ppr.append(shd)
        bdr = OxmlElement("w:pBdr")
        for side in ("top", "left", "bottom", "right"):
            b = OxmlElement(f"w:{side}")
            b.set(qn("w:val"), "single")
            b.set(qn("w:sz"), "4")
            b.set(qn("w:space"), "4")
            b.set(qn("w:color"), "B9D0CE")
            bdr.append(b)
        ppr.append(bdr)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def page_break(self) -> None:
        self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---------------------------------------------------------------- headings
    def chapter_start(self, title: str) -> None:
        self.chapter += 1
        self.fig = self.tab = 0
        self.sec = 0
        h = self.doc.add_heading(level=1)
        h.paragraph_format.page_break_before = self.chapter > 1  # chapter 1 follows a section break
        h.add_run(f"CHAPTER {self.chapter}")
        h.add_run().add_break()
        h.add_run(title.upper())

    def unnumbered(self, title: str) -> None:
        h = self.doc.add_heading(title.upper(), level=1)
        h.paragraph_format.page_break_before = True

    def h2(self, title: str) -> None:
        self.sec += 1
        self.sub = 0
        self.doc.add_heading(f"{self.chapter}.{self.sec}  {title}", level=2)

    def h3(self, title: str) -> None:
        self.sub += 1
        self.doc.add_heading(f"{self.chapter}.{self.sec}.{self.sub}  {title}", level=3)

    # ---------------------------------------------------------------- figures and tables
    def figure(self, path: Path, caption: str, width: float = MAX_W, border=True) -> None:
        if not path.exists():
            self.p(f"[missing image: {path.name}]", italic=True, align="c")
            return
        w_px, h_px = png_size(path)
        w = width
        h = w * h_px / w_px
        if h > MAX_H:
            w = MAX_H * w_px / h_px
        par = self.doc.add_paragraph()
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        par.paragraph_format.keep_with_next = True
        par.paragraph_format.space_after = Pt(2)
        run = par.add_run()
        run.add_picture(str(path), width=Inches(w))
        if border:
            pic_border(run)
        self.fig += 1
        label = f"Figure {self.chapter}.{self.fig}" if self.chapter else f"Figure {self.fig}"
        self.doc.add_paragraph(f"{label}: {caption}", style="Figure Caption")

    def table(self, head, rows, caption: str | None = None, widths=None, size=10.5) -> None:
        if caption:
            self.tab += 1
            self.doc.add_paragraph(f"Table {self.chapter}.{self.tab}: {caption}", style="Table Caption")
        t = self.doc.add_table(rows=1, cols=len(head))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, text in enumerate(head):
            cell = t.rows[0].cells[i]
            cell.text = ""
            par = cell.paragraphs[0]
            r = par.add_run(str(text))
            r.bold = True
            r.font.size = Pt(size)
            shade(cell, "DDEFEE")
        repeat_header(t.rows[0])
        for row in rows:
            cells = t.add_row().cells
            for i, text in enumerate(row):
                cells[i].text = ""
                lines = str(text).split("\n")
                par = cells[i].paragraphs[0]
                for k, line in enumerate(lines):
                    if k:
                        par = cells[i].add_paragraph()
                    self._rich(par, line, size=size)
                    for r in par.runs:
                        if r.font.name != MONO:
                            r.font.size = Pt(size)
                        else:
                            r.font.size = Pt(size - 1)
        for row in t.rows:
            for c in row.cells:
                for par in c.paragraphs:
                    par.paragraph_format.line_spacing = 1.0
                    par.paragraph_format.space_after = Pt(1)
                    par.alignment = WD_ALIGN_PARAGRAPH.LEFT
        if widths:
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Inches(w)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def save(self, ask_to_update: bool = True) -> None:
        if ask_to_update:  # Word offers to fill in the contents when the file is opened
            settings = self.doc.settings.element
            upd = OxmlElement("w:updateFields")
            upd.set(qn("w:val"), "true")
            settings.append(upd)
        self.doc.save(OUT)


def png_size(path: Path) -> tuple[int, int]:
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def shade(cell, fill: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def repeat_header(row) -> None:
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trpr.append(el)


def pic_border(run) -> None:
    """Thin grey outline around an inline picture."""
    pics = run._r.findall(".//" + qn("pic:spPr"))
    for sppr in pics:
        ln = OxmlElement("a:ln")
        ln.set("w", "6350")
        fill = OxmlElement("a:solidFill")
        clr = OxmlElement("a:srgbClr")
        clr.set("val", "B0C4C2")
        fill.append(clr)
        ln.append(fill)
        sppr.append(ln)


def add_field(par, instr: str, placeholder: str = "") -> None:
    def fld(kind):
        r = par.add_run()
        el = OxmlElement("w:fldChar")
        el.set(qn("w:fldCharType"), kind)
        r._r.append(el)

    fld("begin")
    r = par.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = instr
    r._r.append(it)
    fld("separate")
    par.add_run(placeholder)
    fld("end")


def page_numbers(section, fmt: str) -> None:
    sp = section._sectPr
    for old in sp.findall(qn("w:pgNumType")):
        sp.remove(old)
    el = OxmlElement("w:pgNumType")
    el.set(qn("w:fmt"), fmt)
    el.set(qn("w:start"), "1")
    sp.append(el)
    section.footer.is_linked_to_previous = False
    fp = section.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for r in list(fp.runs):
        r._r.getparent().remove(r._r)
    add_field(fp, "PAGE", "1")


def margins(section) -> None:
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = Inches(1.25)
    section.right_margin = Inches(1.0)
    section.top_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)


# ======================================================================== data
def load_data() -> dict:
    info = json.loads((MEDIA / "data.json").read_text(encoding="utf-8")) if (MEDIA / "data.json").exists() else {}
    saved = DATA / ".ghostbug" / "lab.jsonl.0.json"
    info["saved"] = json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else None
    # names of the requests in the race session, for the minimal sequence
    from ghostbug.recorder import load_events, split_sessions
    from ghostbug.replay import requests_from_events

    seat = DATA / ".ghostbug" / "tickets-lab.jsonl.0.json"
    info["seat_saved"] = json.loads(seat.read_text(encoding="utf-8")) if seat.exists() else None
    info["seat_requests"] = []
    if (DATA / "tickets-lab.jsonl").exists():
        info["seat_requests"] = requests_from_events(split_sessions(load_events(DATA / "tickets-lab.jsonl"))[0])
    info["race_requests"] = []
    info["sample_lines"] = []
    lab = DATA / "lab.jsonl"
    if lab.exists():
        sessions = split_sessions(load_events(lab))
        info["race_requests"] = requests_from_events(sessions[0])
        info["sample_lines"] = lab.read_text(encoding="utf-8").splitlines()[:6]
    # test suite
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT, capture_output=True, text=True,
    )
    tail = [line for line in tests.stdout.splitlines() if line.strip()]
    info["pytest_summary"] = tail[-1].strip("= ") if tail else "not run"
    ids = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout
    info["test_ids"] = [line for line in ids.splitlines() if "::" in line]
    return info


def tile_text(tile: str) -> str:
    """'8 /8 Cases passed' -> 'cases passed: 8/8'."""
    value, label = re.match(r"(\d+\s*(?:/\s*\d+|%))\s*(.+)", " ".join(tile.split())).groups()
    return f"{label[0].lower()}{label[1:]}: {value.replace(' ', '')}"


def loc(*globs: str) -> int:
    total = 0
    for g in globs:
        for f in ROOT.glob(g):
            if "node_modules" in f.parts or "static" in f.parts:
                continue
            total += sum(1 for _ in f.open(encoding="utf-8", errors="ignore"))
    return total


# ======================================================================== content
def front_matter(R: Report, info: dict) -> None:
    doc = R.doc
    sec = doc.sections[0]
    margins(sec)
    sec.different_first_page_header_footer = True

    # ---- cover
    R.p("A PROJECT REPORT", bold=True, align="c", size=14, before=24)
    R.p("on", italic=True, align="c")
    t = R.p("GHOSTBUG", bold=True, align="c", size=28, after=0)
    t.runs[0].font.color.rgb = TEAL
    R.p("Capturing, Replaying and Minimizing Hard-to-Reproduce Bugs in Python Web Applications", bold=True, align="c", size=15)
    R.p("Submitted in partial fulfilment of the requirements for the award of the degree of", align="c", before=18)
    R.p("MASTER OF COMPUTER APPLICATIONS (MCA)", bold=True, align="c", size=14)
    R.p("Submitted by", italic=True, align="c", before=18, after=0)
    R.p("[Student Name]", bold=True, align="c", after=0)
    R.p("Roll No.: [Roll Number]", align="c")
    R.p("Under the guidance of", italic=True, align="c", before=12, after=0)
    R.p("[Guide Name]", bold=True, align="c", after=0)
    R.p("[Designation], Department of Computer Applications", align="c")
    R.p("[College Logo]", italic=True, align="c", before=24)
    R.p("DEPARTMENT OF COMPUTER APPLICATIONS", bold=True, align="c", before=12, after=0)
    R.p("[College Name], [City]", bold=True, align="c", after=0)
    R.p("Affiliated to [University Name]", align="c", after=0)
    R.p("Academic Year [2026–27]", align="c")

    # ---- certificate
    R.unnumbered("Certificate")
    R.p("This is to certify that the project report entitled **“GhostBug: Capturing, Replaying and Minimizing "
        "Hard-to-Reproduce Bugs in Python Web Applications”** is a bonafide record of the work carried out by "
        "**[Student Name]** (Roll No. [Roll Number]) in partial fulfilment of the requirements for the award of the degree of "
        "Master of Computer Applications of [University Name] during the academic year [2026–27], under my supervision "
        "and guidance. The work embodied in this report has not been submitted elsewhere for the award of any other degree.")
    R.p("")
    t = doc.add_table(rows=3, cols=2)
    for i, (a, b) in enumerate((("[Guide Name]", "[Head of Department]"), ("Project Guide", "Head, Department of Computer Applications"), ("Date:", "Date:"))):
        t.rows[i].cells[0].text, t.rows[i].cells[1].text = a, b
    R.p("")
    R.p("External Examiner: ______________________          Date: ____________", align="l", before=36)
    R.p("Place: [City]", align="l")

    # ---- declaration
    R.unnumbered("Declaration")
    R.p("I hereby declare that the project report entitled **“GhostBug: Capturing, Replaying and Minimizing "
        "Hard-to-Reproduce Bugs in Python Web Applications”**, submitted to [University Name] in partial fulfilment of the "
        "requirements for the award of the degree of Master of Computer Applications, is a record of original work done by "
        "me under the guidance of [Guide Name]. The design, the source code, the test suite and the evaluation presented here "
        "are my own work. This report has not been submitted, in full or in part, to any other university or institution "
        "for the award of any degree or diploma.")
    R.p("Place: [City]", align="l", before=36, after=0)
    R.p("Date: ____________", align="l")
    R.p("[Student Name]", bold=True, align="r", before=24, after=0)
    R.p("Roll No.: [Roll Number]", align="r")

    # ---- acknowledgement
    R.unnumbered("Acknowledgement")
    R.p("I express my sincere gratitude to my project guide, **[Guide Name]**, for the guidance, encouragement and "
        "critical feedback given throughout this project.")
    R.p("I am thankful to **[Head of Department]**, Head of the Department of Computer Applications, and to the "
        "Principal of [College Name] for providing the facilities and the environment needed to complete this work.")
    R.p("I also thank all the faculty members of the department for their support.")
    R.p("Finally, I thank my family for their constant support and patience during the course of this project.")
    R.p("[Student Name]", bold=True, align="r", before=24)

    # ---- abstract
    s = info.get("saved") or {}
    res = s.get("result", {})
    R.unnumbered("Abstract")
    R.p("Some bugs in web applications appear only once in a while: they depend on the exact order in which requests "
        "from different users reach the server. When a developer tries to reproduce such a bug, it usually does not come "
        "back, and the recorded logs contain hundreds of unrelated requests. These are often called *Heisenbugs*.")
    R.p("**GhostBug** is a Python library and web dashboard that makes such bugs reproducible. An ASGI middleware records "
        "every request, response and exception of a running FastAPI application into an append-only JSON Lines file. When a "
        "crash is recorded, GhostBug replays the requests in-process against a fresh copy of the application. If the crash "
        "does not come back in the recorded order, it builds a *happens-before* relation from the request timestamps and "
        "searches the other orders the server could have seen, beginning with swaps of requests that touched the same data. It then applies Zeller's *delta debugging* "
        "(ddmin) algorithm to cut the recording down to a 1-minimal sequence of requests that still crashes, verifies the "
        "result by replaying it many times, and writes a ready-to-run pytest regression test.")
    R.p("A seven-page React dashboard presents the whole pipeline: browsing and uploading recordings, an animated "
        "step-by-step investigation with adjustable settings, saved results and downloadable reports, a Bug Lab where "
        "scenarios with planted bugs can be designed and recorded, a live monitor that streams requests over Server-Sent "
        "Events, and a small benchmark page with two demonstration applications: a shop that keeps its "
        "data in memory and a cinema booking service that uses an SQLite database.")
    bench = (info.get("benchmark") or {}).get("tiles") or []
    btxt = ""
    if bench:
        btxt = " On the small benchmark page, with synthetic cases and added background traffic, " + "; ".join(tile_text(t) for t in bench[:3]) + "."
    if res:
        R.p(f"In the race-condition case study, the crash did not reproduce in the recorded order; GhostBug found the "
            f"failing order after trying {res['ordering']['tries']} orders, reduced {res['request_count']} recorded requests to "
            f"{len(res['minimal'])}, and the result crashed in {res['verification']['reproduced']} of "
            f"{res['verification']['runs']} verification replays.{btxt}")
    R.p("The tool was also tried on four real bugs that were reported and fixed in two open-source projects, Datasette and Strawberry GraphQL. "
        "Two were reproduced and shortened by replaying whole requests, one needed an experimental extension, and one could not be reproduced. A "
        "comparison of search strategies on synthetic cases showed that the guided search is much better than the earlier nearest-first search, "
        "but not better than random search.")
    R.p("The project is backed by an automated suite of " + str(len(info.get("test_ids", []))) +
        " tests covering capture, replay, ordering search, minimization, the dashboard API, the Bug Lab and the live stream.")
    R.p("**Keywords:** debugging, record and replay, concurrency bugs, happens-before, delta debugging, test-case "
        "minimization, FastAPI, ASGI, React.", align="l")

    # ---- contents and lists
    R.unnumbered("Table of Contents")
    add_field(R.doc.add_paragraph(), 'TOC \\o "1-2" \\h \\z \\u',
              "Right-click here and choose “Update Field” (or press F9) to build the table of contents.")
    R.unnumbered("List of Figures")
    add_field(R.doc.add_paragraph(), 'TOC \\h \\z \\t "Figure Caption,1"',
              "Right-click here and choose “Update Field” to build the list of figures.")
    R.unnumbered("List of Tables")
    add_field(R.doc.add_paragraph(), 'TOC \\h \\z \\t "Table Caption,1"',
              "Right-click here and choose “Update Field” to build the list of tables.")
    R.unnumbered("List of Abbreviations")
    R.table(["Abbreviation", "Meaning"], [
        ("API", "Application Programming Interface"),
        ("ASGI", "Asynchronous Server Gateway Interface"),
        ("CLI", "Command-Line Interface"),
        ("CSV", "Comma-Separated Values"),
        ("DFD", "Data Flow Diagram"),
        ("ddmin", "The minimizing delta debugging algorithm"),
        ("HTTP", "Hypertext Transfer Protocol"),
        ("JSON / JSONL", "JavaScript Object Notation / JSON Lines (one JSON object per line)"),
        ("SPA", "Single-Page Application"),
        ("SRS", "Software Requirements Specification"),
        ("SSE", "Server-Sent Events"),
        ("UI", "User Interface"),
        ("UML", "Unified Modeling Language"),
    ], widths=[1.6, 4.4], size=11)

    # front matter: roman page numbers (the cover shows none)
    page_numbers(sec, "lowerRoman")


def ch_introduction(R: Report, info: dict) -> None:
    R.chapter_start("Introduction")
    R.h2("Background")
    R.p("Modern web applications serve many users at the same time. A web server built on an asynchronous framework "
        "such as FastAPI interleaves the handling of requests: while one request waits for a database or an external "
        "service, another one runs. The final state of the application therefore depends not only on *which* requests "
        "arrived but also on the *order* in which their effects took place.")
    R.p("Most of the time this does not matter. Occasionally, one particular interleaving exposes a bug: a value is "
        "computed from data that another request has just changed, or an item is used after a concurrent request removed "
        "it. Such failures are rare, they depend on timing, and they disappear when the developer tries to reproduce them. "
        "Jim Gray called bugs of this kind *Heisenbugs* [1]. Studies of real concurrency bugs show that most of them involve "
        "only a few operations whose order is wrong [4], and studies of flaky tests show that asynchronous waiting and "
        "concurrency are the most common causes of tests that pass and fail without any code change [8].")
    R.p("When such a bug is reported from production, the developer typically has a log with hundreds of requests from "
        "many users, a stack trace, and no reliable way to make the crash happen again. Finding the handful of requests that "
        "matter, and the order that matters, is slow manual work.")
    R.h2("Problem Statement")
    R.p("To design and build a tool that, for a Python web application, (a) records enough about real traffic to replay "
        "it later, (b) reproduces a recorded crash deterministically, even when the crash depended on the order of "
        "concurrent requests, (c) automatically reduces the recording to the smallest sequence of requests that still "
        "causes the crash, (d) measures how reliably that sequence reproduces it, and (e) presents the result in a form a "
        "developer can act on immediately: a readable explanation, a report and an executable regression test.")
    R.h2("Objectives")
    R.bullets([
        "Capture every HTTP request, response and exception of a FastAPI application with negligible changes to the "
        "application (one line of middleware) and without losing events when the process crashes.",
        "Replay a recording in-process against a fresh copy of the application and decide whether the *same* failure "
        "(same request, error, message and place in the code) occurs.",
        "When the recorded order does not crash, search the alternative orders that were possible given the timing of the "
        "requests, the most promising first, and identify the pair of requests whose order triggers the bug.",
        "Shrink the failing sequence with delta debugging to a 1-minimal set of requests, and verify the result by "
        "replaying it repeatedly.",
        "Generate a pytest regression test and a human-readable report for each investigation.",
        "Provide a web dashboard that explains each step visually, supports dynamic input (custom scenarios, settings, "
        "uploads), live monitoring and a reproducible benchmark.",
    ])
    R.h2("Scope of the Project")
    R.p("GhostBug targets Python web applications built on ASGI frameworks; the integration shipped with the project is "
        "for FastAPI. The replay engine speaks ASGI and needs an application that a function can build, start and reset. It handles bugs whose outcome is determined by "
        "the order of HTTP requests and the application state they change. The following are out of scope: bugs caused by "
        "requests that interrupt each other *inside* their handlers (Section 5.10 describes an experiment for asynchronous code), bugs that depend on external systems that cannot be reset between "
        "replays (such as a shared production database), and distributed systems made of many services.")
    R.p("Two demonstration applications are included so that every feature can be shown and tested end to end: a "
        "shop that keeps its data in memory, and a cinema ticket booking service that stores it in an SQLite database. Each "
        "has two planted bugs. The second application shares no code with the first, and checks that GhostBug is not tied "
        "to one program.")
    R.h2("Methodology")
    R.p("The project was developed incrementally in six modules. Each module was completed with its own automated tests "
        "before the next one began:")
    R.table(["Module", "Name", "Output"], [
        ("1", "Event capture", "`Recorder`, `Event`, ASGI `GhostBugMiddleware`, JSON Lines files"),
        ("2", "Replay", "`Replayer`, failure matching, reproduction rate, `ghostbug replay` CLI"),
        ("3", "Ordering search", "happens-before relation, guided and nearest-first search, trigger pairs, `ghostbug orders`"),
        ("4", "Minimization", "ddmin, `find_minimal` pipeline, verification, regression test generator, `ghostbug minimize`"),
        ("5", "Web dashboard", "FastAPI JSON API and React single-page application"),
        ("6", "Lab and evaluation", "Bug Lab plugin, two demo applications, benchmark, uploads, saved investigations, reports, live monitor"),
    ], "Development modules", widths=[0.7, 1.5, 3.8])
    R.h2("Organisation of the Report")
    R.p("Chapter 2 surveys the related work. Chapter 3 specifies the requirements. Chapter 4 presents the system design "
        "with architecture, data flow, UML and data diagrams. Chapter 5 describes the implementation of each module. "
        "Chapter 6 walks through every page of the dashboard with screenshots. Chapter 7 covers testing and the benchmark, "
        "Chapter 8 discusses the results, and Chapter 9 concludes with future scope. The appendices contain the user manual, "
        "the list of screen recordings, sample data and the project structure.")


def ch_literature(R: Report, info: dict) -> None:
    R.chapter_start("Literature Survey")
    R.h2("Heisenbugs and Non-Deterministic Failures")
    R.p("Gray [1] distinguished *Bohrbugs*, which fail every time a given input is applied, from *Heisenbugs*, which "
        "go away or change when one tries to observe them. His study of Tandem systems found that most production failures "
        "were transient. Zeller [6] lists reproduction as the first step of systematic debugging: a failure that cannot be "
        "reproduced cannot be isolated or fixed with confidence. GhostBug is built around this first step.")
    R.h2("Ordering of Events: the Happens-Before Relation")
    R.p("Lamport [2] defined the *happens-before* partial order for events in a distributed system: an event *a* "
        "happens before *b* if *a* could have causally influenced *b*. Events that are not ordered either way are "
        "concurrent, and any order between them is a legal execution. GhostBug applies the same idea to HTTP requests: "
        "request *i* happens before request *j* when *i* had been fully answered before *j* arrived. Requests that "
        "overlapped in time are concurrent, so the server could have applied their effects in either order. Only those "
        "orders need to be searched.")
    R.h2("Record and Replay")
    R.p("Record-and-replay debuggers capture the non-deterministic inputs of a program so that an execution can be "
        "reproduced exactly. The *rr* debugger [5] records Linux user-space processes with low overhead and replays them "
        "deterministically. Such tools work at the system-call level and replay one exact execution. They do not explore "
        "other orderings, and they do not shorten the trace. GhostBug records at the level of HTTP requests, a level "
        "developers already think in. This makes the recording small, readable and editable, and it allows requests to be "
        "replayed in a different order or left out.")
    R.h2("Systematic Concurrency Testing")
    R.p("CHESS [7] systematically explores thread interleavings of a test, bounding the number of preemptions so that "
        "the search stays tractable; its authors observed that most concurrency bugs need very few preemptions. GhostBug "
        "follows the same insight at the request level: it explores orders by increasing distance (the number of adjacent "
        "swaps) from the recorded order, so orders with one or two swaps are tried first.")
    R.p("Musuvathi and Qadeer [18] describe this bounding in detail. Burckhardt et al. [19] define the *depth* of a concurrency bug as the "
        "number of ordering conditions it needs, and show that randomized scheduling finds bugs of small depth with a known probability. Their "
        "guarantee is for threads under their scheduler and is not claimed for GhostBug, but the idea helps to explain a result of Chapter 8: "
        "random search is a strong baseline. Flanagan and Godefroid [20] use the interactions observed while a program runs to decide which "
        "other orders are worth exploring.")
    R.h2("Delta Debugging and Test-Case Minimization")
    R.p("Zeller and Hildebrandt [3] introduced *delta debugging* and the *ddmin* algorithm, which reduces a failing input "
        "to a 1-minimal failing input: removing any single remaining element makes the failure disappear. ddmin splits the "
        "input into *n* chunks, tests each chunk and each complement, and doubles *n* when neither fails. It needs "
        "O(n²) tests in the worst case and far fewer when the failure depends on a few elements, which is the typical case. "
        "GhostBug applies ddmin to the list of requests before the crashing request, keeps the crashing request pinned, "
        "preserves relative order, and caches test outcomes.")
    R.p("Delta debugging has been combined with record and replay before. Choi and Zeller [21] apply it to the thread schedules of a program, "
        "and Scott et al. [22] shorten failing event sequences of distributed systems. The second is the closest to this project in its idea.")
    R.h2("Debugging of Web Applications and Event Races")
    R.p("Li et al. [23] record the requests of web applications that use a database and replay them to debug concurrency bugs, with the help of "
        "the database's transactions. NodeRacer [24] finds event races in Node.js applications, guided by a happens-before relation. GhostBug "
        "differs in its level (whole HTTP requests of Python ASGI applications), in working without help from the database, and in ending with "
        "a short sequence and a test.")
    R.h2("Empirical Studies of Concurrency Bugs and Flaky Tests")
    R.p("Lu et al. [4] studied 105 real concurrency bugs from four large open-source projects. They found that the "
        "large majority involved at most two threads and that most could be triggered by enforcing an order among a small "
        "number of memory accesses. Luo et al. [8] analysed flaky tests in open-source projects and identified asynchronous "
        "waiting, concurrency and test-order dependency as the leading causes. These results support GhostBug's two "
        "assumptions: a few requests are enough to reproduce the failure, and a small change of order is usually enough to "
        "trigger it.")
    R.h2("Comparison with Existing Approaches")
    R.table(["Approach", "Examples", "Reproduces order bugs?", "Minimizes?", "Output for developer"], [
        ("Logging and error tracking", "log files, error trackers", "No", "No", "stack trace, request log"),
        ("HTTP record / playback for tests", "cassette-style recorders", "Only the recorded order", "No", "fixture files"),
        ("System-level record and replay", "rr [5]", "Same execution only", "No", "replayable trace"),
        ("Systematic concurrency testing", "CHESS [7]", "Yes (threads)", "No", "failing schedule"),
        ("Delta debugging of schedules and events", "Choi and Zeller [21], Scott et al. [22]", "Yes (threads, events)", "Yes", "short schedule"),
        ("Event races in web applications", "NodeRacer [24], Li et al. [23]", "Yes", "Not the focus", "race report or replay"),
        ("Property-based testing", "QuickCheck-style shrinking", "Generated inputs", "Yes", "shrunk input"),
        ("**GhostBug (this project)**", "—", "Yes (request orders)", "Yes (ddmin)", "minimal steps, report, pytest test"),
    ], "Comparison of related approaches", widths=[1.45, 1.2, 1.2, 0.8, 1.35], size=10)
    R.h2("Position of this Project and Research Question")
    R.p("GhostBug applies known ideas (happens-before, schedule search and delta debugging) to whole HTTP requests in Python ASGI applications. "
        "It is an applied and empirical project. It does not claim a new family of algorithms, nor to be the first tool of its kind.")
    R.p("The research question is: **does using evidence about shared data reduce the number of replays needed to find a failing request order, "
        "compared with the recorded order, random search and nearest-first search?** Section 8.4 answers it.")


def ch_srs(R: Report, info: dict) -> None:
    R.chapter_start("Software Requirements Specification")
    R.h2("Purpose")
    R.p("This chapter specifies what GhostBug must do and the constraints it must satisfy. It serves as the reference "
        "for the design in Chapter 4 and for the tests in Chapter 7.")
    R.h2("Users of the System")
    R.table(["User", "Description", "Main goals"], [
        ("Developer", "Maintains a FastAPI application", "record traffic, investigate crashes, obtain a regression test"),
        ("Evaluator / instructor", "Assesses or demonstrates the tool", "run scenarios with planted bugs, view the benchmark, read the documentation"),
        ("End users", "Use the target web application", "(indirect) their requests are recorded"),
    ], "User classes", widths=[1.3, 2.0, 2.7])
    R.h2("Functional Requirements")
    R.table(["ID", "Requirement"], [
        ("FR1", "The system shall record each HTTP request (method, path, query, headers with secrets redacted, body), its response status and duration, and any exception with its traceback."),
        ("FR2", "Recordings shall be appended to a JSON Lines file and flushed after each event, so that a crash does not lose earlier events."),
        ("FR3", "The system shall split a recording file into sessions (one per recorder start) and summarise each session."),
        ("FR4", "The system shall replay a list of requests against a fresh application instance and report each step’s status and exception."),
        ("FR5", "A replay shall be considered to reproduce a failure only when the same request fails in the same way. By default that means the same error, message (apart from numbers and ids) and place in the code; two looser rules can be chosen."),
        ("FR6", "If the recorded order does not reproduce the failure, the system shall search valid alternative orders, the most promising first, up to a configurable limit, and report the trigger pair."),
        ("FR7", "The system shall reduce the failing sequence to a 1-minimal sequence using delta debugging."),
        ("FR8", "The system shall verify the minimal sequence by replaying it a configurable number of times and report the reproduction rate."),
        ("FR9", "The system shall generate a pytest regression test for the minimal sequence."),
        ("FR10", "The dashboard shall list recordings and sessions, accept uploads of .jsonl files and allow deletion."),
        ("FR11", "The dashboard shall run an investigation with user-adjustable settings, save the result, show it again later, and offer Markdown and HTML reports."),
        ("FR12", "The Bug Lab shall let the user compose a scenario (steps, users, concurrency, background traffic), toggle planted bugs, and record the run."),
        ("FR13", "The Live page shall stream new events from a recording file as they are written and alert on crashes."),
        ("FR14", "The Benchmark page shall run a fixed set of cases and report pass rate, reduction, reliability and timings, with CSV export."),
        ("FR15", "A command-line interface shall offer commands for replay, order search, minimization, benchmarks and the dashboard."),
        ("FR16", "The system shall replay an application that lives in its own project and Python environment, described in `ghostbug.toml`, and only if a test environment is named."),
        ("FR17", "The system shall accept checks, so that wrong answers without a crash can be investigated."),
    ], "Functional requirements", widths=[0.6, 5.4])
    R.h2("Non-Functional Requirements")
    R.table(["Category", "Requirement"], [
        ("Performance", "Recording costs one JSON write per event and keeps the request body in memory (about 0.18 ms per small request, measured in-process on the development computer); a typical investigation of a 50-request session completes within a few seconds."),
        ("Reliability", "Investigations are deterministic for deterministic applications; results are cached and saved, and a saved result is shown only if the session and the bug switches match, and is marked when the application’s version has changed."),
        ("Security", "Known secrets (credentials in headers, and fields such as passwords and tokens in bodies, queries and messages) are removed before anything is written; unknown secrets can be added by name. Requests from other websites are refused; file names are validated against a strict pattern to prevent path traversal; uploads are limited to 20 MB."),
        ("Usability", "Every page explains its purpose in plain language; long operations show progress; all actions are reachable by keyboard; reduced-motion preferences are respected; the layout adapts to phones, tablets and desktops (360 px and wider)."),
        ("Portability", "Pure Python 3.10+ library with no mandatory dependencies; tested on Windows 11 with Python 3.12; other systems should work but were not tested."),
        ("Maintainability", "Modular package structure, type hints, docstrings, and an automated test suite run with pytest."),
    ], "Non-functional requirements", widths=[1.3, 4.7])
    R.h2("Hardware and Software Requirements")
    R.table(["Item", "Minimum", "Used for development"], [
        ("Processor", "Dual-core 64-bit", "Intel Core i7-13620H"),
        ("Memory", "4 GB RAM", "16 GB RAM"),
        ("Disk", "500 MB free", "SSD"),
        ("Operating system", "Windows 10, Linux or macOS", "Windows 11"),
        ("Python", "3.10 or newer", "3.12"),
        ("Python packages", "fastapi, uvicorn (dashboard); httpx, pytest (tests)", "same"),
        ("Node.js", "18+ (only to rebuild the dashboard)", "Node.js with npm"),
        ("Browser", "Any modern browser", "Microsoft Edge / Chrome"),
    ], "Hardware and software requirements", widths=[1.5, 2.4, 2.1])
    R.h2("Feasibility Study")
    R.h3("Technical feasibility")
    R.p("The ASGI specification gives a single, well-defined interface between servers and applications, so requests "
        "can be both intercepted (for capture) and generated (for replay) without a network or a real server. All "
        "algorithms used (breadth-first search, ddmin) are well understood. The number of orders can grow "
        "factorially, so that search is limited by a budget; ddmin needs at most a quadratic number of replays. The project is therefore technically feasible with standard Python tooling.")
    R.h3("Economic feasibility")
    R.p("Only free and open-source software is used: Python, FastAPI, Uvicorn, React, Vite and pytest. No paid "
        "services or special hardware are required.")
    R.h3("Operational feasibility")
    R.p("Adopting GhostBug needs one line in the application (adding the middleware) and one command to open the "
        "dashboard. The demo can be started by double-clicking `run-demo.bat`, which sets up the environment on first use.")
    R.h2("Assumptions and Constraints")
    R.bullets([
        "The application can be created afresh for each replay (a factory function) and any global state can be reset.",
        "Calls to slow external services can be stubbed out during replay (the demo shop sets its inventory latency to zero, the cinema its payment latency).",
        "When one dashboard serves recordings of several applications, the recording’s file name tells which application to replay it against (`--app-for`).",
        "Timestamps are taken with a high-resolution monotonic counter (`perf_counter_ns`) so that quick requests are ordered correctly on Windows.",
    ])


def ch_design(R: Report, info: dict) -> None:
    R.chapter_start("System Design")
    R.h2("System Architecture")
    R.p("GhostBug is organised in three layers (Figure 4.1). The **runtime layer** is the target application with the "
        "GhostBug middleware installed; it writes events through the recorder into JSON Lines files. The **analysis engine** "
        "loads a recording, replays it, searches orders and minimizes. The **presentation layer** is a FastAPI server that "
        "exposes the engine as a JSON API, stores saved investigations, streams live events, and serves the React "
        "single-page application; a command-line interface gives the same functions in a terminal.")
    R.figure(DIAGRAMS / "architecture.png", "System architecture of GhostBug")
    R.h2("Data Flow Diagrams")
    R.p("The context diagram (Figure 4.2) shows GhostBug as a single process with its four external entities. End users "
        "send requests that pass through GhostBug to the web application. The developer chooses sessions and settings and "
        "receives reports. The test suite receives the generated regression test.")
    R.figure(DIAGRAMS / "dfd0.png", "Data flow diagram, level 0 (context diagram)")
    R.p("The level-1 diagram (Figure 4.3) breaks the system into seven processes and two data stores. Process 1.0 "
        "captures events into D1. Process 2.0 splits files into sessions for presentation (6.0). When the developer starts an "
        "investigation, 3.0 replays the session; if the crash is hidden, 4.0 searches orders; 5.0 shrinks the crashing "
        "sequence; 7.0 verifies it, stores the result in D2 and emits the test.")
    R.figure(DIAGRAMS / "dfd1.png", "Data flow diagram, level 1")
    R.h2("Use Case Diagram")
    R.p("Figure 4.4 shows the use cases. The developer works with recordings and investigations; the evaluator uses the "
        "Bug Lab, the benchmark and the documentation; end users only generate traffic.")
    R.figure(DIAGRAMS / "usecase.png", "Use case diagram")
    R.h2("Class Diagram")
    R.p("Figure 4.5 shows the main classes of the core library. `Recorder` creates `Event` objects; the middleware uses "
        "a recorder. `requests_from_events` turns events into `RecordedRequest` objects, which the `Replayer` sends to the "
        "application, producing `ReplayResult` and `ReproductionReport` objects that are compared with an expected `Failure`. "
        "`find_minimal` builds a `Reproduction` that aggregates the ordering report, ddmin statistics and verification.")
    R.figure(DIAGRAMS / "class.png", "Class diagram of the core library")
    R.h2("Sequence Diagram")
    R.p("Figure 4.6 follows one click on *Start the investigation*. The page posts the settings; the server replays the "
        "session; because the bug hides, it asks the ordering search, which replays candidate orders until one crashes. ddmin "
        "then replays subsets with the crashing request pinned, verification replays the result, and the server saves it "
        "before returning it to the page.")
    R.figure(DIAGRAMS / "sequence.png", "Sequence diagram of an investigation")
    R.h2("Activity Diagram")
    R.figure(DIAGRAMS / "activity.png", "Activity diagram of the investigation algorithm")
    R.h2("Data Design")
    R.p("GhostBug itself needs no database. A recording is a plain JSON Lines file: each line is one event. Sequence numbers "
        "start at 1 each time a recorder is created, so a file can hold several sessions. A saved investigation is a JSON file "
        "stored next to the recordings in a hidden `.ghostbug` folder and tied to its session by a fingerprint (Figure 4.8).")
    R.figure(DIAGRAMS / "data.png", "Data design of recordings and saved investigations")
    R.table(["Field", "Type", "Description"], [
        ("seq", "integer", "Position of the event in its session (1, 2, 3 …); restarts for a new session"),
        ("kind", "string", "request, response, exception or custom"),
        ("name", "string", "“METHOD /path” for HTTP events, or the name given to `record_event`"),
        ("trace_id", "string", "Identifier shared by all events of one request"),
        ("wall_time", "float", "Unix time, for display"),
        ("mono_ns", "integer", "High-resolution monotonic time in nanoseconds, used for ordering"),
        ("payload", "object", "Kind-specific data: request (method, path, query, headers, body), response (status, duration_ms), exception (type, message, traceback)"),
    ], "Structure of an event", widths=[1.0, 0.9, 4.1])
    lines = info.get("sample_lines") or []
    if lines:
        sample = "\n".join(json.dumps(json.loads(l), separators=(", ", ": "))[:150] + (" …" if len(l) > 150 else "") for l in lines[:4])
        R.code(sample, "Listing 4.1: The first events of a recording (lines shortened)")
    R.h2("API Design")
    R.p("The dashboard server exposes a small REST API under `/api`. The React application uses only these routes, and "
        "the interactive documentation generated by FastAPI is available at `/api/docs`.")
    R.table(["Method", "Route", "Purpose"], [
        ("GET", "/api/info", "Version, recordings folder, whether analysis is enabled"),
        ("GET", "/api/recordings", "Files with their sessions, summaries and investigated badges"),
        ("PUT", "/api/recordings/{file}", "Upload a .jsonl recording (validated, max 20 MB)"),
        ("DELETE", "/api/recordings/{file}", "Delete a recording and its saved investigations"),
        ("GET", "/api/recordings/{file}/sessions/{n}", "Requests, events and crash of one session"),
        ("POST", "/api/recordings/{file}/sessions/{n}/analyze", "Run the investigation with optional settings; save the result"),
        ("GET", "/api/recordings/{file}/sessions/{n}/analysis", "The saved result, if the session is unchanged"),
        ("GET", "/api/recordings/{file}/sessions/{n}/report?fmt=md|html", "Download the report"),
        ("GET", "/api/live/{file}", "Server-Sent Events stream of new events"),
        ("GET/PUT/POST", "/api/lab/…", "Bug Lab plugin: scenarios, bug switches, runs, live demo traffic"),
    ], "REST API of the dashboard server", widths=[0.75, 2.85, 2.4], size=10)
    R.h2("User Interface Design")
    R.p("The interface uses a dark “scanner” theme with two accent colours with distinct meanings: **teal** for normal "
        "activity and **orange** for crashes and the requests that matter. Large display type introduces each section, "
        "and body text stays short. Motion is used to explain: the investigation animates its five stages, and a scan bar at "
        "the bottom of every page sweeps over a strip of request bars as the page scrolls, lighting up the trigger pair in "
        "orange and the crash in red. All motion is reduced or disabled when the operating system asks for reduced motion.")


def ch_implementation(R: Report, info: dict) -> None:
    R.chapter_start("Implementation")
    R.h2("Technology Stack")
    R.table(["Layer", "Technology", "Why it was chosen"], [
        ("Core library", "Python 3.12, standard library only", "no dependencies to install in the target app"),
        ("Web integration", "ASGI middleware for FastAPI", "sees raw requests and responses, including the body"),
        ("Dashboard server", "FastAPI + Uvicorn", "type-validated JSON API, automatic API docs, streaming responses"),
        ("Front end", "React 19, Vite", "component model, fast builds, code-splitting of pages"),
        ("Testing", "pytest, FastAPI TestClient (httpx)", "fast, in-process tests of library and API"),
        ("Report tooling", "Playwright, python-docx", "automated screenshots, recordings and this document"),
    ], "Technology stack", widths=[1.4, 2.0, 2.6])
    R.p(f"The project contains about {loc('src/**/*.py')} lines of Python in the library and server, "
        f"{loc('examples/*.py')} lines in the examples and Bug Lab, {loc('tests/*.py')} lines of tests, and "
        f"{loc('dashboard/src/**/*.jsx', 'dashboard/src/**/*.js', 'dashboard/src/**/*.css')} lines of React and CSS in the dashboard.")

    R.h2("Module 1: Event Capture")
    R.p("`GhostBugMiddleware` is written as plain ASGI rather than with Starlette’s `BaseHTTPMiddleware`, so it can read "
        "the full request body, record it, and still hand an identical body to the application. For each request it creates "
        "a trace id (stored in a context variable so that code inside the request can call `record_event`), records a "
        "*request* event, runs the application, records an *exception* event if one escapes, and always records a *response* "
        "event with the status and duration. Sensitive headers are redacted and documentation paths are ignored.")
    R.p("The `Recorder` is thread-safe. Each event gets the next sequence number under a lock, is kept in a bounded "
        "in-memory buffer, and is appended to the file and flushed immediately:")
    R.code('''def record(self, kind, name, payload=None, trace_id=None) -> Event:
    with self._lock:
        event = Event(
            seq=next(self._seq), kind=EventKind(kind), name=name,
            trace_id=trace_id or _current_trace.get() or "-",
            wall_time=time.time(),
            # perf_counter, not monotonic: on Windows monotonic ticks only
            # every ~15 ms, which makes quick requests look simultaneous.
            mono_ns=time.perf_counter_ns(),
            payload=payload or {},
        )
        self._buffer.append(event)
        if self._file:
            self._file.write(json.dumps(event.to_dict(), default=str) + "\\n")
            self._file.flush()
    return event''', "Listing 5.1: Recorder.record (recorder.py)")
    R.p("`split_sessions` starts a new session wherever the sequence number does not increase, so restarting the "
        "application produces a new session in the same file.")

    R.h2("Module 2: Replay")
    R.p("`requests_from_events` groups events by trace id and rebuilds each request with its recorded status, "
        "exception and start/end times. The `Replayer` receives an application *factory* and an optional *reset* function, "
        "so each replay runs against a brand-new application with clean state. Requests are sent directly through the ASGI "
        "interface with `asyncio`: no sockets and no server are involved, which makes a replay take milliseconds.")
    R.code('''def replay(self, requests, expected=None, stop_on_failure=True) -> ReplayResult:
    app, recorder = self._build()          # fresh app + reset hook
    steps = asyncio.run(self._run(app, requests, expected, stop_on_failure))
    return ReplayResult(steps=steps, expected=expected,
                        events=recorder.events() if recorder else [])''', "Listing 5.2: Replayer.replay (replay.py)")
    R.p("A replay *reproduces* the failure only if the same request fails in the same way. The *strict* rule compares the type of the "
        "exception, its message (numbers and ids are ignored) and the functions of the application in the traceback; *flexible* leaves out the "
        "message and *legacy* compares only the type. This reduces, but does not remove, the risk that a different crash is mistaken for "
        "the original one. `reproduce` repeats a replay *n* times and reports the rate, which measures flakiness.")

    R.h2("Module 3: Ordering Search")
    R.p("From the recorded start and end times, `happens_before` computes for each request the set of requests that "
        "were answered before it arrived. Those must stay before it in any valid order; every other pair is concurrent.")
    R.code('''def happens_before(requests):
    preds = [set() for _ in requests]
    for j, b in enumerate(requests):
        for i, a in enumerate(requests):
            if i != j and a.end_ns is not None and b.start_ns is not None \\
                    and a.end_ns < b.start_ns:
                preds[j].add(i)
    return preds''', "Listing 5.3: The happens-before relation (ordering.py)")
    R.p("`nearest_orders` enumerates valid orders breadth-first, starting from the recorded order and swapping adjacent "
        "concurrent requests. Orders therefore come out by increasing number of swaps from the recording, which matches "
        "the idea that the real order was probably similar to the recorded one. The search replays each order (optionally "
        "several times for flaky bugs) up to `max_orders`. It records every trial, and from the passing and failing trials "
        "it derives the *trigger pairs*: pairs of requests whose relative order decides whether the crash happens.")
    R.code('''def nearest_orders(preds):
    start = tuple(range(len(preds)))
    seen, queue = {start}, deque([start])
    while queue:
        order = queue.popleft()
        yield order
        for k in range(len(order) - 1):
            a, b = order[k], order[k + 1]
            if a in preds[b]:
                continue                      # a must stay before b
            nxt = order[:k] + (b, a) + order[k + 2:]
            if nxt not in seen:
                seen.add(nxt); queue.append(nxt)''', "Listing 5.4: Nearest-first enumeration of valid orders")
    R.h3("Guided search")
    R.p("Nearest-first search needs one step for every request that lies between two others. In the library application of Section 8.3 it found the "
        "crash only as order number 518. The default is therefore the *guided* search. `evidence.py` collects what each request touched: custom "
        "events, ids in answers, and values in paths and bodies. Two overlapping requests score high if they touched the same thing, one of them "
        "changed it, few others touched it, and it is connected with the request that crashed. Three searches then take turns:")
    R.steps([
        "the next order of the nearest-first search,",
        "the next order made by swapping the pairs with the highest score,",
        "a random possible order.",
    ])
    R.p("Evidence can be wrong, so it decides only what is tried *first*. Every third try comes from the nearest-first search, so an order that "
        "this search reaches as number *k* is tried as number 3*k* at the latest, and no order is ever left out.")
    R.p("To keep the search small, only requests that are relevant to the failure (those up to the failing request) "
        "take part, and replays stop as soon as the expected failure appears.")

    R.h2("Module 4: Minimization")
    R.p("`ddmin` implements the algorithm of Zeller and Hildebrandt on indexes, so relative order is always preserved. "
        "Each tested subset is cached; the statistics record how many replays were run and how many were served from the "
        "cache. If the empty prefix already fails, the result is just the crashing request.")
    R.code('''n = 2
while len(current) >= 2:
    chunks = _split(current, n)
    reduced = False
    for chunk in chunks:                       # 1. one chunk alone still fails?
        if test(chunk):
            current, n, reduced = chunk, 2, True; break
    if not reduced:                            # 2. everything but one chunk?
        for i in range(len(chunks)):
            complement = [x for j, c in enumerate(chunks) if j != i for x in c]
            if test(complement):
                current, n, reduced = complement, max(n - 1, 2), True; break
    if not reduced:                            # 3. split finer, or stop
        if n >= len(current):
            break
        n = min(len(current), 2 * n)''', "Listing 5.5: The core loop of ddmin (minimize.py)")
    R.p("`find_minimal` ties the modules together: replay in the recorded order; if the crash hides, run the ordering "
        "search and take the first failing order; cut the sequence after the crashing request and pin that request; run "
        "ddmin on the prefix, with each test replaying `subset + [pinned]` `runs_per_test` times and counting it as failing "
        "after `min_hits` crashes; finally verify the minimal sequence `verify_runs` times. It returns a `Reproduction` with "
        "the ordering report, statistics and verification.")
    R.p("`regression_test_source` turns the minimal sequence into a pytest file that uses GhostBug to replay it. The test checks three things: "
        "the steps before still work, the recorded failure does not occur, and the last request is answered without a server error. So it fails "
        "while the bug is present and also when the application is broken in another way (Appendix D shows a generated test). GhostBug cannot know "
        "the right answer of the fixed application; the test leaves a place for the developer to add it.")

    R.h2("Module 5: Dashboard Server")
    R.p("`create_dashboard_app` builds the FastAPI application. Important implementation details:")
    R.bullets([
        "**Parse cache.** Parsed recordings are cached by file modification time and size, so refreshing the Sessions page does not re-read large files.",
        "**Replay lock.** A module-level lock serialises investigations, because a replay resets global application state.",
        "**Result cache and salt.** Results are cached by file, session, session fingerprint, settings and a *salt* supplied by plugins (the Bug Lab passes its bug switches), so switching a bug off gives a fresh result.",
        "**Saved investigations.** Each result is written to `.ghostbug/<file>.<n>.json` together with the settings, time taken and a fingerprint of the session (a hash of its length and first and last events). A saved result is shown only if the fingerprint still matches, so a result is not shown for a session that has grown since. The version of the application is saved too.",
        "**Reports.** `report.py` renders a saved result as Markdown (summary, settings, crash, ordering, ddmin statistics, numbered steps to reproduce and the regression test) and converts it to a standalone HTML page.",
        "**Live stream.** `/api/live/{file}` is a Server-Sent Events endpoint. It polls the file every 0.2 s for appended bytes, emits a compact JSON message per new event, signals new sessions when the sequence number restarts, and sends keep-alive comments.",
        "**Settings validation.** Pydantic models bound each setting (for example `max_orders` 1–2000) and reject `min_hits` greater than `runs_per_test`.",
        "**Plugins.** `ghostbug dashboard --lab MODULE` mounts extra routers; the Bug Lab is such a plugin.",
    ])
    R.h2("Front End")
    R.p("The React application has seven pages plus a not-found page. A 60-line router based on the History API "
        "keeps URLs such as `/sessions/lab.jsonl/0` shareable. Pages other than Home are loaded lazily, so the first load "
        "downloads only what the Home page needs. Performance techniques include one shared `IntersectionObserver` pool for "
        "all reveal animations, a single `requestAnimationFrame`-throttled scroll loop shared by the progress bar and the "
        "scan bar, and DOM updates through refs instead of React state for animations that change every frame. The Live "
        "page keeps incoming events in a ref and renders them in batches every 250 ms.")
    R.h2("Bug Lab Plugin and Demo Applications")
    R.h3("The shop")
    R.p("The demo shop (`examples/shop_app.py`) has two planted bugs that can be switched off to run the fixed code:")
    R.code('''@app.post("/cart/{user}/coupon")
def apply_coupon(user: str, body: Coupon):
    ...
    # BUG "coupon": the discount is frozen now, not recalculated when the cart changes.
    cart["discount"] = int(subtotal(cart) * cart["rate"])

@app.post("/cart/{user}/checkout")
def checkout(user: str):
    cart = cart_for(user)
    if not BUGS["coupon"]:
        cart["discount"] = int(subtotal(cart) * cart["rate"])   # the fix
    total = subtotal(cart) - cart["discount"]
    assert total >= 0, f"negative total {total} for {user}"''', "Listing 5.6: The planted coupon bug and its fix")
    R.h3("The cinema")
    R.p("The second application (`examples/ticket_app.py`) sells cinema seats. Seats, selections, bookings and payments are "
        "tables in an SQLite database, and a seat can be booked only once because `bookings.seat` is `UNIQUE`. Its first bug "
        "is a check that is not repeated: *select* verifies that the seat is free, but *confirm* does not look again.")
    R.code('''@app.post("/tickets/{user}/confirm")
async def confirm(user: str):
    await asyncio.sleep(PAYMENT_LATENCY)  # take the payment first
    with database.transaction() as db:
        ...
        if not BUGS["seat"] and db.execute(
                "SELECT 1 FROM bookings WHERE seat = ?", (chosen["seat"],)).fetchone():
            raise HTTPException(409, "someone else just booked this seat; payment returned")   # the fix
        # BUG "seat": the seat was free when it was selected, but that may no longer be true.
        booking = db.execute("INSERT INTO bookings (user, seat) VALUES (?, ?)",
                             (user, chosen["seat"])).lastrowid''', "Listing 5.7: The planted seat bug and its fix")
    R.p("The second bug is in the receipt: cancelling deletes the booking but keeps the payment, and the receipt assumes "
        "that the booking of a payment always exists, which raises a `TypeError`. For a replay, the factory "
        "`replay_app` gives every run its own empty in-memory database, so the real database file is never touched and no "
        "reset function is needed. The capture, replay, ordering and minimization modules were not changed to support this "
        "application. Only the dashboard gained an option, `--app-for`, that chooses the application by the recording’s "
        "file name.")
    R.h3("The Bug Lab")
    R.p("In the shop, removing an item first waits for a simulated inventory service. If a *remove* and a *coupon* request are sent "
        "almost together, the coupon can be applied before the removal takes effect even though the removal arrived first. "
        "This is the race that the ordering search uncovers. The Bug Lab (`examples/lab.py`) runs scenarios through an "
        "in-process client with a recorder attached. It mixes in seeded background traffic from other users, runs "
        "steps marked “same time as previous” in parallel threads, and also offers a background *live demo* that writes "
        "to `live.jsonl` (shop) or `tickets-live.jsonl` (cinema) slowly enough to watch.")
    R.h2("Applications in Other Projects and Privacy")
    R.p("`ghostbug.toml` describes an application that has its own folder and Python environment. GhostBug starts it in a child process, runs its "
        "startup and shutdown code, gives it test credentials and sends the requests. Ids that the server makes are translated, so that a later "
        "request refers to the object made in this replay. Because a replay really repeats the recorded writes, nothing is replayed until the "
        "file says which test environment is used, and the process does not see the variables of the developer's shell. It is not a security sandbox.")
    R.p("Secrets are removed while recording, by name and by form (for example bearer tokens), in headers, queries, bodies and messages. Recording "
        "files have a size limit. The dashboard accepts requests only from its own pages, and asks for a token when it can be reached from other computers.")
    R.h2("Experiment: Races Inside Request Handlers")
    R.p("Whole requests are replayed one after another, so two handlers that interrupt each other cannot be reproduced that way. For asynchronous "
        "code an experiment exists: the application marks a place with `await checkpoint(...)`, which does nothing in normal operation. `ghostbug "
        "interleave` lets only one request run at a time and decides at every checkpoint which one goes on, with the fewest deviations from the "
        "plain order first. It works only at marked places and not for threads or databases.")
    R.h2("Command-Line Interface")
    R.table(["Command", "What it does"], [
        ("ghostbug replay FILE --app M:F --runs N -v", "Replay a session N times and print the reproduction rate"),
        ("ghostbug orders FILE --app M:F --max-orders K", "Search request orders and print failing orders and trigger pairs"),
        ("ghostbug minimize FILE --app M:F --emit-test test_x.py", "Run the whole pipeline and write the regression test"),
        ("ghostbug check", "Try out the applications in ghostbug.toml and explain what prevents a replay"),
        ("ghostbug interleave FILE --app M:F", "Experiment: search inside requests, at the application’s checkpoints"),
        ("ghostbug bench benchmarks.cases --out FILE.csv", "Run cases whose right answer is known in advance"),
        ("ghostbug dashboard --dir recordings --app M:F --lab examples.lab", "Start the dashboard with analysis and the Bug Lab"),
        ('ghostbug dashboard … --app-for "tickets*.jsonl" M:F', "Also replay recordings with matching names against another application"),
    ], "CLI commands", widths=[3.0, 3.0], size=10)


def ch_pages(R: Report, info: dict) -> None:
    S = lambda n: SCREENS / n
    R.chapter_start("Dashboard Walkthrough")
    R.p("This chapter explains every page of the dashboard: what it is for, what each part shows, and which code and "
        "API routes are behind it. The screenshots were captured automatically from the running application with "
        "Playwright (`report/capture.py`), and screen recordings of the same flows are listed in Appendix B.")
    R.table(["Page", "URL", "Purpose", "Main code"], [
        ("Home", "/", "Explains the problem and the five-stage pipeline; guide to the pages", "pages/Home.jsx"),
        ("Sessions", "/sessions", "Lists recordings and sessions; upload and delete", "pages/Sessions.jsx"),
        ("Investigate", "/sessions/{file}/{n}", "Runs and explains an investigation; report and test", "pages/Investigate.jsx"),
        ("Bug Lab", "/lab", "Design, record and investigate scenarios with planted bugs", "pages/Lab.jsx, examples/lab.py"),
        ("Live", "/live", "Watch requests arrive in real time; crash alerts", "pages/Live.jsx"),
        ("Benchmark", "/benchmark", "Measure GhostBug on twelve known cases in two applications", "pages/Benchmark.jsx"),
        ("Docs", "/docs", "Architecture, algorithm, file format, API, glossary", "pages/Docs.jsx"),
    ], "Pages of the dashboard", widths=[0.9, 1.4, 2.4, 1.3], size=10)

    R.h2("Home Page")
    R.p("**Purpose.** The landing page answers three questions for a first-time visitor: what problem GhostBug solves, "
        "how it solves it, and where to go next.")
    R.p("**Hero.** A large title, a one-sentence summary and buttons: *Open the latest crash* (jumps straight to the "
        "most recent crashing session), *Try the Bug Lab* and *Read the docs*. The animated ghost’s eyes follow the pointer, with dashed orbit "
        "rings around it. The totals (recording files, sessions, events, crashes) come from `/api/recordings`.")
    R.figure(S("01-home-hero.png"), "Home page, hero section")
    R.p("**Pipeline.** Seven stops (*App, Capture, Recording, Replay, Reorder, Shrink, Verify & test*) are shown as an "
        "interactive diagram. Selecting a stage shows what it does, its input and output, and the source file that implements it "
        "(the content comes from `content.js`).")
    R.figure(S("03-home-pipeline.png"), "Interactive pipeline on the Home page, with the Reorder stage selected")
    R.p("**Page guide.** A grid of cards describes each page and links to it, so the user always knows which page does "
        "what. The Live page and the new features (settings, saved results, reports) are included.")
    R.figure(S("04-home-pages.png"), "Guide to the pages")

    R.h2("Sessions Page")
    R.p("**Purpose.** Shows every recording in the recordings folder. Each file is a group; each session inside it is a "
        "card with the number of requests and events, the start time, and either the crash (exception type and failing "
        "request) or “no crash”.")
    R.p("**Actions.** *Investigate* opens the session and starts the analysis. *Open* only views it. Files can be "
        "uploaded by dropping them on the drop zone (`PUT /api/recordings/{file}`; the name and contents are validated) and "
        "deleted with confirmation (`DELETE`, which also removes saved investigations). Sessions that have already been "
        "investigated show a badge, for example *45 → 4 requests*, and open with the saved answer instead of re-running.")
    R.figure(S("05-sessions.png"), "Sessions page")
    R.figure(S("06-sessions-upload.png"), "Uploading a recording through the drop zone")
    R.figure(S("15-sessions-investigated.png"), "A session that has already been investigated shows its result badge")

    R.h2("Investigate Page")
    R.p("**Purpose.** The core page. It takes one session from a crash to a minimal, verified reproduction and explains "
        "each stage as it happens. It is organised in four parts.")
    R.h3("Hero and crash summary")
    R.p("The hero names the file and session. The crash section shows what failed: the exception type and message, the "
        "failing request, when it happened, and how many requests the session contains.")
    R.figure(S("07-investigate-hero.png"), "Investigate page, hero")
    R.figure(S("08-investigate-crash.png"), "Crash summary of the session")
    R.h3("Progress card and investigation settings")
    R.p("The sticky card on the right shows the current stage as a ring, with a terminal-style log underneath "
        "(`$ replay ✓ no crash (bug hides)` …). The **Settings** panel exposes the parameters of the search:")
    R.table(["Setting", "Default", "Effect"], [
        ("Verification replays", "20", "How many times the minimal sequence is replayed to measure reliability"),
        ("Max orders to try", "100", "Upper bound on the ordering search"),
        ("Replays per candidate", "1", "Replays per order / ddmin test; raise for flaky bugs"),
        ("Crashes needed", "1", "How many of those replays must crash to count as failing (≤ replays per candidate)"),
        ("Same bug means", "strict", "How exactly a crash must match the recorded one: strict, flexible or legacy"),
        ("Order search", "guided", "Which orders are tried first: guided, nearest or random"),
    ], "Investigation settings", widths=[1.7, 0.8, 3.5], size=10)
    R.p("After a run, the card shows *Saved* with the time, the settings used and a *Run again* button. Opening the "
        "session later loads the saved result (`GET …/analysis`) instead of recomputing it.")
    R.figure(S("09-investigate-settings.png"), "Progress card with the Settings panel open", width=3.2)
    R.h3("The investigation")
    R.p("Five stages are presented as a timeline. **Capture** states how many requests and events were recorded. "
        "**Replay** shows whether the crash came back in the recorded order. In the race shown here it did not: “the bug "
        "hides”. **Reorder** shows how many orders were tried and the trigger pair: the remove request and the coupon "
        "request, as recorded (no crash) and swapped (crash). **Shrink** animates delta debugging, with dots for requests that are "
        "removed and orange squares for those needed, and reports the reduction and number of replays. **Verify** draws one "
        "mark per verification replay and states the reproduction rate.")
    R.figure(S("10-investigation-done.png"), "The completed investigation of the coupon race")
    R.h3("The answer")
    R.p("The answer section lists the minimal steps to reproduce in plain words, each linked to its request, and shows the "
        "generated pytest regression test with a copy button. The **report card** downloads the investigation as Markdown or "
        "as a standalone HTML page (`GET …/report?fmt=md|html`).")
    R.figure(S("11-answer.png"), "The answer: minimal steps, regression test and report downloads")
    R.figure(S("14-downloaded-report.png"), "The downloaded HTML report", width=5.0)
    R.h3("Request timeline and detail drawer")
    R.p("The timeline lists every request of the session with its status and timing; requests in the minimal sequence "
        "are highlighted, and the crashing request is marked. Clicking a row opens a drawer with the method, path, body, "
        "redacted headers, response status, and the custom events the application recorded inside that request (for "
        "example `cart.coupon` with the frozen discount).")
    R.figure(S("12-timeline.png"), "Request timeline of the session")
    R.figure(S("13-request-drawer.png"), "Request detail drawer for the crashing checkout request")

    R.h2("Bug Lab Page")
    R.p("**Purpose.** Provides dynamic input: the user writes a scenario and GhostBug records it against one of the two "
        "demo applications, so the whole pipeline can be tried without writing code.")
    R.bullets([
        "**App** switches between the shop and the cinema. The presets, actions, users and bug switches change with it.",
        "**Presets** load ready-made scenarios. For the shop: *Coupon, then remove*; *The ghost: remove races a coupon*; *Change quantity of a removed item*; *Two shoppers, two bugs*; and *Healthy shopping (no bug)*. For the cinema: *The ghost: two people, one seat*; *Same seat, one after the other*; *Receipt of a cancelled booking*; and *Healthy booking (no bug)*.",
        "**Scenario editor.** Each step has a user, an action (add item, remove item, apply coupon, set quantity and check out in the shop; select seat, confirm, cancel and open receipt in the cinema), and the item or seat. *Same time as ↑* sends the step concurrently with the previous one. Steps can be moved or deleted. After a run, each step shows the status it received.",
        "**How it will be sent** previews the steps in order, grouping concurrent ones.",
        "**Traffic.** A slider adds background requests from other users, a seed makes that traffic repeatable, and *Slow inventory* (or *Slow payment* in the cinema) delays that request so that concurrent steps can overtake them.",
        "**Bug switches** turn each planted bug on or off and show the faulty line of code, so the user can confirm that a fix makes the crash disappear.",
        "**Run and record** posts the scenario to `/api/lab/run`; the result card states whether it crashed, how many requests were recorded, and offers *Investigate this crash*.",
    ])
    R.figure(S("16-lab.png"), "Bug Lab: presets, scenario editor, traffic and bug switches")
    R.figure(S("17-lab-result.png"), "Bug Lab after recording a crashing scenario")
    R.figure(S("18-lab-bug-off.png"), "Bug switches with the quantity bug switched off", width=3.0)
    R.figure(S("19-lab-result-ok.png"), "The same scenario with the bug switched off no longer crashes")
    R.figure(S("41-lab-tickets.png"), "Bug Lab with the cinema application selected")

    R.h2("Live Page")
    R.p("**Purpose.** Shows a recording as it grows, which is how GhostBug would be used next to a running server. The "
        "page opens an `EventSource` on `/api/live/{file}`; the server pushes every new event as it is appended.")
    R.bullets([
        "**Watching** selects the file, shows the connection state and clears the view.",
        "**Live demo traffic** starts a background run of a Bug Lab preset at a chosen pace, so there is something to watch without starting another server.",
        "**Tiles** show requests seen, requests per second, refused requests (4xx) and crashes (5xx).",
        "**Crash alerts** appear the moment a crash is recorded, with *Investigate now* linking to that session.",
        "**Requests as they arrive** is a scrolling feed of the latest 80 requests; **Requests per second** is a 60-second chart with crash markers; **Who is active** shows the active users.",
    ])
    R.figure(S("29-live-waiting.png"), "Live page waiting for traffic")
    R.figure(S("30-live-streaming.png"), "Live page while demo traffic streams in")
    R.figure(S("31-live-crash-alert.png"), "A crash alert on the Live page")

    R.h2("Benchmark Page")
    R.p("**Purpose.** A small controlled benchmark to watch: eight synthetic scenarios in twelve configurations, some run twice with different traffic. Each records a known scenario buried in background "
        "traffic and runs the full pipeline on it. A case passes when GhostBug finds a minimal sequence that crashes in every "
        "verification replay, or, for the healthy cases, when nothing crashes. The traffic multiplier (×0.5, ×1, ×2) scales the "
        "background noise. Results can be exported as CSV, and `?run=1` in the URL starts the run immediately.")
    R.figure(S("33-benchmark-running.png"), "Benchmark while running")
    R.figure(S("35-benchmark-chart.png"), "Recorded versus minimal requests per case")
    R.figure(S("34-benchmark-done.png"), "Completed benchmark with summary tiles and the results table")

    R.h2("Docs Page")
    R.p("An in-app manual with a sticky table of contents. It covers an overview, how to run the project, what each page "
        "does, the end-to-end flow, the architecture, the algorithm step by step, the recording format with sample events, "
        "a map of the source code, the API routes and a glossary.")
    R.figure(S("20-docs.png"), "Docs page")
    R.figure(S("22-docs-algorithm.png"), "The algorithm section of the Docs page")

    R.h2("Supporting Screens")
    R.p("Unknown URLs show a themed not-found page with links back. FastAPI publishes interactive API documentation at "
        "`/api/docs`, where every route can be tried from the browser.")
    R.figure(S("23-not-found.png"), "Not-found page")
    if S("24-api-docs.png").exists():
        R.figure(S("24-api-docs.png"), "Interactive API documentation generated by FastAPI")
    R.h3("The scan bar")
    R.p("A strip of request bars runs along the bottom of every page and acts as the scroll indicator. As the page "
        "scrolls, a reticle sweeps across the strip and lights the bars it has passed. The two trigger bars light orange, "
        "and the last bar, the crash, flashes red at the end of the page. The read-out shows the scroll percentage as "
        "“requests scanned”. Clicking the reticle returns to the top. It is implemented in `components/ScanBar.jsx` and is "
        "updated directly on the DOM from the shared scroll loop.")
    for name, cap in (("25-scanbar-start.png", "Scan bar at the top of a page"), ("27-scanbar-near.png", "Scan bar passing the trigger pair"),
                      ("28-scanbar-end.png", "Scan bar at the end of the page, reaching the crash")):
        R.figure(S(name), cap)

    R.h2("Responsive Design: Phones and Tablets")
    R.p("The dashboard adapts to every screen size from a 360-pixel-wide phone to a wide desktop monitor. The layout is "
        "built from CSS grids whose columns collapse at two breakpoints. Below 1100 pixels (tablets), side-by-side panels "
        "stack into one column, and the Investigate page moves its progress card, with the *Start the investigation* "
        "button, above the five stages. Below 760 pixels (phones), the changes are larger:")
    R.bullets([
        "The navigation becomes two rows: the logo and *Refresh* on top, and the pages as a swipeable strip underneath.",
        "Headings scale down with the screen width (`clamp()`), and decorative elements such as the outer orbit rings are hidden.",
        "Each investigation stage shows its name above its explanation instead of in a separate column.",
        "Bug Lab step fields wrap two to a row; the request timeline shows only number, request and status; the Docs table of contents becomes a horizontal tab strip; wide tables scroll inside their cards.",
        "Single-column grids use `minmax(0, 1fr)`, so long code or URLs can never push the page wider than the screen.",
    ])
    R.p("The layouts were checked automatically. A Playwright script loads every page at widths of 360, 390, 768 and "
        "1024 pixels and reports any element that extends beyond the screen. After the changes, no page can be scrolled "
        "sideways at any of these widths.")
    for name, cap, w in (("36-phone-home.png", "Home page on a phone (390 × 844)", 2.6),
                         ("37-phone-investigate.png", "Investigate page on a phone: the progress card comes first", 2.6),
                         ("38-phone-reorder.png", "The Reorder stage on a phone", 2.6),
                         ("39-phone-lab.png", "Bug Lab scenario editor on a phone", 2.6),
                         ("40-tablet-sessions.png", "Sessions page on a tablet (768 × 1024)", 4.0)):
        R.figure(S(name), cap, width=w)


def ch_testing(R: Report, info: dict) -> None:
    R.chapter_start("Testing")
    R.h2("Testing Strategy")
    R.p("Testing was done at three levels. **Unit tests** check each algorithm in isolation with small, hand-made "
        "inputs, for example ddmin on a list where the failure needs two specific elements. **Integration tests** "
        "exercise the library against both demo applications through the real middleware and replayer, and the dashboard API "
        "through FastAPI’s `TestClient`. **System evaluation** is the benchmark, which runs the complete pipeline on "
        "recorded scenarios. The user interface was exercised in Microsoft Edge by the "
        "Playwright capture script, which opens and operates every page.")
    groups: dict[str, list[str]] = {}
    for tid in info.get("test_ids", []):
        f, name = tid.split("::", 1)
        groups.setdefault(f, []).append(name)
    desc = {
        "tests/test_recorder.py": "sequence numbers, thread safety, JSON Lines round trip, bounded buffer",
        "tests/test_fastapi_capture.py": "middleware records requests, bodies, crashes; redaction; ignored paths",
        "tests/test_replay.py": "rebuilding requests, clean state per replay, reproduction rate, sessions, CLI",
        "tests/test_ordering.py": "happens-before, valid orders, nearest-first and random search, trigger pairs, CLI",
        "tests/test_minimize.py": "ddmin properties, find_minimal, unreproducible and healthy recordings, regression test generation, CLI",
        "tests/test_dashboard.py": "API: listing, session detail, analysis, error cases, serving the web page",
        "tests/test_lab.py": "Bug Lab presets, scenarios, concurrency, bug switches, uploads and deletion",
        "tests/test_tickets.py": "the cinema application: SQLite storage, both bugs and fixes, hidden race found and shrunk, one dashboard for two applications",
        "tests/test_repairs.py": "damaged recordings, cancelled requests, time limits, changed applications",
        "tests/test_failure.py": "when two failures count as the same bug; checks for wrong answers",
        "tests/test_privacy.py": "removal of secrets, size limits, protection of the dashboard",
        "tests/test_external.py": "applications in other projects: ghostbug.toml, child process, ids, credentials",
        "tests/test_generated.py": "generated tests fail with the bug and when the application is broken in other ways",
        "tests/test_guided.py": "evidence, guided search and its safety rule, checkpoint experiment",
        "tests/test_bench.py": "the benchmark judges right and wrong results correctly",
        "tests/test_investigations.py": "settings, saved results across restarts, fingerprints, reports, live SSE stream",
    }
    R.h2("Automated Test Suite")
    R.p(f"The suite contains {len(info.get('test_ids', []))} tests. The result of the latest run, executed while this "
        f"report was generated, is: **{info.get('pytest_summary', '')}**.")
    R.table(["Test file", "Tests", "What is covered"],
            [(f.replace("tests/", ""), len(v), desc.get(f, "")) for f, v in groups.items()]
            + [("**Total**", sum(len(v) for v in groups.values()), "")],
            "Automated tests by file", widths=[2.0, 0.6, 3.4], size=10)
    R.h2("Representative Test Cases")
    cases = [
        ('Crash is captured', 'test_planted_bug_is_captured_as_exception', 'exception event recorded for the checkout'),
        ('Secrets are redacted', 'test_request_and_response_are_recorded', 'authorization header stored as “[redacted]”'),
        ('Threads do not share numbers', 'test_sequence_is_unique_across_threads', 'every event gets its own sequence number'),
        ('Sessions stay separate', 'test_sessions_in_one_file_stay_separate', 'runs in one file are read as separate sessions'),
        ('Coupon bug replays', 'test_replay_reproduces_the_bug', 'the recorded crash happens again'),
        ('Safe order does not crash', 'test_different_order_does_not_reproduce', 'no crash is reported'),
        ('Arrival order hides the race', 'test_arrival_order_misses_the_race', 'plain replay does not crash'),
        ('Search finds the race', 'test_search_finds_the_order_and_the_trigger', 'failing order and trigger pair found'),
        ('Only legal orders, nearest first', 'test_nearest_finds_every_valid_order_closest_first', 'all valid orders, by distance'),
        ('ddmin finds both culprits', 'test_ddmin_finds_the_two_culprits', '20 items reduced to [3, 7]'),
        ('Noise is removed', 'test_race_in_busy_traffic_is_cut_to_four_requests', 'more than 80 requests become 4; 20/20 verified'),
        ('Generated test works', 'test_emitted_regression_test_fails_until_fixed', 'fails with the bug, passes once fixed'),
        ('Bad uploads rejected', 'test_upload_rejects_bad_files', 'wrong name, path escape, broken and empty files refused'),
        ('Bad settings rejected', 'test_settings_are_used_and_validated', 'HTTP 422'),
        ('Result survives restart', 'test_investigation_is_saved_and_survives_restart', 'a new server returns the saved result'),
        ('Report download', 'test_reports_download', 'Markdown and HTML with steps'),
        ('Live stream', 'test_live_stream_reports_new_events', 'request, response and exception events arrive'),
        ('Second application: hidden race', 'test_race_is_hidden_then_found_and_shrunk', 'IntegrityError reproduced with 4 requests'),
        ('Second application: after the fix', 'test_race_is_gone_once_fixed', 'reported as not reproducible'),
        ('Two applications, one dashboard', 'test_dashboard_replays_each_recording_against_its_own_app', 'each recording uses its own application'),
        ('Bug switched off', 'test_bug_switches_change_the_outcome', 'no crash; 404 instead'),
    ]
    known = {t.split("::", 1)[1].split("[")[0] for t in info.get("test_ids", [])}
    missing = [c[1] for c in cases if c[1] not in known]
    assert not missing, f"test cases that do not exist: {missing}"
    status = "Pass" if "failed" not in info["pytest_summary"] and "passed" in info["pytest_summary"] else "See run"
    R.table(["ID", "Test case", "Automated test", "Expected result", "Status"],
            [(f"TC{i:02}", a, b, c, status) for i, (a, b, c) in enumerate(cases, 1)],
            "Representative test cases", widths=[0.5, 1.3, 2.1, 1.6, 0.5], size=9)
    R.h2("Benchmark Page Results")
    b = info.get("benchmark") or {}
    if b.get("rows"):
        head = [h for h in b["head"]]
        rows = []
        for r in b["rows"]:
            r = [c.replace("\n", " · ").replace("→", "").strip() for c in r]
            rows.append(r)
        keep = [i for i, h in enumerate(head) if h.strip().upper() not in ("RESULT",)]
        keep_head = [head[i].title() for i in keep] + ["Result"]
        rows = [[r[i] for i in keep] + [re.search(r"Pass|Fail|Error", r[-1]).group(0)] for r in rows]
        R.table(keep_head, rows, "Benchmark results (from the Benchmark page)", size=8.5)
        tiles = b.get("tiles") or []
        if tiles:
            R.p("Summary: " + "; ".join(tile_text(t) for t in tiles) + ".")
    R.p("The four *ghost* cases (two scenarios, each with two amounts of traffic) are the important ones: their crash does not happen when the "
        "recording is replayed in order. In each of them **only two orders were possible**, so finding the right one at the second try says "
        "nothing about harder searches; Section 8.4 does. The reduction depends on how much unrelated traffic was added and includes the "
        "requests after the crash, which are dropped at once; the length of the minimal sequence says more. The quantity bug reduces to a single request "
        "because setting the quantity of an item that is not in the cart crashes regardless of what came before. This "
        "shows that the result can be shorter than the steps the user took. ddmin promises only that no *single* request can be left "
        "out, not that no shorter sequence exists.")
    benchmark_section(R)


def csv_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def middle(rows: list[dict], key: str) -> str:
    values = [float(r[key]) for r in rows if r[key] != ""]
    return f"{statistics.median(values):g}" if values else "–"


def benchmark_section(R: Report) -> None:
    """Tables straight from BENCHMARK_RESULTS.csv."""
    rows = csv_rows(ROOT / "BENCHMARK_RESULTS.csv")
    R.h2("Benchmark with Known Answers")
    R.p("The command `ghostbug bench` is stricter than the page. For every case the requests that are really needed were written down before the "
        "benchmark was first run. (The library and the real bugs had been investigated earlier, so there the answer was already known.) A run is *as expected* only if GhostBug ends with exactly these requests, or finds nothing where there is no bug. A seed "
        "decides the traffic around the bug. Fixed applications and healthy traffic check for false alarms. Made-up, independent and historical "
        "cases are reported apart and never averaged together. The raw rows are in `BENCHMARK_RESULTS.csv`.")
    titles = {"synthetic": "Synthetic cases: planted bugs in demonstration applications",
              "independent": "Independent application (library-app), with a bug made on purpose",
              "historical": "Real bugs of published projects in the benchmark"}
    for kind, title in titles.items():
        part = [r for r in rows if r["kind"] == kind]
        table = []
        for case, search in dict.fromkeys((r["case"], r["strategy"]) for r in part):
            these = [r for r in part if (r["case"], r["strategy"]) == (case, search)]
            good = sum(int(r["as_expected"]) for r in these)
            table.append((case.replace("_", " "), these[0]["expect"], search, f"{good} of {len(these)}", middle(these, "order_number"),
                          middle(these, "requests"), middle(these, "minimal"), middle(these, "reliability")))
        if table:
            R.table(["Case", "Expected", "Search", "As expected", "Order no.", "Recorded", "Minimal", "Reliability"], table, title, size=8.5)
    R.p("The numbers are medians. *Order no.* is the number of the first order that failed (1: the recorded one). *Out of reach* marks real bugs "
        "that the order of whole requests cannot cause; there, finding nothing is the expected, honest answer. All 30 runs of the library "
        "application use one recording and differ only in the random part of the search, so nearest-first gives the same result each time.")


def ch_results(R: Report, info: dict) -> None:
    R.chapter_start("Results and Discussion")
    s = info.get("saved") or {}
    res = s.get("result") or {}
    reqs = info.get("race_requests") or []
    R.h2("Case Study: The Coupon Race")
    if res:
        R.p(f"The Bug Lab preset *The ghost: remove races a coupon* was recorded with background traffic: "
            f"{res['request_count']} requests and {res['event_count']} events. Shopper ravi adds a bag, then sends a "
            f"*remove* and a *coupon* request at the same time, then checks out. The removal waits for the inventory "
            f"service, so the coupon is applied while the bag is still in the cart. The discount is frozen at 50% of the "
            f"old total, the bag is then removed, and checkout computes a negative total and crashes.")
        o, d, v = res["ordering"], res["ddmin"], res["verification"]
        rows = [
            ("Recorded requests / events", f"{res['request_count']} / {res['event_count']}"),
            ("Crash in recorded order", "yes" if res["recorded_order_fails"] else "no (the bug hides)"),
            ("Orders tried", str(o.get("tries", "—"))),
            ("Distance of failing order", f"{o.get('distance', '—')} swap(s)"),
            ("Requests before the crash (ddmin input)", str(d["from"])),
            ("Minimal sequence", f"{d['to']} requests"),
            ("ddmin replays / cache hits", f"{d['replays']} / {d['cache_hits']}"),
            ("Reduction", f"{res['reduction'] * 100:.1f}%"),
            ("Verification", f"{v['reproduced']} / {v['runs']} replays crashed"),
            ("Total time", f"{s.get('seconds', 0):.2f} s"),
        ]
        R.table(["Measure", "Value"], rows, "Result of the case-study investigation", widths=[3.2, 2.8])
        if reqs:
            steps = []
            for i in res["minimal"]:
                r = reqs[i]
                body = (r.body or b"").decode("utf-8", "ignore")
                steps.append(f"`{r.method} {r.path}` {body}")
            R.p("The minimal reproduction, in the order that crashes:")
            R.steps(steps)
        R.p("The trigger pair is the remove and the coupon request: in the recorded order (remove first) the checkout "
            "succeeds, and with only those two swapped it crashes. The developer now knows both the minimal input and the "
            "exact ordering condition, and has a regression test that will pass once the discount is recomputed at checkout.")
    seat = (info.get("seat_saved") or {}).get("result")
    R.h2("Second Case Study: Two People, One Seat")
    if seat:
        o, d, v = seat["ordering"], seat["ddmin"], seat["verification"]
        R.p("To check that the result is not specific to the shop, the same procedure was applied to the cinema application, "
            f"which stores its data in SQLite. The preset *The ghost: two people, one seat* recorded {seat['request_count']} requests. "
            "Priya selects seat A1 and confirms; while her payment is being taken, Karan selects the same seat, which still "
            "looks free. Her booking is stored first, and when Karan confirms, the database rejects a second booking of the "
            "seat and the request crashes with `IntegrityError: UNIQUE constraint failed: bookings.seat`.")
        R.figure(SCREENS / "42-tickets-crash.png", "The crash recorded in the cinema application")
        R.p("Replayed in arrival order the crash disappears, because Karan’s selection then comes after Priya’s booking "
            f"and is politely refused. GhostBug found the failing order after trying {o['tries']} orders ({o['distance']} swap from the "
            f"recording), reduced the session to {d['to']} requests in {d['replays']} replays, and the result crashed in "
            f"{v['reproduced']} of {v['runs']} verification replays. The minimal reproduction is:")
        steps = []
        for i in seat["minimal"]:
            r = info["seat_requests"][i]
            steps.append(f"`{r.method} {r.path}` {(r.body or b'').decode('utf-8', 'ignore')}")
        R.steps(steps)
        R.figure(SCREENS / "43-tickets-answer.png", "GhostBug’s answer for the cinema application")
        R.p("The two applications differ in domain, storage and type of failure (an assertion in Python code and a database "
            "constraint). The analysis engine treated both the same way and needed no changes.")
    R.h2("A Separate Application: the Library")
    R.p("The library application is a project of its own, with its own Python environment, start-up code, login key and ids made by the server. "
        "It contains one bug made on purpose: a renewal that waits for a slow service does not notice that the book was returned meanwhile. "
        "The recording has 23 requests of four members. The minimal sequence has four: lend, return, renew, open the reminders. The "
        "nearest-first search found the failing order only as number 518, beyond the default limit of 100; the guided search finds it as "
        "number 2. This recording was used while the guided search was developed, so it is an example and not evidence.")
    R.h2("Which Order First? A Comparison")
    rows = csv_rows(ROOT / "benchmarks" / "search_comparison.csv")
    budget = int(rows[0]["budget"])
    R.p(f"The research question of Section 2.9 was tested with {len(rows):,} searches: 2 to 10 overlapping requests, four kinds of bug, 30 seeds, "
        f"at most {budget} tries, and three qualities of evidence: good, none and misleading. Every order was really replayed. The seeds of a "
        "pilot run, which led to a change of the search, were not used again.")
    table = []
    for search in ("arrival", "nearest", "flips", "guided", "random"):
        cells = []
        for clues in ("good", "none", "misleading"):
            these = [r for r in rows if r["strategy"] == search and r["clues"] == clues]
            tries = [int(r["orders_tried"]) if r["found"] == "1" else budget for r in these]
            cells.append(f"{sum(r['found'] == '1' for r in these) / len(these):.0%} / {statistics.mean(tries):.1f}")
        table.append(({"arrival": "recorded order only", "flips": "swaps by evidence only"}.get(search, search), *cells))
    R.table(["Search", "Good evidence", "No evidence", "Misleading evidence"], table,
            "Searches that found the bug / mean number of tries (a failed search counts as the whole budget)", widths=[1.8, 1.4, 1.4, 1.4])
    R.p("Two results stand out. The guided search is far better than nearest-first, even with missing or misleading evidence. But **random "
        "search is at least as good as the guided one, and usually slightly better**. Evidence helps the guided search a little, not enough to "
        "beat chance. The answer to the research question is therefore: compared with nearest-first, yes; compared with random search, no, not "
        "on these cases. Only two to five requests matter in them, so a random order is often right. Bugs that need a long exact order might "
        "give another result and were not tested.")
    R.p("The guided search is still the default because it keeps a promise that random search cannot give: no order is left out, and wrong "
        "evidence costs at most a factor of three compared with nearest-first.")
    R.h2("Real Bugs of Published Projects")
    R.p("Four bugs that had been reported and fixed in open-source projects were run in the affected and in the fixed version. No code of these "
        "projects was changed.")
    R.table(["Project and report", "Bug", "Versions", "Result"], [
        ("Strawberry GraphQL, pull request 4660", "A default list is shared between requests", "0.330.0 / 0.330.1", "Found: 9 to 2 requests"),
        ("Datasette, issue 2356", "The links of a new table are sometimes forgotten", "0c9c59f / 7c26c6a",
         "Found: 17 to 3 or 4 requests; 19 of 200 replays fail, 0 of 200 when fixed"),
        ("Strawberry GraphQL, pull request 4256", "One object serves two requests at once", "0.298.0 / 0.298.1",
         "Not found by whole requests; found by the checkpoint experiment"),
        ("Datasette, issue 1231", "Internal tables are made twice", "dd5ee8e / c00f29a", "Not found"),
    ], "Real bugs that were tried", widths=[1.6, 1.8, 1.1, 1.5], size=10)
    R.p("The test that GhostBug generated for the first bug fails on the affected version and passes on the fixed one. The second bug had been "
        "seen by its developers as a test that fails now and then; it depends on chance, so each candidate had to be replayed 20 times or more.")
    R.p("The bugs were known beforehand and the requests were chosen so that they can occur. GhostBug reproduced and shortened them, it did not "
        "discover them. Four chosen cases are no sample and give no success rate. The last two show the limit of the method: handlers that "
        "interrupt each other cannot be reproduced by ordering whole requests.")
    R.h2("Achievement of Objectives")
    R.table(["Objective", "Outcome"], [
        ("Capture with minimal intrusion", "One `add_middleware` line; events flushed per line; secrets redacted"),
        ("Deterministic replay", "In-process ASGI replay against a fresh app; same-failure matching"),
        ("Order-dependent bugs", "Happens-before and guided search found the hidden races of both demonstration applications and of the library application"),
        ("Minimization", "Results are 1-minimal: no single request can be left out"),
        ("Reliability measure", "Reproduction rate from repeated replays; 100% for bugs that depend only on order, less for unstable ones"),
        ("Actionable output", "Plain-language steps, Markdown/HTML report, pytest regression test"),
        ("Explainable dashboard", "Seven pages with animated stages, live monitor, Bug Lab and benchmark"),
    ], "Objectives and outcomes", widths=[2.2, 3.8])
    R.h2("Limitations")
    R.bullets([
        "Only the order of whole requests is explored. Races inside handlers need the checkpoint experiment, which covers only marked places in asynchronous code.",
        "Nearly all cases are synthetic and were written by the author of the tool. Only four real bugs were tried, chosen because they run on the development computer.",
        "An order allowed by happens-before was possible given the timing. That does not prove that the server used it.",
        "Only known secrets are removed from recordings; a secret under an unusual name must be added to the settings.",
        "All measurements come from one Windows computer.",
        "Replays need a way to create a fresh application and reset its state; applications that depend on external "
        "databases need a test database or stubs.",
        "The number of valid orders grows quickly with the number of concurrent requests; the search is bounded by "
        "`max_orders` and may miss a bug.",
        "Truly random failures (for example, ones that depend on random numbers that are not recorded) can only be "
        "handled statistically through *replays per candidate* and *crashes needed*.",
    ])


def ch_conclusion(R: Report, info: dict) -> None:
    R.chapter_start("Conclusion and Future Scope")
    R.h2("Conclusion")
    R.p("GhostBug shows that a hard-to-reproduce crash in a web application can be turned into a short, reliable, "
        "executable reproduction automatically. Recording at the level of HTTP requests keeps the data small and readable. "
        "The happens-before relation limits the search to orders that could really have happened. Delta debugging removes the "
        "noise, verification measures how reliable the result is, and the generated test fails if the same bug comes back.")
    R.p("The comparison gave a mixed answer to the research question: evidence about shared data makes the search much better than trying the "
        "nearest orders first, but not better than random search on the cases tested. On four real bugs the method worked for two, needed an "
        "extension for a third and failed for the fourth. These results mark where the approach is useful: bugs decided by the order of whole requests.")
    R.p("The dashboard makes each of these steps visible and interactive. With the Bug Lab, the live monitor and the "
        "benchmark, the project works as a practical tool, as a teaching aid for debugging algorithms, and as a "
        "measurable evaluation of its own claims.")
    R.h2("Future Scope")
    R.bullets([
        "**More real bugs:** a larger set of reported bugs, chosen by a fixed rule, so that a success rate means something.",
        "**Harder comparison:** cases that need a long exact order, where random search should become weaker.",
        "**More frameworks:** integrations for Django (ASGI) and Flask (WSGI).",
        "**State snapshots:** record database changes alongside requests to replay applications that use a real database.",
        "**Races inside handlers:** checkpoints in common libraries, so that applications need no marks, and generated tests for them.",
        "**CI integration:** a GitHub Action that minimizes crashes found in staging and opens a pull request with the regression test.",
        "**Production use:** sampling of requests and export to observability tools.",
    ])


def references(R: Report) -> None:
    R.unnumbered("References")
    refs = [
        "J. Gray, “Why do computers stop and what can be done about it?”, Tandem Computers, Technical Report 85.7, 1985.",
        "L. Lamport, “Time, clocks, and the ordering of events in a distributed system”, *Communications of the ACM*, vol. 21, no. 7, pp. 558–565, 1978.",
        "A. Zeller and R. Hildebrandt, “Simplifying and isolating failure-inducing input”, *IEEE Transactions on Software Engineering*, vol. 28, no. 2, pp. 183–200, 2002.",
        "S. Lu, S. Park, E. Seo and Y. Zhou, “Learning from mistakes: a comprehensive study on real world concurrency bug characteristics”, in *Proc. ASPLOS*, 2008, pp. 329–339.",
        "R. O’Callahan, C. Jones, N. Froyd, K. Huey, A. Noll and N. Partush, “Engineering record and replay for deployability”, in *Proc. USENIX Annual Technical Conference*, 2017.",
        "A. Zeller, *Why Programs Fail: A Guide to Systematic Debugging*, 2nd ed. Morgan Kaufmann, 2009.",
        "M. Musuvathi, S. Qadeer, T. Ball, G. Basler, P. A. Nainar and I. Neamtiu, “Finding and reproducing Heisenbugs in concurrent programs”, in *Proc. OSDI*, 2008.",
        "Q. Luo, F. Hariri, L. Eloussi and D. Marinov, “An empirical analysis of flaky tests”, in *Proc. ACM SIGSOFT FSE*, 2014, pp. 643–653.",
        "ASGI (Asynchronous Server Gateway Interface) Specification. https://asgi.readthedocs.io/",
        "FastAPI documentation. https://fastapi.tiangolo.com/",
        "Uvicorn documentation. https://www.uvicorn.org/",
        "React documentation. https://react.dev/",
        "Vite documentation. https://vite.dev/",
        "pytest documentation. https://docs.pytest.org/",
        "JSON Lines format. https://jsonlines.org/",
        "WHATWG HTML Living Standard, “Server-sent events”. https://html.spec.whatwg.org/multipage/server-sent-events.html",
        "Playwright for Python documentation. https://playwright.dev/python/",
        "M. Musuvathi and S. Qadeer, “Iterative context bounding for systematic testing of multithreaded programs”, in *Proc. PLDI*, 2007, pp. 446–455.",
        "S. Burckhardt, P. Kothari, M. Musuvathi and S. Nagarakatte, “A randomized scheduler with probabilistic guarantees of finding bugs”, in *Proc. ASPLOS*, 2010, pp. 167–178.",
        "C. Flanagan and P. Godefroid, “Dynamic partial-order reduction for model checking software”, in *Proc. POPL*, 2005.",
        "J.-D. Choi and A. Zeller, “Isolating failure-inducing thread schedules”, in *Proc. ISSTA*, 2002.",
        "C. Scott et al., “Minimizing faulty executions of distributed systems”, in *Proc. USENIX NSDI*, 2016.",
        "Q. Li et al., “Transactions make debugging easy”, in *Proc. CIDR*, 2023.",
        "A. T. Endo and A. Møller, “NodeRacer: event race detection for Node.js applications”, in *Proc. IEEE ICST*, 2020.",
        "Datasette, issues 1231 and 2356. https://github.com/simonw/datasette/issues",
        "Strawberry GraphQL, pull requests 4256 and 4660. https://github.com/strawberry-graphql/strawberry/pulls",
    ]
    for i, ref in enumerate(refs, 1):
        par = R.doc.add_paragraph()
        par.paragraph_format.left_indent = Cm(1.0)
        par.paragraph_format.first_line_indent = Cm(-1.0)
        par.paragraph_format.space_after = Pt(4)
        R._rich(par, f"[{i}]\t{ref}")


def appendices(R: Report, info: dict) -> None:
    R.chapter = "A"
    R.unnumbered("Appendix A: User Manual")
    R.p("**Installation (Windows, PowerShell).**", align="l")
    R.code('''cd D:\\MCA_PROJECTS\\ghostbug
py -3.12 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -e ".[dev]"
pytest                                   # run the test suite''')
    R.p("**Run the demo.** Double-click `run-demo.bat` (or run `python -m examples.demo`). It records a "
        "crash in each demo application, starts the dashboard with the Bug Lab, and opens http://127.0.0.1:8001. Keep the window open while using the "
        "dashboard.", align="l")
    R.p("**Investigate a crash.**", align="l")
    R.steps([
        "Open **Sessions** and click **Investigate** on a session marked with a crash (or *Open the latest crash* on Home).",
        "Optionally open **⚙ Settings** and change the verification replays, maximum orders or flaky-bug settings.",
        "Press **Start the investigation** and follow the five stages, or press **Done – see the answer**.",
        "Read the minimal steps, copy the regression test, or download the Markdown/HTML report.",
    ])
    R.p("**Design your own scenario.**", align="l")
    R.steps([
        "Open **Bug Lab**, choose the shop or the cinema, pick a preset or add steps; tick *same time as ↑* to send a step together with the previous one.",
        "Choose the amount of background traffic and whether the slow service (inventory or payment) is on.",
        "Press **Run and record**; if it crashes, press **Investigate this crash**.",
        "Switch a bug off and run again to confirm that the fixed code no longer crashes.",
    ])
    R.p("**Watch live traffic.** Open **Live**, pick a preset under *Live demo traffic* and press "
        "**Start**. Requests appear as they are recorded; a crash raises an alert with *Investigate now*.", align="l")
    R.p("**Use GhostBug in your own FastAPI application.**", align="l")
    R.code('''from ghostbug import Recorder
from ghostbug.integrations.fastapi import GhostBugMiddleware

app.add_middleware(GhostBugMiddleware, recorder=Recorder("recordings/app.jsonl"))''')
    R.code('''ghostbug minimize recordings/app.jsonl --app myapp:create_app --reset myapp:reset --emit-test tests/test_crash.py
ghostbug dashboard --dir recordings --app myapp:create_app --reset myapp:reset''')

    R.unnumbered("Appendix B: Screen Recordings")
    R.p("The following screen recordings, captured from the running application, accompany this report in the folder "
        "`report/media/videos/`. They can be played in any modern browser or media player.", align="l")
    vids = [
        ("01-tour-of-the-pages.webm", "A tour of all pages, scrolling each one (shows the scan bar, animations and page guide)."),
        ("02-bug-lab-to-answer.webm", "Bug Lab: choosing the race preset, recording it, investigating, and reading the answer and report."),
        ("03-live-monitor-crash.webm", "Live page: starting demo traffic, watching requests stream in, the crash alert and *Investigate now*."),
        ("04-benchmark-run.webm", "Benchmark: running all twelve cases and the resulting chart and table."),
        ("05-scan-bar.webm", "Close-up of the scan bar as the page scrolls to the crash and back to the top."),
        ("06-second-app-seat-race.webm", "The cinema application: recording the race for one seat in the Bug Lab and investigating it."),
    ]
    vids = [v for v in vids if (VIDEOS / v[0]).exists()]  # list only what was recorded
    rows = []
    for name, what in vids:
        f = VIDEOS / name
        size = f"{f.stat().st_size / 1e6:.1f} MB" if f.exists() else "—"
        rows.append((f"`{name}`", what, size))
    R.table(["File", "Content", "Size"], rows, "Screen recordings", widths=[2.0, 3.3, 0.7], size=10)

    R.unnumbered("Appendix C: Sample Recording")
    lines = info.get("sample_lines") or []
    if lines:
        R.p("The first events of the Bug Lab recording (`lab.jsonl`), formatted for readability:", align="l")
        pretty = "\n\n".join(json.dumps(json.loads(l), indent=2)[:900] for l in lines[:3])
        R.code(pretty)

    R.unnumbered("Appendix D: Generated Regression Test and Report")
    test = (info.get("saved") or {}).get("result", {}).get("regression_test") or info.get("regression_test")
    if test:
        R.p("The pytest file written by GhostBug for the coupon race (request bodies and headers as recorded):", align="l")
        R.code(test)
    R.figure(SCREENS / "14-downloaded-report.png", "The HTML report downloaded from the Investigate page", width=5.0)

    R.unnumbered("Appendix E: Project Structure")
    R.code('''ghostbug/
├── src/ghostbug/
│   ├── events.py              Event model and kinds
│   ├── recorder.py            Recorder, load_events, split_sessions, record_event
│   ├── integrations/fastapi.py   ASGI capture middleware
│   ├── replay.py              RecordedRequest, Failure, Replayer
│   ├── failure.py             when two failures count as the same bug
│   ├── privacy.py             removal of secrets while recording
│   ├── config.py, process.py, worker.py, rewrite.py   applications in other projects
│   ├── ordering.py, evidence.py   happens-before, order search, trigger pairs
│   ├── interleave.py          experiment: races inside handlers
│   ├── testing.py             what generated tests use
│   ├── bench.py               ghostbug bench
│   ├── minimize.py            ddmin and find_minimal
│   ├── cli.py                 ghostbug replay | orders | minimize | interleave | check | bench | dashboard
│   └── dashboard/
│       ├── server.py          JSON API, saved investigations, live SSE
│       ├── report.py          Markdown / HTML reports
│       └── static/            built React application
├── dashboard/src/             React source (pages, components, motion, router)
├── examples/
│   ├── shop_app.py            demo shop (in memory) with planted bugs
│   ├── ticket_app.py          demo cinema (SQLite) with planted bugs
│   ├── lab.py                 Bug Lab plugin, presets, benchmark, live demo
│   ├── busy_client.py, race_client.py, ticket_client.py, demo.py
├── benchmarks/                comparison of searches, cases with known answers
├── case_studies/              four real bugs of published projects
├── audit/                     experiments that check the tool’s claims
├── tests/                     pytest suite
├── report/                    capture.py, diagrams.html, build_report.py, media/
├── run-demo.bat               one-click demo
└── pyproject.toml''')

    R.unnumbered("Appendix F: List of Automated Tests")
    rows = [(t.split("::")[0].replace("tests/", ""), t.split("::", 1)[1]) for t in info.get("test_ids", [])]
    R.table(["File", "Test"], rows, None, widths=[2.0, 4.0], size=9)


def main() -> int:
    info = load_data()
    R = Report()
    front_matter(R, info)
    # main body: new section with arabic page numbers
    body = R.doc.add_section(WD_SECTION.NEW_PAGE)
    margins(body)
    body.different_first_page_header_footer = False
    page_numbers(body, "decimal")
    ch_introduction(R, info)
    ch_literature(R, info)
    ch_srs(R, info)
    ch_design(R, info)
    ch_implementation(R, info)
    ch_pages(R, info)
    ch_testing(R, info)
    ch_results(R, info)
    ch_conclusion(R, info)
    references(R)
    appendices(R, info)
    R.save(ask_to_update="--for-word" not in sys.argv)
    print(f"wrote {OUT.relative_to(ROOT)}  ({OUT.stat().st_size / 1e6:.1f} MB), tests: {info['pytest_summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
