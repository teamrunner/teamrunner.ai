"""The tutorial, replayed: every file and command on tutorial.html and its step pages
(tutorial-1.html onward), in page order.

Files are <pre data-file="hello/...">: written (or replaced) in a fresh workspace, a team's
in its teams/ folder and an experiment's ("experiments/...") in its experiments/ folder,
where `teamrunner new` puts a reader's own.
Edits are <div class="diff" data-edit="hello/...">, shown as a diff: its "-" and
context lines must be in the file as one block, and become its "+" and context
lines, everywhere they appear. A diff touches only the lines it shows, so it
works on an example whichever version of TeamRunner copied it.
Commands are <code class="cmd" data-run>: run there, and each must succeed; with
data-expect="text", its output must also contain that text. data-run="skip" marks
a command that costs money or opens a browser: shown on the page, not replayed.
Every run is a rehearsal, so no model is called and no key is needed.
The Browser version of each step names the page's buttons as <b class="ui">; each of
those labels must be words the installed `teamrunner ui` shows (D137 (6)): the whole of
a piece of text in its page, of a title, aria-label, placeholder or alt there, or of a
string in its scripts. A label left only in a comment, or inside a longer sentence, is
not found.

    python tests/test_tutorial.py                 # the tutorial.html beside tests/
    python tests/test_tutorial.py path/to/tutorial.html

It uses whichever `teamrunner` is installed: PyPI's in this repository's CI, the
wheel about to be released in the package's.
"""

from __future__ import annotations

import html.parser
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class Steps(html.parser.HTMLParser):
    """Collects ("file", path, text), ("edit", path, (old, new)) and ("run", command, expect)
    in page order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.steps: list[tuple] = []
        self._open: tuple[str, str, str | None] | None = None
        self._text: list[str] = []
        self._edit: dict | None = None  # inside <div data-edit>: its path, lines, and the line open now
        self.labels: list[str] = []  # <b class="ui"> labels: the page's buttons, by name
        self._label: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self._edit is not None:
            if tag == "div":
                self._edit["line"] = [(a.get("class") or "x").split()[0], []]
            return
        if tag == "b" and a.get("class") == "ui":
            self._label = []
        elif tag == "div" and "data-edit" in a:
            self._edit = {"path": a["data-edit"], "lines": [], "line": None}
        elif tag == "pre" and "data-file" in a:
            self._open, self._text = ("file", a["data-file"], None), []
        elif tag == "code" and "data-run" in a and a["data-run"] != "skip":
            self._open, self._text = ("run", "", a.get("data-expect")), []

    def handle_data(self, data):
        if self._label is not None:
            self._label.append(data)
        if self._edit is not None and self._edit["line"] is not None:
            self._edit["line"][1].append(data)
        elif self._open:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "b" and self._label is not None:
            self.labels.append("".join(self._label))
            self._label = None
            return
        if self._edit is not None and tag == "div":
            e = self._edit
            if e["line"] is not None:  # a line of the diff ends
                kind, text = e["line"]
                e["lines"].append((kind, "".join(text)[2:]))  # drop the "- ", "+ " or "  " in front
                e["line"] = None
            else:  # the diff ends
                old = "\n".join(t for k, t in e["lines"] if k != "p")
                new = "\n".join(t for k, t in e["lines"] if k != "m")
                self.steps.append(("edit", e["path"], (old, new)))
                self._edit = None
            return
        if self._open and tag in ("pre", "code"):
            kind, path, expect = self._open
            text = "".join(self._text)
            self.steps.append((kind, path, text) if kind == "file" else (kind, text.strip(), expect))
            self._open = None


def place(work: Path, path: str) -> Path:
    """Where a file the page names goes in the workspace: experiments/… as written, and a
    team's file (hello/team.yaml) in teams/."""
    return work / path if path.startswith("experiments/") else work / "teams" / path


def teamrunner() -> list[str]:
    found = shutil.which("teamrunner")
    return [found] if found else [sys.executable, "-m", "teamrunner"]


SHOWN_ATTRIBUTES = ("title", "aria-label", "placeholder", "alt")


class Shown(html.parser.HTMLParser):
    """The words a page shows: its text outside <script> and <style>, and the attributes a
    reader sees or hears. Comments are left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._hidden += 1
        self.texts.extend(value for name, value in attrs if name in SHOWN_ATTRIBUTES and value)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._hidden:
            self._hidden -= 1

    def handle_data(self, data):
        if not self._hidden:
            self.texts.append(data)


def js_strings(source: str) -> list[str]:
    """The strings in a script: "…", '…', and the fixed parts of `…${…}…`. Comments and
    regular expressions are stepped over, so nothing in them counts."""
    found: list[str] = []
    depths: list[int] = []  # one for each `…${ still open: the { } open inside it
    last = ""  # the last character of code that was not a space
    i, n = 0, len(source)

    def template(i: int) -> tuple[int, bool]:
        """Reads a template from i to its closing ` or its next ${; True when it stopped at ${."""
        piece: list[str] = []
        while i < n:
            c = source[i]
            if c == "\\":
                piece.append(source[i + 1:i + 2])
                i += 2
            elif c == "`":
                found.append("".join(piece))
                return i + 1, False
            elif source.startswith("${", i):
                found.append("".join(piece))
                return i + 2, True
            else:
                piece.append(c)
                i += 1
        return i, False

    while i < n:
        c = source[i]
        if source.startswith("//", i):
            end = source.find("\n", i)
            i = n if end < 0 else end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif c in "\"'":
            piece: list[str] = []
            i += 1
            while i < n and source[i] not in (c, "\n"):
                if source[i] == "\\":
                    i += 1
                piece.append(source[i:i + 1])
                i += 1
            found.append("".join(piece))
            i, last = i + 1, c
        elif c == "`" or (c == "}" and depths and depths[-1] == 0):
            if c == "}":
                depths.pop()
            i, inside = template(i + 1)
            if inside:
                depths.append(0)
            last = "`"
        elif c == "/" and (not last or last in "(,=:[!&|?{};+-*%<>~^"):  # a regular expression
            i += 1
            in_class = False
            while i < n and source[i] != "\n" and (in_class or source[i] != "/"):
                if source[i] == "\\":
                    i += 1
                elif source[i] in "[]":
                    in_class = source[i] == "["
                i += 1
            i, last = i + 1, "/"
        else:
            if depths and c in "{}":
                depths[-1] += 1 if c == "{" else -1
            if not c.isspace():
                last = c
            i += 1
    return found


def ui_texts() -> set[str] | None:
    """Every piece of text the installed `teamrunner ui` can show, with runs of spaces made
    one: from its page and its scripts, in the Python that runs `teamrunner` (this one, or
    the one named in the script's first line)."""
    pythons = [sys.executable]
    found = shutil.which("teamrunner")
    if found:
        try:
            first = Path(found).read_text(encoding="utf-8", errors="replace").splitlines()[0]
            if first.startswith("#!"):
                pythons.insert(0, first[2:].strip())
        except (OSError, IndexError):
            pass
    ask = ("import pathlib, teamrunner; print(pathlib.Path(teamrunner.__file__).parent "
           "/ 'ui' / 'static')")
    for python in pythons:
        try:
            done = subprocess.run([python, "-c", ask], capture_output=True, text=True, encoding="utf-8")
        except OSError:
            continue
        static = Path(done.stdout.strip())
        if done.returncode == 0 and static.is_dir():
            return shown_texts(static)
    return None


def shown_texts(static: Path) -> set[str]:
    """The same, for the page and scripts in one folder."""
    texts: list[str] = []
    for f in sorted(static.iterdir()):
        if f.suffix == ".html":
            page = Shown()
            page.feed(f.read_text(encoding="utf-8", errors="replace"))
            texts += page.texts
        elif f.suffix == ".js":
            texts += js_strings(f.read_text(encoding="utf-8", errors="replace"))
    return {" ".join(t.split()) for t in texts}


def main() -> int:
    # Windows consoles default to a code page with no ✓ or ✗; print UTF-8 everywhere
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    page = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "tutorial.html"
    parser = Steps()
    text = page.read_text(encoding="utf-8")
    parser.feed(text)
    # The tutorial is one page per step: the contents page links tutorial-1.html onward,
    # and they are replayed in order, as one reader working through them would.
    for name in sorted(set(re.findall(r'href="(tutorial-\d+\.html)"', text)),
                       key=lambda n: int(re.search(r"\d+", n).group())):
        parser.feed((page.parent / name).read_text(encoding="utf-8"))
    files = sum(1 for s in parser.steps if s[0] in ("file", "edit"))
    runs = sum(1 for s in parser.steps if s[0] == "run")
    if not files or not runs:
        print(f"{page}: no marked files or commands found")
        return 1

    shown = ui_texts()
    if shown is None:
        print("  ✗ could not find the installed teamrunner ui's files to check the button names")
        return 1
    missing = sorted({label for label in parser.labels if " ".join(label.split()) not in shown})
    if missing:
        print("  ✗ the tutorial names buttons teamrunner ui does not have: " + ", ".join(missing))
        return 1
    print(f"  ✓ {len(set(parser.labels))} button names on the page are in teamrunner ui")

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp, "home")  # an empty home: no key file, so nothing could call a model
        home.mkdir()
        env.update(HOME=str(home), USERPROFILE=str(home))
        work = Path(tmp, "work")
        work.mkdir()
        # A person is asked once where their workspace is, and their teams and experiments
        # are then found by name. Nobody is asked here, so the workspace is named.
        env["TEAMRUNNER_WORKSPACE"] = str(work)
        version = subprocess.run(teamrunner() + ["--version"], capture_output=True, text=True,
                                 encoding="utf-8", env=env).stdout.strip()
        print(f"{page.name}: {files} files and edits, {runs} commands, with {version}")
        for kind, what, extra in parser.steps:
            if kind == "file":
                target = place(work, what)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(extra, encoding="utf-8")
                print(f"  wrote {what}")
                continue
            if kind == "edit":
                target, (old, new) = place(work, what), extra
                text = target.read_text(encoding="utf-8") if target.exists() else ""
                if old not in text:
                    print(f"  ✗ edit {what}\n    these lines are not in it:\n"
                          + "\n".join("      " + line for line in old.splitlines()))
                    return 1
                target.write_text(text.replace(old, new), encoding="utf-8")
                print(f"  edited {what}" + (f" ({text.count(old)} places)" if text.count(old) > 1 else ""))
                continue
            words = shlex.split(what)
            if words[0] != "teamrunner":
                print(f"  ✗ {what}\n    a tutorial command must start with teamrunner")
                return 1
            done = subprocess.run(teamrunner() + words[1:], cwd=work, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)
            said = done.stdout + done.stderr
            if done.returncode != 0 or (extra and extra not in said):
                why = f"exit code {done.returncode}" if done.returncode else f"no “{extra}” in its output"
                print(f"  ✗ {what}  ({why})\n" + "\n".join("    " + line for line in said.splitlines()))
                return 1
            print(f"  ✓ {what}")
    print("The tutorial works as written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
