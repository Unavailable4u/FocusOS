# Changelog

Each entry matches one commit (`Fix NN`) of the patch series that followed the code audit
(`FocusOS_Code_Audit.md`).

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
