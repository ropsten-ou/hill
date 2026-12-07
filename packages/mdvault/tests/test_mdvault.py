import os
from datetime import date, datetime

import pytest

from mdvault import Vault, markdown_links, parse, safe_filename, wikilinks


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_parse_splits_frontmatter():
    meta, body = parse("---\ntitle: Root\ntags: [a, b]\n---\nHello\n")
    assert meta == {"title": "Root", "tags": ["a", "b"]}
    assert body == "Hello\n"


def test_parse_without_or_with_broken_frontmatter():
    assert parse("Just text") == ({}, "Just text")
    assert parse("---\n: [broken\n---\nbody") == ({}, "---\n: [broken\n---\nbody")
    assert parse("---\nno end") == ({}, "---\nno end")


def test_wikilinks_drop_headings_and_aliases():
    text = "See [[Projects]], [[garden#Setup|the setup]] and [[ Root |home]]."
    assert wikilinks(text) == ["Projects", "garden", "Root"]


def test_safe_filename():
    assert safe_filename('a/b: c?') == "a-b- c-"
    assert safe_filename("  ") == "Untitled"


def test_notes_titles_tags_links_and_hidden_files(tmp_path):
    write(tmp_path / "Root.md", "---\ntitle: Home\nupdated_at: 1790685222\n---\n[[Projects]]\n")
    write(tmp_path / "Projects.md", "---\ntags: project, list\nstatus: Waiting\nsince: 2026-10-05\n---\n# Local\n[[Root]]\n")
    write(tmp_path / "sub" / "deep.md", "plain")
    write(tmp_path / ".app" / "templates" / "x.md", "hidden")
    write(tmp_path / ".hidden.md", "hidden")
    write(tmp_path / "picture.png", "not a note")
    write(tmp_path / "app" / "node_modules" / "lib" / "README.md", "a dependency")
    notes = Vault(tmp_path).notes()
    assert [n.title for n in notes] == ["deep", "Home", "Projects"]
    deep, home, projects = notes
    assert deep.relpath == "sub/deep.md" and deep.folder == "sub"
    assert home.links == ["Projects"]
    assert home.modified == datetime.fromtimestamp(1790685222)
    assert projects.tags == ["project", "list"]
    assert projects.status == "waiting" and home.status == ""
    assert projects.since == date(2026, 10, 5) and home.since is None
    assert projects.body == "# Local\n[[Root]]\n"


def test_decisions_count_the_open_ones_in_before(tmp_path):
    write(tmp_path / "item.md", "# Item\n## Goal\n- [ ] Decide: not in Before\n## Before\n"
          "- [ ] Decide: one?\n- [x] Decided 2026-10-05: two (Pierre)\n  * [ ] Decide: three?\n"
          "- [ ] [palace 012](012.md) done: needed\n```\n- [ ] Decide: an example\n```\n"
          "### Sub\n- [ ] Decide: four?\n## Notes\n- [ ] Decide: not in Before\n")
    write(tmp_path / "plain.md", "- [ ] Decide: no Before section\n")
    item, plain = Vault(tmp_path).notes()
    assert item.decisions == 3 and plain.decisions == 0


def test_resolve_backlinks_and_activity(tmp_path):
    write(tmp_path / "Root.md", "[[Projects]]")
    write(tmp_path / "Projects.md", "[[root]]")
    write(tmp_path / "garden.md", "Listed in [[Projects]].")
    vault = Vault(tmp_path)
    notes = vault.notes()
    projects = vault.resolve("projects", notes)
    assert projects.title == "Projects"
    assert sorted(n.title for n in vault.backlinks(projects, notes)) == ["Root", "garden"]
    assert sum(vault.activity(notes).values()) == 3


def test_link_graph(tmp_path):
    write(tmp_path / "Root.md", "[[Projects]] and [[projects]] again, [[Someday]]")
    write(tmp_path / "Projects.md", "[[garden]] [[Root]]")
    write(tmp_path / "sub" / "garden.md", "---\ntitle: garden\n---\n[[Projects#List|back]]")
    write(tmp_path / "Loose.md", "nothing links here")
    vault = Vault(tmp_path)
    graph = vault.graph()
    root = vault.resolve("Root")
    projects, garden = vault.resolve("Projects"), vault.resolve("garden")
    # In order, each once, with a missing note kept.
    links = graph.links_from(graph.notes[[n.title for n in graph.notes].index("Root")])
    assert [(l.target, l.note.title if l.note else None) for l in links] == [("Projects", "Projects"), ("Someday", None)]
    assert sorted(n.title for n in graph.links_to(projects)) == ["Root", "garden"]
    assert [n.title for n in graph.links_to(garden)] == ["Projects"]
    assert [n.title for n in graph.unlinked(exclude=root)] == ["Loose"]


def test_create_never_overwrites(tmp_path):
    vault = Vault(tmp_path)
    first = vault.create("Ideas: new")
    second = vault.create("Ideas: new")
    assert first.path.name == "Ideas- new.md"
    assert second.path.name == "Ideas- new 2.md"
    assert first.path.read_text() == ""


def test_rename_moves_file_and_updates_frontmatter_title(tmp_path):
    write(tmp_path / "Untitled note.md", "---\ntitle: Untitled note\ntags: []\n---\nbody\n")
    vault = Vault(tmp_path)
    note = vault.notes()[0]
    renamed = vault.rename(note, "Local projects")
    assert renamed.path.name == "Local projects.md"
    assert not (tmp_path / "Untitled note.md").exists()
    assert renamed.title == "Local projects"
    assert renamed.body == "body\n"


def test_rename_plain_note(tmp_path):
    write(tmp_path / "a.md", "text")
    vault = Vault(tmp_path)
    renamed = vault.rename(vault.notes()[0], "b")
    assert renamed.path.name == "b.md" and renamed.title == "b"


def test_markdown_links_are_local_targets_outside_code():
    text = """See [guide](docs/guide.md#setup), [spaced](<my note.md>) and [pct](my%20note.md).
[web](https://example.com/a.md) [mail](mailto:a@b.c) [top](#intro) ![img](pic.png)
`[not](inline.md)` and a block:

```
[not](fenced.md) [[NotEither]]
```
[[Real]]
"""
    # Not the web, mail or same-page links, the image, or anything in code.
    assert markdown_links(text) == ["docs/guide.md", "my note.md", "my note.md"]
    assert wikilinks(text) == ["Real"]


def test_markdown_links_resolve_like_a_file_browser(tmp_path):
    write(tmp_path / "README.md", (
        "[[Notes]] then [guide](docs/guide.md), [docs](docs/), [again](./docs/guide.md),\n"
        "[code](src/main.py), [outside](../elsewhere.md), [later](plans/next.md), [root](/Notes.md)\n"
    ))
    write(tmp_path / "Notes.md", "---\ntitle: Notes\n---\n")
    write(tmp_path / "docs" / "guide.md", "[up](../README.md)")
    write(tmp_path / "docs" / "README.md", "the docs")
    write(tmp_path / "src" / "main.py", "print()")
    vault = Vault(tmp_path)
    graph = vault.graph()
    readme = vault.resolve("README")
    links = [(l.target, l.note.relpath if l.note else None, l.path) for l in graph.links_from(readme)]
    assert links == [
        ("Notes", "Notes.md", None),                      # [[Notes]] and later /Notes.md: once
        ("docs/guide.md", "docs/guide.md", "docs/guide.md"),
        ("docs/README.md", "docs/README.md", "docs/README.md"),  # a folder is its README
        ("plans/next.md", None, "plans/next.md"),         # no note yet, but a place for it
    ]
    guide = vault.resolve("docs/guide")
    assert [n.relpath for n in graph.links_to(guide)] == ["README.md"]
    assert [n.relpath for n in graph.links_to(readme)] == ["docs/guide.md"]


def test_folders_include_ones_without_notes(tmp_path):
    write(tmp_path / "with" / "README.md", "x")
    (tmp_path / "Without").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "node_modules").mkdir()
    write(tmp_path / "top.md", "x")
    assert Vault(tmp_path).folders() == ["with", "Without"]


def test_stamp_changes_with_notes_and_folders(tmp_path):
    vault = Vault(tmp_path)
    note = write(tmp_path / "a.md", "one")
    write(tmp_path / "node_modules" / "x.md", "skipped")
    stamp = vault.stamp()
    assert vault.stamp() == stamp
    (tmp_path / "picture.png").write_text("not a note")
    assert vault.stamp() == stamp
    for change in (lambda: note.write_text("two, longer"),
                   lambda: (tmp_path / "project").mkdir(),
                   lambda: write(tmp_path / "project" / "b.md", "new"),
                   lambda: note.unlink()):
        change()
        assert vault.stamp() != stamp
        stamp = vault.stamp()


def test_stamp_follows_folders_it_has_listed_before(tmp_path, monkeypatch):
    vault = Vault(tmp_path)
    vault._fresh_ns = 0  # folders made just now are kept too

    def age():
        # A folder's modification time comes from a clock that may tick
        # only every few milliseconds (ext4's), so a change made in the same
        # tick as the last stamp wouldn't move it: set it in the past first.
        for folder in [tmp_path, *tmp_path.rglob("*")]:
            if folder.is_dir() and not folder.is_symlink():
                os.utime(folder, ns=(10**18, 10**18))

    listed = []
    real_list = vault._list
    monkeypatch.setattr(vault, "_list", lambda folder, top: listed.append(folder) or real_list(folder, top))
    deep = tmp_path / "project" / "work"
    item = write(deep / "001-x.md", "one")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "project" / "linked").symlink_to(tmp_path / "elsewhere")
    stamp = vault.stamp()
    listed.clear()
    assert vault.stamp() == stamp and listed == []  # nothing changed: stats only
    saved = deep / ".001-x.md.tmp"
    for change in (lambda: write(deep / "002-y.md", "new"),
                   lambda: item.write_text("edited in place"),
                   lambda: (saved.write_text("saved over"), saved.replace(item)),  # as editors save
                   lambda: (deep / "002-y.md").rename(deep / "002-z.md"),
                   lambda: (tmp_path / "project").rename(tmp_path / "renamed"),
                   lambda: write(tmp_path / "elsewhere" / "far.md", "far")):
        age()
        stamp = vault.stamp()
        change()
        assert vault.stamp() != stamp
    assert sorted(n.relpath for n in vault.notes()) == [
        "elsewhere/far.md", "renamed/work/001-x.md", "renamed/work/002-z.md"]


def test_update_sets_frontmatter_fields_and_keeps_the_rest(tmp_path):
    (tmp_path / "item.md").write_text("---\nstatus: open  # pink\nsince: 2026-10-01\ncreated: 2026-10-01\n---\n# Item\n")
    (tmp_path / "plain.md").write_text("# Plain\n")
    vault = Vault(tmp_path)
    item = next(n for n in vault.notes() if n.relpath == "item.md")
    item = vault.update(item, {"status": "doing", "since": date(2026, 10, 5), "next": "a step: then more"})
    assert item.path.read_text() == (
        "---\nstatus: doing\nsince: 2026-10-05\ncreated: 2026-10-01\nnext: 'a step: then more'\n---\n# Item\n"
    )
    assert item.status == "doing" and item.read()[0]["next"] == "a step: then more"
    plain = next(n for n in vault.notes() if n.relpath == "plain.md")
    assert vault.update(plain, {"status": "open"}).path.read_text() == "---\nstatus: open\n---\n# Plain\n"
    assert not list(tmp_path.glob(".*"))


def test_a_file_of_another_suffix_loads_plain_its_text_never_fields_or_links(tmp_path):
    """A screen capture (hill-ops work/053) shows palace, frontmatter and
    links included: listed with its file name as title, it has no fields,
    links or decisions, and a note links to it by path."""
    shown = "---\ntitle: Shown\nstatus: doing\ntags: [x]\npinned: true\n---\n[[Elsewhere]] [b](b.md)\n## Before\n- [ ] Decide: x\n"
    write(tmp_path / "work" / "053" / "look-start.ans", shown)
    write(tmp_path / "work" / "053-x.md", "[the look](053/look-start.ans)\n")
    write(tmp_path / "b.md", "B\n")
    vault = Vault(tmp_path, suffixes=(".md", ".ans"))
    notes = {note.relpath: note for note in vault.notes()}
    look = notes["work/053/look-start.ans"]
    assert (look.title, look.tags, look.refs, look.status, look.pinned, look.decisions) == ("look-start", [], [], "", False, 0)
    assert look.body == shown
    assert notes["work/053-x.md"].refs == [("path", "work/053/look-start.ans")]
    assert vault.graph(list(notes.values())).links_to(look) == [notes["work/053-x.md"]]


def _aged(tmp_path):
    """Set every file and folder's modification time in the past, before a
    change: a folder's time comes from a clock that may tick only every few
    milliseconds, so a change in the same tick as the last read wouldn't
    move it (as in test_stamp_follows_folders_it_has_listed_before)."""
    for path in [tmp_path, *tmp_path.rglob("*")]:
        if not path.is_symlink():
            os.utime(path, ns=(10**18, 10**18))


def _keeping(tmp_path, monkeypatch, **options):
    """A vault that trusts sizes and times at once, as for files that have
    sat a while, and the texts it parses from here on (not another vault's)."""
    import mdvault
    vault = Vault(tmp_path, **options)
    vault._fresh_ns = 0
    parsed, counting, real = [], [], mdvault.parse
    monkeypatch.setattr(mdvault, "parse", lambda text: (parsed.append(text) if counting else None) or real(text))
    read = vault.notes

    def notes():
        counting.append(True)
        try:
            return read()
        finally:
            counting.clear()

    vault.notes = notes
    return vault, parsed


def test_notes_reads_again_only_the_notes_that_changed(tmp_path, monkeypatch):
    # hill work/181: palace re-read 3,500 notes, 4 seconds, at each change of one.
    a = write(tmp_path / "a.md", "---\nstatus: open\n---\nSee [[b]].")
    write(tmp_path / "b.md", "two")
    write(tmp_path / "project" / "c.md", "three")
    vault, parsed = _keeping(tmp_path, monkeypatch)
    _aged(tmp_path)
    first = vault.notes()
    assert len(parsed) == 3
    assert vault.notes() == first and len(parsed) == 3  # nothing changed: nothing read
    a.write_text("---\nstatus: done\n---\nSee [[b]] and [[c]].")
    notes = vault.notes()
    assert len(parsed) == 4
    assert {n.relpath: n.status for n in notes} == {"a.md": "done", "b.md": "", "project/c.md": ""}
    assert next(n for n in notes if n.relpath == "a.md").links == ["b", "c"]
    _aged(tmp_path)
    assert len(vault.notes()) == 3 and len(parsed) == 5  # a.md's time moved, so it is read: the rest are kept
    _aged(tmp_path)
    write(tmp_path / "project" / "d.md", "four")
    (tmp_path / "b.md").unlink()
    assert [n.relpath for n in vault.notes()] == ["a.md", "project/c.md", "project/d.md"] and len(parsed) == 6
    assert vault.notes() == Vault(tmp_path).notes() and len(parsed) == 6


def test_a_note_changed_in_the_last_seconds_is_read_again_whatever_its_size_and_time(tmp_path):
    # Two saves within a tick of the file system's clock leave the same time, and may leave the same size.
    note = write(tmp_path / "a.md", "---\nstatus: open\n---\n")
    vault = Vault(tmp_path)
    assert vault.notes()[0].status == "open"
    before = note.stat()
    note.write_text("---\nstatus: done\n---\n")
    os.utime(note, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert note.stat().st_size == before.st_size
    assert vault.notes()[0].status == "done"


def test_a_kept_notes_links_follow_the_folders_and_readmes_they_point_to(tmp_path, monkeypatch):
    # A link to a folder is a link to its README, so the same text links elsewhere once the folder has one.
    home = "[the project](project/) and [a file](project/plan.md)"
    write(tmp_path / "home.md", home)
    (tmp_path / "project").mkdir()
    vault, parsed = _keeping(tmp_path, monkeypatch)

    def refs():
        notes = vault.notes()
        assert notes == Vault(tmp_path).notes()  # what a vault that kept nothing reads
        _aged(tmp_path)  # before the next change
        return next(n for n in notes if n.relpath == "home.md").refs

    _aged(tmp_path)
    assert refs() == [("path", "project/plan.md")]
    write(tmp_path / "project" / "README.md", "the project")
    assert refs() == [("path", "project/README.md"), ("path", "project/plan.md")]
    (tmp_path / "project" / "README.md").rename(tmp_path / "project" / "index.md")
    assert refs() == [("path", "project/index.md"), ("path", "project/plan.md")]
    (tmp_path / "project" / "index.md").unlink()
    (tmp_path / "project").rmdir()
    assert refs() == [("path", "project/plan.md")]
    (tmp_path / "project").symlink_to(tmp_path)  # a link to a folder: not walked into, but a folder to a link
    write(tmp_path / "README.md", "the top")
    assert refs() == [("path", "project/README.md"), ("path", "project/plan.md")]
    # home.md itself was read once in all that; the README was, again, under its new name.
    assert parsed.count(home) == 1 and parsed.count("the project") == 2


def test_a_note_saved_again_under_its_name_leaves_the_kept_links_alone(tmp_path, monkeypatch):
    # hill work/181: a save through a temporary file and a rename moves the folder's time and no name in
    # it; every kept note's links were asked of the disk again for it, 70 ms of a reload at 3,500 notes.
    import mdvault
    write(tmp_path / "home.md", "[the project](project/) and [a file](project/plan.md)")
    plan = write(tmp_path / "project" / "plan.md", "one")
    vault, _parsed = _keeping(tmp_path, monkeypatch)
    asked, where = [], mdvault._where
    monkeypatch.setattr(mdvault, "_where", lambda root, full, *rest: asked.append(full) or where(root, full, *rest))
    _aged(tmp_path)
    vault.notes()
    _aged(tmp_path)
    asked.clear()
    saved = tmp_path / "project" / "plan.md.saving"
    saved.write_text("two")
    os.replace(saved, plan)
    notes = vault.notes()
    assert next(n for n in notes if n.relpath == "project/plan.md").body == "two"
    assert asked == []
    assert notes == Vault(tmp_path).notes()


def test_the_shape_moves_with_a_name_or_a_link_not_with_a_save(tmp_path, monkeypatch):
    # What palace keeps from paths (where each leads, links followed) holds while the shape does.
    write(tmp_path / "home.md", "[the project](project/)")
    write(tmp_path / "here" / "README.md", "here")
    write(tmp_path / "there" / "index.md", "there")
    (tmp_path / "project").symlink_to(tmp_path / "here")
    vault, _parsed = _keeping(tmp_path, monkeypatch)

    def read():
        notes = vault.notes()
        assert notes == Vault(tmp_path).notes()
        _aged(tmp_path)  # before the next change
        return vault.shape, next(n for n in notes if n.relpath == "home.md").refs

    _aged(tmp_path)
    shape, refs = read()
    assert refs == [("path", "project/README.md")]
    assert read() == (shape, refs)  # nothing changed
    (tmp_path / "home.md").write_text("[the project](project/) again")
    saved = tmp_path / "here" / "README.md.saving"
    saved.write_text("here, saved again")
    os.replace(saved, tmp_path / "here" / "README.md")
    assert read() == (shape, refs)  # two saves: every name is where it was
    (tmp_path / "project").unlink()
    (tmp_path / "project").symlink_to(tmp_path / "there")  # the same name, a link still, to another folder
    moved, refs = read()
    assert moved != shape and refs == [("path", "project/index.md")]
    write(tmp_path / "there" / "new.md", "a new note")
    assert read()[0] != moved


def test_kept_notes_match_a_fresh_read_through_changes_of_every_kind(tmp_path, monkeypatch):
    vault, _parsed = _keeping(tmp_path, monkeypatch, suffixes=(".md", ".ans"))

    def same():
        assert vault.notes() == Vault(tmp_path, suffixes=(".md", ".ans")).notes()
        _aged(tmp_path)  # before the next change

    write(tmp_path / "Home.md", "---\ntitle: Home\ntags: [x]\n---\n[[garden]] [work](garden/work/) [shot](garden/look.ans)")
    write(tmp_path / "garden" / "README.md", "---\nstatus: waiting\nsince: 2026-12-01\n---\n## Before\n- [ ] Decide: x\n")
    same()
    for change in (lambda: write(tmp_path / "garden" / "work" / "README.md", "items"),
                   lambda: write(tmp_path / "garden" / "look.ans", "\x1b[1mscreen"),
                   lambda: write(tmp_path / "garden" / "README.md", "---\nstatus: done\n---\n"),
                   lambda: (tmp_path / "garden" / "work" / "README.md").unlink(),
                   lambda: (tmp_path / "garden").rename(tmp_path / "orchard"),
                   lambda: (tmp_path / "garden").symlink_to(tmp_path / "orchard"),
                   lambda: write(tmp_path / "orchard" / "work" / "index.md", "items again"),
                   lambda: (tmp_path / "Home.md").unlink()):
        change()
        same()
