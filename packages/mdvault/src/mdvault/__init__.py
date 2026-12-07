"""Read and change an Obsidian-style vault: a folder of Markdown notes with
optional YAML frontmatter, linked by [[wikilinks]] or ordinary Markdown links.

No UI, no index files: the folder is the source of truth, so the same vault
works in Obsidian, a text editor or anything built on this.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter
from urllib.parse import unquote
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

import yaml

__all__ = [
    "MARKDOWN", "SKIP_DIRS", "Link", "LinkGraph", "Note", "Vault",
    "markdown_links", "parse", "safe_filename", "set_fields", "wikilinks",
]

# [[Target]], [[Target|shown text]], [[Target#Heading]], [[Target#Heading|shown]],
# or [text](target), [text](<target with spaces>), [text](target "title");
# not images, ![alt](picture.png).
_LINK = re.compile(
    r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]"
    r"|(?<!!)\[[^\]]*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)"
)
# Fenced code blocks and inline code: links in them are examples, not links.
_CODE = re.compile(r"(?ms)^(```|~~~).*?^\1|`[^`\n]*`")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_UNSAFE = re.compile(r'[/\\:*?"<>|]')


def parse(text: str) -> tuple[dict, str]:
    """Split a note into its frontmatter (a dict, empty if none) and body."""
    if text.startswith("---\n") or text.startswith("---\r\n"):
        end = re.search(r"\r?\n---[ \t]*(\r?\n|$)", text[3:])
        if end:
            raw = text[3 : 3 + end.start()]
            try:
                meta = yaml.safe_load(raw) or {}
            except yaml.YAMLError:
                return {}, text
            if isinstance(meta, dict):
                return meta, text[3 + end.end() :]
    return {}, text


def set_fields(text: str, fields: dict) -> str:
    """`text` with each of `fields` set in its frontmatter, one line each:
    a key's line is replaced where it has one, else the key is added at the
    end; a note without frontmatter gets some. Everything else stays as it
    was, comments and order included."""
    lines = {key: f"{key}: " + yaml.safe_dump(value, default_flow_style=True).splitlines()[0]
             for key, value in fields.items()}
    end = re.search(r"\r?\n---[ \t]*(\r?\n|$)", text[3:]) if text.startswith("---\n") or text.startswith("---\r\n") else None
    if end is None:
        return "---\n" + "".join(f"{line}\n" for line in lines.values()) + "---\n" + text
    head, rest = text[: 3 + end.start()], text[3 + end.start() :]
    for key, line in lines.items():
        pattern = re.compile(rf"(?m)^{re.escape(key)}:.*$")
        head = pattern.sub(lambda _: line, head, count=1) if pattern.search(head) else f"{head}\n{line}"
    return head + rest


def _links(text: str) -> list[tuple[str, str]]:
    """("wiki", title) and ("markdown", target) pairs, in order, outside code."""
    found = []
    for m in _LINK.finditer(_CODE.sub(" ", text)):
        if m.group(1) is not None:
            found.append(("wiki", m.group(1).strip()))
        else:
            found.append(("markdown", m.group(2)))
    return found


def wikilinks(text: str) -> list[str]:
    """[[link]] targets in order, without headings or aliases, outside code."""
    return [target for kind, target in _links(text) if kind == "wiki"]


def _local_target(target: str) -> str | None:
    """A Markdown link's target as a local path: anchors and <> dropped,
    %-escapes decoded; None for web addresses and same-page anchors."""
    target = target.strip().removeprefix("<").removesuffix(">")
    if _SCHEME.match(target):
        return None
    target = unquote(target.partition("#")[0].partition("?")[0])
    return target or None


def markdown_links(text: str) -> list[str]:
    """Local targets of ordinary Markdown links, in order, outside code."""
    targets = (_local_target(t) for kind, t in _links(text) if kind == "markdown")
    return [t for t in targets if t is not None]


def safe_filename(title: str) -> str:
    """A file name for a title: characters file systems reject become '-'."""
    name = _UNSAFE.sub("-", title).strip().strip(".")
    return name or "Untitled"


def _tags(value: object) -> list[str]:
    if isinstance(value, str):
        return [t.strip().lstrip("#") for t in value.split(",") if t.strip()]
    if isinstance(value, list):
        return [str(t).lstrip("#") for t in value if t is not None]
    return []


def _date(value: object) -> date | None:
    """A frontmatter date: YAML reads 2026-10-05 as one, quoted it's text."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()) if value else None
    except ValueError:
        return None


@dataclass
class Note:
    path: Path
    relpath: str
    """Path inside the vault, with '/' separators, e.g. "projects/garden.md"."""
    title: str
    tags: list[str] = field(default_factory=list)
    refs: list[tuple[str, str]] = field(default_factory=list)
    """Links in order: ("wiki", title) for [[links]], ("path", path in the
    vault) for Markdown links to notes, even ones that don't exist yet."""
    modified: datetime = field(default_factory=datetime.now)
    pinned: bool = False
    status: str = ""
    """The frontmatter's `status:`, lowercased, e.g. "waiting"; "" if none."""
    since: date | None = None
    """The frontmatter's `since:`, the day the status last changed; None if
    none, or not a date."""
    decisions: int = 0
    """How many decisions wait in the body's `## Before` section: its
    unticked `- [ ] Decide:` lines."""
    meta: dict = field(default_factory=dict)
    """The frontmatter as it was read with the note: every field, also
    those the note has no name for. `read()` reads it again from disk."""

    @property
    def links(self) -> list[str]:
        """The [[link]] targets."""
        return [target for kind, target in self.refs if kind == "wiki"]

    @property
    def folder(self) -> str:
        return self.relpath.rpartition("/")[0]

    def read(self) -> tuple[dict, str]:
        """The note's frontmatter and body, read fresh from disk; a file
        that isn't Markdown is all body."""
        text = self.path.read_text(errors="replace")
        return parse(text) if self.path.suffix in MARKDOWN else ({}, text)

    @property
    def body(self) -> str:
        return self.read()[1]


def _note_path(root: Path, note: Path, target: str, suffixes: tuple[str, ...]) -> str | None:
    """Where a Markdown link from `note` points, as a path in the vault, if
    it points to a note there (a folder counts as its README)."""
    path = _target_path(root, note, target)
    return _where(root, path, suffixes, {}) if path else None


def _target_path(root: Path, note: Path, target: str) -> str | None:
    """The full path a Markdown link from `note` names, if it is in the
    vault: from the text and the note's place alone, no disk."""
    base = root if target.startswith("/") else note.parent
    path = os.path.normpath(base / target.lstrip("/"))
    return path if os.path.commonpath([root, path]) == str(root) else None


def _where(root: Path, full: str, suffixes: tuple[str, ...], seen: dict[str, str | None]) -> str | None:
    """The path in the vault of the note at `full`, a folder counting as its
    README; None if it isn't a note's. This asks the disk, once per path
    for one `seen`."""
    if full in seen:
        return seen[full]
    path = Path(full)
    if path.is_dir():
        path = next((path / n for n in ("README.md", "readme.md", "index.md") if (path / n).is_file()), path)
    seen[full] = where = path.relative_to(root).as_posix() if path.suffix in suffixes else None
    return where


MARKDOWN = (".md", ".markdown")
"""The suffixes read for frontmatter and links. A file listed under another
suffix (a screen capture, `.ans`) shows Markdown's marks as text, so it
loads plain: its file name as title, no fields, links or decisions."""


def _load(root: Path, path: Path, suffixes: tuple[str, ...] = (".md",)) -> Note:
    return _load_raw(root, path, suffixes)[0]


def _load_raw(root: Path, path: Path, suffixes: tuple[str, ...],
              seen: dict[str, str | None] | None = None) -> tuple[Note, list[tuple[str, str]]]:
    """A note read from disk, and its links as written (_raw_refs), which a
    vault keeps to look them up again without reading the note. `seen` is
    what one reading of the vault has asked the disk so far (_where)."""
    try:
        text = path.read_text(errors="replace") if path.suffix in MARKDOWN else ""
    except OSError:
        text = ""
    meta, body = parse(text)
    raw = _raw_refs(root, path, body)
    title = meta.get("title")
    updated = meta.get("updated_at")
    if isinstance(updated, (int, float)) and not isinstance(updated, bool):
        modified = datetime.fromtimestamp(updated)
    else:
        modified = datetime.fromtimestamp(path.stat().st_mtime)
    return Note(
        path=path,
        relpath=path.relative_to(root).as_posix(),
        title=str(title) if title else path.stem,
        tags=_tags(meta.get("tags")),
        refs=_resolve(root, raw, suffixes, {} if seen is None else seen),
        modified=modified,
        pinned=meta.get("pinned") is True,
        status=str(meta.get("status") or "").strip().casefold(),
        since=_date(meta.get("since")),
        decisions=_decisions(body),
        meta=meta,
    ), raw


# A `## Before` section, up to the next heading of its level or above.
_BEFORE = re.compile(r"(?ims)^##[ \t]+Before[ \t]*$(.*?)(?=^#{1,2}[ \t]|\Z)")
_DECIDE = re.compile(r"(?m)^[ \t]*[-*+][ \t]+\[ \][ \t]+Decide:")


def _decisions(body: str) -> int:
    """The unticked `- [ ] Decide:` lines in a body's `## Before` section,
    outside code."""
    before = _BEFORE.search(_CODE.sub(" ", body))
    return len(_DECIDE.findall(before.group(1))) if before else 0


def _raw_refs(root: Path, path: Path, body: str) -> list[tuple[str, str]]:
    """A note's links in order, before the disk is asked: ("wiki", title)
    for a [[link]], ("local", full path) for a Markdown link to a file or
    folder in the vault (_target_path). They depend on the text and the
    note's place alone."""
    raw = []
    for kind, target in _links(body):
        if kind == "wiki":
            raw.append(("wiki", target))
        elif (local := _local_target(target)) and (full := _target_path(root, path, local)):
            raw.append(("local", full))
    return raw


def _resolve(root: Path, raw: list[tuple[str, str]], suffixes: tuple[str, ...],
             seen: dict[str, str | None]) -> list[tuple[str, str]]:
    """A note's `refs` from its links (_raw_refs): where each Markdown link
    points in the vault (_where), which depends on the folders and READMEs
    there, not on the note."""
    refs = []
    for kind, target in raw:
        if kind == "wiki":
            refs.append(("wiki", target))
        elif where := _where(root, target, suffixes, seen):
            refs.append(("path", where))
    return refs


def _refs(root: Path, path: Path, body: str, suffixes: tuple[str, ...]) -> list[tuple[str, str]]:
    return _resolve(root, _raw_refs(root, path, body), suffixes, {})


@dataclass(frozen=True)
class Link:
    target: str
    """A [[link]]'s title as written, or a Markdown link's path in the vault."""
    note: Note | None
    """The note it points to, or None if there is no such note yet."""
    path: str | None = None
    """For a Markdown link, the path in the vault it points to."""


class LinkGraph:
    """Who links to whom, resolved once for a list of notes."""

    def __init__(self, notes: list[Note]) -> None:
        self.notes = notes
        index: dict[str, Note] = {}
        for note in notes:
            for key in (note.title, note.path.stem, note.relpath.removesuffix(".md")):
                index.setdefault(key.casefold(), note)
        paths = {n.relpath.casefold(): n for n in notes}
        self._out: dict[str, list[Link]] = {}
        self._in: dict[str, list[Note]] = {n.relpath: [] for n in notes}
        for note in notes:
            links, seen = [], set()
            for kind, target in note.refs:
                found = (index if kind == "wiki" else paths).get(target.casefold())
                # Each note once, however many times and ways it's linked.
                key = found.relpath if found is not None else (kind, target.casefold())
                if key in seen:
                    continue
                seen.add(key)
                links.append(Link(target, found, target if kind == "path" else None))
                if found is not None and found is not note:
                    self._in[found.relpath].append(note)
            self._out[note.relpath] = links

    def links_from(self, note: Note) -> list[Link]:
        """The note's links, in order, each once, including missing notes."""
        return self._out.get(note.relpath, [])

    def links_to(self, note: Note) -> list[Note]:
        """Notes that link to `note`."""
        return self._in.get(note.relpath, [])

    def unlinked(self, exclude: Note | None = None) -> list[Note]:
        """Notes nothing links to, apart from `exclude` (e.g. the home note)."""
        return [n for n in self.notes if not self._in.get(n.relpath) and n is not exclude]


# Folders of code projects that hold dependencies or build output, whose
# READMEs and changelogs aren't notes.
SKIP_DIRS = frozenset(
    "node_modules target build dist venv site-packages vendor __pycache__".split()
)


class Vault:
    # A folder changed this recently (in ns) may change again within its
    # modification time's grain (a second on HFS+, two on FAT), so it's
    # listed again on the next walk.
    _fresh_ns = 2_000_000_000

    def __init__(
        self,
        root: Path | str,
        suffixes: tuple[str, ...] = (".md",),
        skip_dirs: frozenset[str] = SKIP_DIRS,
    ) -> None:
        self.root = Path(root).expanduser()
        self.suffixes = suffixes
        self.skip_dirs = skip_dirs
        # Each folder's listing, by path: its inode and modification time,
        # its folders' paths and its notes' paths, full and from the top
        # (see _walk).
        self._listings: dict[str, tuple[tuple[int, int] | None, list[str], list[tuple[str, str]]]] = {}
        # How many walks found a folder added, gone, or with something
        # added, removed or renamed in it: where a note's Markdown links
        # point depends on those (a folder, its README), not on the note.
        self._shape = 0
        # The notes read, by full path: the file's size and modification
        # time then, the note, and its links as written (see notes()).
        self._kept: dict[str, tuple[tuple[int, int], Note, list[tuple[str, str]]]] = {}
        self._kept_shape = -1  # _shape when the kept notes' links were last looked up
        self._reading = threading.Lock()

    def _paths(self):
        """Every note's path."""
        for path, _ in self._walk():
            yield Path(path)

    def _walk(self):
        """Every note's path, full and from the vault's top with `/`. A
        folder's listing is kept and read again only once the folder's
        inode or modification time changes, as when a file in it is added,
        removed or renamed, so walking the vault again costs a stat per
        folder rather than a listing (work item 060). The `shape` moves when
        a listing read again differs from the one kept."""
        old, new = self._listings, {}
        now, top = time.time_ns(), len(os.path.join(self.root, ""))
        moved = False
        todo = [str(self.root)]
        while todo:
            folder = todo.pop()
            try:
                st = os.stat(folder)
            except OSError:
                continue
            fresh = now - st.st_mtime_ns < self._fresh_ns
            key = None if fresh else (st.st_ino, st.st_mtime_ns)
            listing = was = old.get(folder)
            if listing is None or key is None or listing[0] != key:
                try:
                    listing = (key, *self._list(folder, top))
                except OSError:
                    continue
                # The listing says whether the folder changed, not its time: a note saved through a
                # temporary file and a rename moves the time and no name (hill work/181).
                moved = moved or was is None or was[1:] != listing[1:]
            new[folder] = listing
            todo.extend(reversed(listing[1]))
            yield from listing[2]
        if moved or old.keys() != new.keys():
            self._shape += 1
        self._listings = new

    def _list(self, folder: str, top: int) -> tuple[list[str], list[tuple[str, str]], list[tuple[str, str]]]:
        """A folder's folders to walk into and its notes, as os.walk sees
        them (a link to a folder isn't walked into), as paths: the notes'
        full and from the vault's top (`top` characters in). Then every
        name in it, hidden ones too, with what it is: a folder, a file, or a
        link and where it points, which is what a path through the folder
        depends on (`shape`)."""
        dirs, notes, names = [], [], []
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                    kind = "link " + os.readlink(entry.path) if entry.is_symlink() else "folder" if is_dir else "file"
                except OSError:
                    is_dir, kind = False, "?"
                names.append((entry.name, kind))
                if entry.name.startswith("."):
                    continue
                if is_dir:
                    if entry.name not in self.skip_dirs and not entry.is_symlink():
                        dirs.append(entry.path)
                elif os.path.splitext(entry.name)[1] in self.suffixes:
                    notes.append((entry.path, entry.path[top:].replace(os.sep, "/")))
        return sorted(dirs), sorted(notes), sorted(names)

    def notes(self) -> list[Note]:
        """Every note, sorted by title. Hidden files and folders, and
        dependency and build folders (`skip_dirs`), are skipped.

        A note read once is kept, and read again only once its file's size
        or modification time changes, or while that time is within the last
        seconds (`_fresh_ns`: two saves in one tick of the file system's
        clock leave the same time). So reading a vault again costs a stat
        per note and the notes that changed (hill work/181). Where a kept
        note's Markdown links point is looked up again, without reading
        it, once the vault's `shape` moved: a link to a folder points to its
        README.
        A kept note is the same object from one call to the next, so don't
        change one in place."""
        with self._reading:
            paths = [path for path, _ in self._walk()]
            relink = self._shape != self._kept_shape
            self._kept_shape = self._shape
            now, kept, found = time.time_ns(), {}, []
            seen: dict[str, str | None] = {}  # what this reading has asked the disk of a link's path
            for path in paths:
                try:
                    st = os.stat(path)
                except OSError:
                    st = None
                key = (st.st_size, st.st_mtime_ns) if st is not None else None
                had = self._kept.get(path)
                if had is None or key is None or had[0] != key or now - key[1] < self._fresh_ns:
                    note, raw = _load_raw(self.root, Path(path), self.suffixes, seen)
                else:
                    _, note, raw = had
                    if relink and any(kind == "local" for kind, _ in raw):
                        refs = _resolve(self.root, raw, self.suffixes, seen)
                        if refs != note.refs:
                            note = replace(note, refs=refs)
                if key is not None:
                    kept[path] = (key, note, raw)
                found.append(note)
            self._kept = kept
        return sorted(found, key=lambda n: (n.title.casefold(), n.relpath))

    @property
    def shape(self) -> int:
        """A number that moves when the vault's layout does, as `stamp()`
        or `notes()` last found it: a folder came or went, or in one a name
        was added, removed or renamed, turned from a file into a folder, or
        a link was pointed elsewhere. A note saved again under its name
        leaves it, however the save was made. While it stays, every path
        in the vault leads where it did, links followed, so a program can
        keep what it worked out from paths (hill work/181)."""
        return self._shape

    def stamp(self) -> tuple:
        """What the vault looks like, without reading its notes: their paths,
        sizes and modification times, and the top-level folders. While it
        stays the same, so do `notes()` and `folders()`, so a program can
        poll it to notice changes made by others. It reads again only the
        folders that changed since the last walk, and stats the rest and the
        notes."""
        found = []
        for path, relpath in self._walk():
            try:
                st = os.stat(path)
            except OSError:
                continue
            found.append((relpath, st.st_size, st.st_mtime_ns))
        return tuple(sorted(found)), tuple(self.folders())

    def folders(self) -> list[str]:
        """The vault's top-level folders, notes or not (in a folder of
        projects, the projects), skipping the same folders as `notes()`."""
        try:
            entries = list(os.scandir(self.root))
        except OSError:
            return []
        return sorted(
            (e.name for e in entries if e.is_dir() and not e.name.startswith(".") and e.name not in self.skip_dirs),
            key=str.casefold,
        )

    def resolve(self, link: str, notes: list[Note] | None = None) -> Note | None:
        """The note a [[link]] points to: by title, else by path."""
        notes = self.notes() if notes is None else notes
        key = link.strip().casefold()
        for note in notes:
            if note.title.casefold() == key:
                return note
        for note in notes:
            if note.relpath.casefold().removesuffix(".md") == key.removesuffix(".md"):
                return note
        return None

    def backlinks(self, note: Note, notes: list[Note] | None = None) -> list[Note]:
        """Notes that link to `note`."""
        return self.graph(notes).links_to(note)

    def graph(self, notes: list[Note] | None = None) -> LinkGraph:
        """Links between notes, resolved once."""
        return LinkGraph(self.notes() if notes is None else notes)

    def activity(self, notes: list[Note] | None = None) -> Counter[date]:
        """How many notes were last changed on each day."""
        notes = self.notes() if notes is None else notes
        return Counter(n.modified.date() for n in notes)

    def _free_path(self, folder: str, title: str, suffix: str, keep: Path | None = None) -> Path:
        base = self.root / folder if folder else self.root
        stem = safe_filename(title)
        path = base / f"{stem}{suffix}"
        n = 2
        while path.exists() and path != keep:
            path = base / f"{stem} {n}{suffix}"
            n += 1
        return path

    def create(self, title: str, folder: str = "") -> Note:
        """A new, empty note named after `title` (never overwrites a note)."""
        path = self._free_path(folder, title, ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x"):
            pass
        return _load(self.root, path, self.suffixes)

    def update(self, note: Note, fields: dict) -> Note:
        """Set `fields` in `note`'s frontmatter (set_fields), replacing the
        file in one go, and give the note as it is now."""
        text = set_fields(note.path.read_text(errors="replace"), fields)
        new = note.path.with_name(f".{note.path.name}.{os.getpid()}")
        new.write_text(text)
        new.replace(note.path)
        return _load(self.root, note.path, self.suffixes)

    def rename(self, note: Note, title: str) -> Note:
        """Give `note` a new title: rename its file, and update a `title:`
        in its frontmatter if it has one. Links to it are not rewritten."""
        text = note.path.read_text(errors="replace")
        meta, _ = parse(text)
        if "title" in meta:
            text = re.sub(r"(?m)^title:.*$", "title: " + yaml.safe_dump(title).splitlines()[0], text, count=1)
            note.path.write_text(text)
        new = self._free_path(note.folder, title, note.path.suffix, keep=note.path)
        if new != note.path:
            os.rename(note.path, new)
        return _load(self.root, new, self.suffixes)
