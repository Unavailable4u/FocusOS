# FocusOS

A desktop productivity suite built with Python and [Flet](https://flet.dev): tasks, a Pomodoro timer,
an expense tracker, a code-capable journal, and a dashboard that ties them together. Everything is stored
locally in a SQLite database; there is no account and no network access.

## Features

- **Dashboard**: focus time, streaks, badges, task and spending summaries, and charts by day, week and month.
- **Pomodoro**: wall-clock timer with focus and break sprints, per-task time logging, a distraction log
  (press D), session history with your notes, and optional ambient sound.
- **Tasks**: Eisenhower matrix (four quadrants) with due dates, repeating tasks, a Today view, undo after
  deleting, and a "Focus on this" shortcut.
- **Expenses**: categories, monthly and per-category budgets with alerts at 80% and 100%, filters by period
  and category, trend and pie charts, undo after deleting.
- **Journal**: block-based entries (text, Markdown, code, attachments) with templates, categories, moods,
  search, an "On this day" look-back, and a code runner for Python, Bash and other languages.
- **Command palette** (Ctrl+K): jump anywhere and search everything you have written.
- **Settings**: glass themes and wallpapers, goals and budget, currency, notifications, backup and restore
  (JSON, database or a .zip that includes journal files), a week/month review export, example data.

## Requirements

- Python 3.10 or newer
- Windows, macOS or Linux

## Setup

```bash
git clone https://github.com/Unavailable4u/FocusOS.git
cd FocusOS
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

## Where your data lives

FocusOS never writes its data into the project folder. It uses a per-user folder:

| System  | Location                                    |
| ------- | ------------------------------------------- |
| Windows | `%APPDATA%\FocusOS`                         |
| macOS   | `~/Library/Application Support/FocusOS`    |
| Linux   | `$XDG_DATA_HOME/focusos` (default `~/.local/share/focusos`) |

Set `FOCUSOS_DATA_DIR` to use another folder (a portable install, or a scratch profile for testing).

The folder holds `focusos.db`, daily snapshots in `backups/` (the last 14 days are kept), journal attachments
and saved code output, and `logs/focusos.log`. Settings > Backup & Restore can export all of it as one .zip.

## Logging

Messages go to the console and to `logs/focusos.log` in the data folder (1 MB per file, 3 files kept).
Set `FOCUSOS_LOG_LEVEL=DEBUG` for more detail, for example when reporting a bug:

```bash
FOCUSOS_LOG_LEVEL=DEBUG python main.py          # Windows (PowerShell): $env:FOCUSOS_LOG_LEVEL="DEBUG"
```

## Development

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

The same two commands run on every push and pull request (see `.github/workflows/ci.yml`).

`requirements.txt` lists only what the app needs at run time. `win10toast` (Windows notifications) is installed
on Windows only.

## Distribution

To build a standalone Windows app:

```bash
pip install flet-cli==0.85.3
flet build windows
```

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

See [LICENSE](LICENSE).
