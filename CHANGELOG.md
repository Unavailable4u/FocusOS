# Changelog

Each entry matches one commit (`Fix NN`) of the patch series that followed the code audit
(`FocusOS_Code_Audit.md`).

## Upgrades 12-14 - features and polish

Not a fix from the audit: the "Improvements and new features" part of it, plus leftovers.

**New**

- **Command palette** (Ctrl+K, or type in the sidebar search and press Enter): jump to a page, start the timer,
  log a distraction, or search tasks, expenses, journal entries and Pomodoro notes in one place.
- **Undo** after deleting a task or an expense (a toast with an Undo button).
- **Recurring tasks** (daily, weekly, monthly): finishing one creates the next copy, once, and never already
  overdue. Tasks can now be edited by id (`update_task`) and a **Today** view shows what is overdue, due today
  or already in progress.
- **Budget alerts**: a monthly budget in Settings; a toast and a notification when an expense takes the total
  or a category past 80% and past 100%.
- **Pomodoro**: a distraction log (the D key or a button; stored with the sprint) and a **Session history**
  window that finally shows the notes written after each sprint.
- **Journal**: templates (daily reflection, gratitude, weekly review) from the arrow next to New Entry,
  an "On this day" card, and real Markdown (headings, lists, quotes, tables) when a text block uses it.
- **Export everything (.zip)**: your data plus journal attachments and saved code output; Restore accepts the
  zip (unsafe paths in a zip are ignored, attachment paths are pointed at this computer).
- **Review export**: a written week or month (focus, finished tasks, spending, journal) as a Markdown file.
- **Example data**: load a small profile to see the app filled in; removing it never touches your own records.

**Polish**

- "Desktop notifications" and "Sound alerts" now work, on Windows, macOS and Linux, and are used by the
  Pomodoro timer, the overdue reminder (once a day at launch) and budget alerts. A test button is in Settings.
- "Compact task list" and "Show daily quote" now do something. The "more settings coming" placeholder is gone.
- Money keeps its cents everywhere it is shown (12.75 was shown as 12) and uses thousands separators.
- A blank or whitespace-only task title shows an error instead of being saved. The daily goal and the budget
  are validated instead of accepting 0, negatives or text.
- One notifications module replaces two copies of the Windows-only code; the recovery-notice poll logs
  instead of printing.

## Fix 11 - repo hygiene

- `requirements.txt` is UTF-8 and lists only what the app imports (Flet packages, plus `win10toast` on Windows).
  Development tools moved to `requirements-dev.txt`.
- Generated and personal files are no longer tracked: saved code output, the test plot, `code_settings.json`
  and `journal_categories.json`. Code output and journal categories now live in the per-user data folder;
  files found in the old places are moved there on first use.
- `logging` replaces `print()` and the silent `except Exception: pass` blocks. Logs are written to
  `<data folder>/logs/focusos.log`; `FOCUSOS_LOG_LEVEL` sets the level.
- Added `pyproject.toml` (ruff and pytest settings), a GitHub Actions workflow that runs ruff and pytest on
  Linux and Windows, and a README that matches the app.
- Removed unused imports and two unused variables.

## Fix 10 - SQLite storage

`focusos.db` with verified JSON migration, incremental saves, online snapshots, JSON/DB export and restore.

## Fix 09 - performance

In-memory data cache, one-write badge unlocks, per-task focus index, kept-alive Dashboard, Tasks and Expenses pages.

## Fix 08 - dashboard correctness

One streak rule, Budget Hero on finished months, per-period task stats, calendar weeks and months.

## Fix 07 - theme and colour

Saved theme applied on start, live repaint, stable colours, design tokens.

## Fix 06 - journal

Attachment crash, async code runner with Stop, autosave on leave, portable runner settings, copied attachments.

## Fix 05 - dates and overlays

Timezone-safe date picker, no overlay leaks, alpha-first colours.

## Fix 04 - Pomodoro rewrite

Wall-clock timer, session logging, spacebar guard.

## Fix 03 - Flet 0.85 compatibility

Dialogs, dropdowns, buttons, audio, clipboard, pickers.

## Fix 02 - data integrity

Stable ids, single focus logging, safe category delete.

## Fix 01 - safe storage

Atomic saves, auto-recovery, daily backups.
