# mdvault

Read and change an Obsidian-style vault: a folder of Markdown notes with
optional YAML frontmatter, linked by `[[wikilinks]]` or ordinary Markdown
links. No UI and no index files; the folder is the source of truth, so the
same vault keeps working in Obsidian or a plain editor.

```python
from mdvault import Vault

vault = Vault("~/notes")
notes = vault.notes()                     # every Note, by title
vault.folders()                           # the top-level folders, with notes or not
projects = vault.resolve("Projects", notes)
projects.read()                           # (frontmatter, body), fresh from disk
vault.backlinks(projects, notes)          # notes that link to it
graph = vault.graph(notes)                # a LinkGraph: all links, resolved once
graph.links_from(projects)                # [Link(target, note or None, path)], in order
graph.links_to(projects)                  # notes linking to it
graph.unlinked(exclude=home)              # notes nothing links to
vault.activity(notes)                     # Counter: notes by the day they last changed
note = vault.create("New idea", "ideas")  # in ideas/; never overwrites a note
note = vault.rename(note, "Better name")  # renames the file, updates `title:`
note = vault.update(note, {"status": "done"})  # sets frontmatter fields, one line each
vault.stamp()                             # changes when notes or folders do
vault.shape                               # moves when a name or a link does, not when a note is saved
```

- **Notes:** `.md` files, unless `Vault` is given other `suffixes=`. A
  `Note` has its `path`, `relpath` (from the vault's top, with `/`),
  `folder`, `title`, `tags`, `refs` (its links in text order; `links` has
  just the `[[link]]` targets), `modified` time and `meta`, its whole
  frontmatter as it was read with the note; `note.body` reads it
  from disk. Only `.md` and `.markdown` files are read for frontmatter and
  links (`MARKDOWN`): a file listed under another suffix, such as a screen
  capture, loads plain, its file name as title, no fields or links, and
  all of it body; a note still links to it by path.
- **Titles:** a note's frontmatter `title:` if it has one, otherwise its file
  name.
- **Tags:** `tags:` in the frontmatter, as a list or comma-separated, with or
  without `#`; `pinned: true` sets `note.pinned`.
- **Status:** `status:` in the frontmatter, lowercased, sets `note.status`
  (`""` without one); work items use it, e.g. `status: waiting`. `since:`,
  the day the status last changed (`since: 2026-10-05`), sets
  `note.since`, a date (None without one, or if it isn't a date).
- **Decisions:** `note.decisions` counts the decisions waiting in the
  body's `## Before` section, its unticked `- [ ] Decide:` lines (0
  without any); a ticked `- [x] Decided …` line no longer counts.
- **Watching:** `stamp()` stats the notes rather than reading them: their
  paths, sizes and modification times, and the top-level folders. Poll it
  and read the notes again when it changes, to follow edits made outside
  your program. A `Vault` keeps each folder's listing and lists a folder
  again only once its modification time changes (a file added, removed
  or renamed in it), so after the first walk a stamp costs a stat per
  folder and per note, not a listing per folder.
- **Reading again:** a `Vault` keeps the notes it read, and `notes()`
  reads a note again only once its file's size or modification time
  changes (or while that time is within the last two seconds: two saves
  in one tick of the file system's clock leave the same time). So
  reading a vault again costs a stat per note and the notes that
  changed, not every note. Where a kept note's Markdown links point is
  looked up again, without reading the note, once the vault's `shape`
  moved, since a link to a folder points to its README. A kept note is
  the same object
  from one call to the next: don't change one in place. Not followed: a
  folder or README that comes or goes inside a hidden or skipped folder,
  or behind a link to a folder, which the walk doesn't enter; a link to
  it is looked up again at the next change the walk does see.
- **Shape:** `vault.shape` is a number that moves when the vault's layout
  does, as `stamp()` or `notes()` last found it: a folder came or went,
  or in one a name was added, removed or renamed, turned from a file into
  a folder, or a link was pointed elsewhere. A note saved again under its
  name leaves it, also when the save went through a temporary file and a
  rename, which moves the folder's time and no name. While it stays,
  every path in the vault leads where it did, links followed, so a
  program can keep what it worked out from paths.
- **Modified time:** a numeric `updated_at:` (Unix time), otherwise the
  file's modification time.
- **Links:** `[[Title]]` links resolve by title (or path). Ordinary links
  like `[guide](docs/guide.md)` count when they point to a note in the
  vault: relative or from the vault's top (`/Notes.md`), with `#anchors`,
  `%20` or `<...>` allowed; a link to a folder counts as a link to its
  README. Web links, images and links to other files don't count, nor do
  links inside code. A link to a note that doesn't exist yet is kept, with
  the note set to None.
- **Renaming** renames the file and updates a `title:` in the frontmatter,
  but leaves links to the note as they are, so they then point to a note
  that doesn't exist yet.
- **Updating** sets frontmatter fields: a field's line is replaced where
  the note has one, else the field is added at the end of the frontmatter
  (made if the note has none); the rest of the file stays as it was, so
  comments and the order of fields survive. Only a field's first line is
  replaced, so keep the fields you update on one line.
- **Skipped:** hidden files and folders, and dependency or build folders
  (`node_modules`, `target`, `venv`, … see `SKIP_DIRS`, or give `Vault` your
  own as `skip_dirs=`).
- **Helpers:** `parse(text)` splits a note into frontmatter and body;
  `set_fields(text, fields)` gives the text with those frontmatter fields
  set, as `update()` writes it; `wikilinks(text)` and
  `markdown_links(text)` give a text's links, in order, outside code; `safe_filename(title)` turns a title into a file
  name.
