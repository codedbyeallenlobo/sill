"""Exact Office actions: a new blank Word/Excel/PowerPoint document, and a formatted Word file written
directly (no clicking around in Word's ribbon)."""
import re
import time
from pathlib import Path

OFFICE = {  # what the user may call it -> (COM name, what to add, window caption ends with)
    "word": ("Word.Application", "Documents", "Word"),
    "excel": ("Excel.Application", "Workbooks", "Excel"),
    "powerpoint": ("PowerPoint.Application", "Presentations", "PowerPoint"),
}
ALIASES = {"ms word": "word", "microsoft word": "word", "winword": "word", "word document": "word",
           "ms excel": "excel", "microsoft excel": "excel", "spreadsheet": "excel",
           "ms powerpoint": "powerpoint", "microsoft powerpoint": "powerpoint", "power point": "powerpoint",
           "ppt": "powerpoint"}


def office_app(name: str) -> str | None:
    n = " ".join(name.lower().replace(".exe", "").split())
    n = ALIASES.get(n, n)
    return n if n in OFFICE else None


def new_document(app: str) -> str:
    """Open a new blank document in Word, Excel or PowerPoint and bring it to the front. Never reuses a
    document that's already open (such as a recovered one)."""
    import comtypes
    import comtypes.client
    import uiautomation as auto

    prog, coll, suffix = OFFICE[app]
    comtypes.CoInitialize()  # Sill runs tasks in a thread: COM must be ready there for all of this
    try:
        try:
            obj = comtypes.client.GetActiveObject(prog)
        except OSError:
            obj = comtypes.client.CreateObject(prog)
        obj.Visible = True
        if app == "powerpoint":
            doc = getattr(obj, coll).Add(True)
            doc.Slides.Add(1, 1)  # a title slide
        else:
            doc = getattr(obj, coll).Add()
        name = doc.Name
        try:
            doc.Activate()
        except Exception:
            pass
        title = "PowerPoint" if app == "powerpoint" else app.capitalize()
        for _ in range(20):  # bring its window to the front
            time.sleep(0.3)
            for w in auto.GetRootControl().GetChildren():
                if (w.Name or "").startswith(name) and (w.Name or "").endswith(suffix):
                    try:
                        w.SetActive()
                    except Exception:
                        pass
                    return (f'opened a new blank {title} document "{name}"; it is in front, ready to paste '
                            "or type into")
        return f'opened a new blank {title} document "{name}"'
    finally:
        comtypes.CoUninitialize()


# ---- formatted Word file ------------------------------------------------------------------------------
NUMBERED = re.compile(r"^(\d{1,2})[.)]\s+(.+)")


def _inline(par, text: str):
    """**bold** and *italic* inside a line."""
    for part in re.split(r"(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            par.add_run(part[2:-2]).bold = True
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            par.add_run(part[1:-1]).italic = True
        else:
            par.add_run(part)


def build_docx(text: str, path: Path, title: str = "") -> int:
    """Write text to a .docx with real Word styles. Light markup: "# " title, "## " heading,
    "### " subheading, "- " bullet, "**bold**". Plain text works too: the first line becomes the title
    and short numbered lines ("1. Headline") become headings, with the lines under them as paragraphs."""
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    lines = [l.rstrip() for l in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    marked = any(l.startswith(("# ", "## ", "### ")) for l in lines)
    first = True
    if title:
        doc.add_heading(title, level=0)
        first = False
    count = 0
    for line in lines:
        s = line.strip()
        if not s:
            continue
        count += 1
        if s.startswith("### "):
            doc.add_heading(s[4:], level=2)
        elif s.startswith("## "):
            doc.add_heading(s[3:], level=1)
        elif s.startswith("# "):
            doc.add_heading(s[2:], level=0 if first else 1)
        elif s.startswith(("- ", "* ", "• ")):
            _inline(doc.add_paragraph(style="List Bullet"), s[2:].strip())
        elif first and not marked and len(s) <= 150:
            doc.add_heading(s, level=0)  # plain text: its first line is the title
        elif not marked and NUMBERED.match(s) and len(s) <= 200:
            doc.add_heading(s, level=1)  # "1. Headline" -> a heading per story
        elif re.fullmatch(r"https?://\S+", s):
            p = doc.add_paragraph()
            r = p.add_run(s)
            r.font.size = Pt(9)
            r.italic = True
        else:
            _inline(doc.add_paragraph(), s)
        first = False
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return count


def free_name(path: Path) -> Path:
    """path, or "name (2).docx" etc. if it exists: never replace a file."""
    if not path.exists():
        return path
    for i in range(2, 100):
        p = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not p.exists():
            return p
    raise FileExistsError(f"too many files called {path.name}")
