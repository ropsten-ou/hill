# Usability questions

The questions palace's usability audit asks of what changed on its
screens (work item 082). What it does with the answers, and how it
grades them, is in [usability-principles.md](usability-principles.md).

## The principles

### Munzner: marks and channels

From Tamara Munzner, *Visualization Analysis and Design* (2014), ch. 5.

- **M1 Channel fits the data.** Is a category shown by hue or shape, and
  an order (status, age, count) by position, lightness or a sequence the
  eye reads as ordered? A rainbow for an order is only read as one when
  its order is taught and kept.
- **M2 Few hues.** Are the hues on one screen few enough to tell apart
  at a glance (about seven at most), and does each mean one thing
  everywhere it shows?
- **M3 Never colour alone.** Does what a colour says also show some
  other way (a glyph, a word, a position), for a theme, a terminal or an
  eye where the colours don't come through?
- **M4 Most important, most effective.** Does what you look for most
  get the strongest channel (position, the left column, the brightest
  mark), and what matters least the weakest?

### Shneiderman: overview, zoom, details

From Ben Shneiderman, "The eyes have it" (1996), and *Designing the User
Interface*, the eight golden rules.

- **S1 Overview first.** Does the first screen show the whole, so you
  see where things are before you go into one?
- **S2 Zoom and filter.** Can you narrow to what matters (a project, the
  open items) in one step, and widen back in one step?
- **S3 Details on demand.** Are details there when you ask for them (the
  preview, a key's help), and out of the way when you don't?
- **S4 Consistency.** Does the same key, word, colour or mark do or mean
  the same in every pane? (golden rule 1)
- **S5 Shortcuts for frequent use.** Is what you do most a key or a
  click away, rather than a trip through the panel? (rule 2)
- **S6 Easy reversal.** Can each action be undone, or is it asked about
  first when it can't? (rules 5 and 6)
- **S7 Reduce short-term memory load.** Does the screen show what you'd
  otherwise have to remember: the keys, the filter on, the folder you're
  in? (rule 8)

### Nielsen: the ten heuristics

From Jakob Nielsen, "10 usability heuristics for user interface design"
(1994, revised 2020).

- **N1 Visibility of system status.** Does the screen say what palace is
  doing (a sync, a session running, a filter on) while it does it?
- **N2 Match with the real world.** Are words the user's, not the code's
  (a status, not a field name)?
- **N3 User control and freedom.** Is there a clear way out of every
  mode, panel and question (Esc)?
- **N4 Consistency and standards.** Do keys follow micro's, the
  terminal's and palace's own conventions?
- **N5 Error prevention.** Is a mistake made hard to make, rather than
  reported after?
- **N6 Recognition rather than recall.** Are the choices on screen (the
  key line, the settings' lists) rather than to be remembered?
- **N7 Flexibility and efficiency.** Do frequent actions have a fast
  path, without hiding the slow, visible one?
- **N8 Aesthetic and minimalist design.** Does every mark on the line
  earn its place, or does it crowd out the one you need?
- **N9 Help with errors.** Does a problem say what went wrong, in plain
  words, and what to do?
- **N10 Help and documentation.** Is the help findable from where you
  are, and does it say the same as the README?

### Norman: signifiers, feedback, mappings

From Don Norman, *The Design of Everyday Things* (revised 2013).

- **D1 Signifiers.** Does something on screen show what can be done
  (a key on the key line, a border that can be dragged)?
- **D2 Feedback.** Does every key or click show a result at once, even
  when the work takes longer?
- **D3 Mapping.** Does the layout of the controls follow the layout of
  what they act on (the key line under its pane, ←→ for left and right)?
- **D4 A mark's click.** Does a mark that names a state you'd act on (a
  parked session, a wait that's over, a job that died) do that when
  clicked, or how many steps away is it? Asked of every mark in the
  table of [usability-marks.md](usability-marks.md), whether or not
  anyone clicks it: a mark nobody clicks never shows in the logs.

### Raskin: modes and habits

From Jef Raskin, *The Humane Interface* (2000).

- **R1 Modes.** When a key does something else in another mode (search,
  zoom, a question), is the mode plain to see while it lasts?
- **R2 Habituation.** Does a habit, such as a key pressed without
  looking, still do the safe thing after the change?

### WCAG: contrast

From WCAG 2.2, success criteria 1.4.3 and 1.4.11, measured on the
colours the SVG screens carry, in each theme.

- **W1 Text contrast.** Does text reach 4.5:1 against its background
  (3:1 for dimmed text that is meant to recede, and say so)?
- **W2 Marks contrast.** Does a mark that carries meaning (a status dot,
  the focus) reach 3:1 against what's around it?

### palace's own

From [DESIGN.md](../DESIGN.md#principles) and the README.

- **P1 Keys where they act.** Is each key on the line of the pane it
  acts in, and the whole app's keys on hill-ops's strip?
- **P2 Settings like a game's options.** Does every setting step
  through a fixed list, with nothing to type?
- **P3 The UI does what the README says.** Does the screen match the
  README's description of it, word for word where the README quotes it?
