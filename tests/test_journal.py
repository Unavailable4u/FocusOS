"""
Patch 06: journal.

* C8   - an entry with an attachment block can be edited (was a TypeError).
* Code runner: never blocks the app, can be stopped (children included),
  runs the user's code unmodified, caps its output, finds its interpreters
  without relying on paths from the author's PC.
* Attachments are copied into the journal and cleaned up with their entry.
* Leaving the editor by any route except Back saves the entry.
"""
import ast
import asyncio
import os
import pathlib
import shutil
import sys
import threading
import time

import pytest

ft = pytest.importorskip("flet")

import data_manager as dm  # noqa: E402
from modules.journal import attachments, autosave  # noqa: E402
from modules.journal.data import add_block_to_entry, build_new_entry, delete_entry, save_entry  # noqa: E402
from modules.journal.ui_editor import code_runner as cr  # noqa: E402
from modules.journal.ui_editor.code_runner import CodeRun  # noqa: E402

from test_flet_ui import _click, _find, _label, _open_dialogs, _walk, run_ui  # noqa: E402,F401,F811

ROOT = pathlib.Path(__file__).resolve().parent.parent
HAS_BASH = shutil.which("bash") is not None


@pytest.fixture(autouse=True)
def _clean_journal_state():
    from modules.journal.ui_editor import edit_code

    autosave._flush = None
    edit_code._running.clear()
    yield
    cr.stop_all()
    autosave._flush = None
    edit_code._running.clear()


def _in_thread(run):
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("result", run.run_blocking()))
    thread.start()
    return thread, box


def _alive(pid):
    """Linux: is the process still running (a zombie counts as gone)?"""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


# ── runner: what is run, and what comes back ─────────────────────────────────

def test_python_code_runs_unmodified():
    code = "from __future__ import annotations\nprint('ok', __name__)\n"
    result = CodeRun(code, "python").run_blocking()
    assert (result.status, result.output) == ("ok", "ok __main__")


def test_the_letters_plt_are_not_special():
    # Old runner: any "plt" substring made it inject matplotlib code.
    result = CodeRun("plt = 3\nprint('fine', plt)", "python").run_blocking()
    assert result.output == "fine 3" and not result.has_plot


def test_quotes_and_unicode_survive():
    result = CodeRun("print(\"it's ✓\")", "python").run_blocking()
    assert result.output == "it's ✓"


def test_errors_show_only_the_users_traceback():
    result = CodeRun("print('a')\nraise ValueError('boom')", "python").run_blocking()
    assert result.status == "error"
    assert "ValueError: boom" in result.output and "line 2" in result.output
    assert "runpy" not in result.output and "<string>" not in result.output


def test_stdout_and_stderr_keep_their_order():
    code = "import sys\nprint('one', flush=True)\nprint('two', file=sys.stderr, flush=True)\nprint('three')"
    assert CodeRun(code, "python").run_blocking().output.split() == ["one", "two", "three"]


def test_input_does_not_hang():
    result = CodeRun("input('name? ')", "python").run_blocking()
    assert "EOFError" in result.output


def test_matplotlib_figure_is_captured_and_cleaned_up():
    pytest.importorskip("matplotlib")
    result = CodeRun("import matplotlib.pyplot as plt\nplt.plot([1, 2])\nprint('drawn')", "python").run_blocking()
    assert result.output == "drawn" and result.has_plot
    workdir = result.workdir
    result.cleanup()
    assert not os.path.exists(workdir)


def test_importing_matplotlib_without_a_figure_gives_no_plot():
    pytest.importorskip("matplotlib")
    result = CodeRun("import matplotlib\nprint('x')", "python").run_blocking()
    assert not result.has_plot and result.workdir == ""


def test_unknown_language_says_so():
    result = CodeRun("x", "cobol").run_blocking()
    assert result.status == "error" and "cobol" in result.output


# ── runner: stop, timeout, flood ─────────────────────────────────────────────

def test_stop_ends_a_run_quickly_and_keeps_partial_output():
    run = CodeRun("import time\nprint('started', flush=True)\ntime.sleep(60)", "python")
    thread, box = _in_thread(run)
    time.sleep(0.7)
    began = time.monotonic()
    run.stop()
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - began < 5
    assert box["result"].status == "stopped"
    assert "started" in box["result"].output and "Stopped" in box["result"].output


def test_stop_before_the_run_starts_still_stops():
    run = CodeRun("print('never')", "python")
    run.stop()
    result = run.run_blocking()
    assert result.status == "stopped" and "never" not in result.output


@pytest.mark.skipif(not (HAS_BASH and sys.platform.startswith("linux")), reason="needs bash and /proc")
def test_stop_kills_everything_the_script_started():
    run = CodeRun("sleep 120 &\necho $!\nsleep 120\n", "bash")
    thread, box = _in_thread(run)
    time.sleep(1.0)
    run.stop()
    thread.join(10)
    child = int(box["result"].output.split()[0])
    time.sleep(0.3)
    assert not _alive(child), "the background child survived Stop"


def test_timeout_is_reported():
    result = CodeRun("import time; time.sleep(30)", "python", timeout=1).run_blocking()
    assert result.status == "timeout" and "Timed out" in result.output


def test_runaway_output_is_capped_and_killed():
    began = time.monotonic()
    result = CodeRun("while True: print('x' * 200)", "python", timeout=25).run_blocking()
    assert time.monotonic() - began < 20
    assert len(result.output) < cr.MAX_OUTPUT_CHARS + 500
    assert "truncated" in result.output and "too much output" in result.output


@pytest.mark.skipif(not HAS_BASH, reason="needs bash")
def test_bash_gets_unix_line_endings():
    # Windows-style line breaks make bash read "echo hi\r" - not a command.
    result = CodeRun("echo one\r\necho two\r\n", "bash").run_blocking()
    assert result.output.split() == ["one", "two"]


def test_bash_without_bash_gives_a_message_not_a_shell(monkeypatch):
    monkeypatch.setattr(cr, "find_bash", lambda: None)
    result = CodeRun("echo hi", "bash").run_blocking()
    assert result.status == "error" and "No bash was found" in result.output


# ── runner: settings are per user and portable ───────────────────────────────

def test_settings_live_in_the_data_folder():
    cr.set_python_path(sys.executable)
    cr.set_custom_runners({"JS": sys.executable})
    path = pathlib.Path(dm.get_data_dir()) / "code_settings.json"
    assert path.is_file()
    assert cr.get_custom_runners() == {"js": sys.executable}


def test_a_path_from_another_pc_is_ignored_not_used():
    cr.set_python_path(r"D:\python\python.exe")
    cr.set_custom_runners({"bash": r"D:\Git\bin\bash.exe"})
    assert cr.get_python_path() == cr.default_python()
    assert cr.find_bash() != r"D:\Git\bin\bash.exe"
    assert CodeRun("print('still runs')", "python").run_blocking().output == "still runs"
    # ...and the saved value is kept, so a drive that is plugged in later works.
    assert cr.get_configured_python_path() == r"D:\python\python.exe"


def test_old_source_folder_file_only_seeds_paths_that_exist(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.json"
    legacy.write_text(
        '{"python_path": %s, "custom_runners": {"bash": "D:\\\\Git\\\\bin\\\\bash.exe", "node": %s}}'
        % (repr(sys.executable).replace("'", '"').replace("\\", "\\\\"),
           repr(sys.executable).replace("'", '"').replace("\\", "\\\\")),
        encoding="utf-8",
    )
    monkeypatch.setattr(cr, "_legacy_settings_path", lambda: str(legacy))
    settings = cr._read_settings()
    assert settings["python_path"] == sys.executable
    assert settings["custom_runners"] == {"node": sys.executable}


def test_a_damaged_settings_file_means_defaults():
    pathlib.Path(dm.get_data_dir()).mkdir(parents=True, exist_ok=True)
    (pathlib.Path(dm.get_data_dir()) / "code_settings.json").write_text("{nope", encoding="utf-8")
    assert cr.get_python_path() == cr.default_python()
    assert cr.get_custom_runners() == {}


# ── attachments ──────────────────────────────────────────────────────────────

def _file(tmp_path, name="photo.png", data=b"abc"):
    path = tmp_path / "outside" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return str(path)


def test_attachment_is_copied_and_keeps_its_name(tmp_path):
    src = _file(tmp_path)
    stored = attachments.copy_into_journal(src, "entry-1")
    assert stored != src and os.path.basename(stored) == "photo.png"
    assert attachments.is_managed(stored) and open(stored, "rb").read() == b"abc"
    assert os.path.exists(src), "the original must stay where it was"


def test_two_files_with_one_name_do_not_collide(tmp_path):
    a = attachments.copy_into_journal(_file(tmp_path, data=b"A"), "e")
    b = attachments.copy_into_journal(_file(tmp_path, data=b"B"), "e")
    assert a != b and open(a, "rb").read() == b"A" and open(b, "rb").read() == b"B"


def test_picking_a_file_already_in_the_journal_does_not_copy_it_again(tmp_path):
    stored = attachments.copy_into_journal(_file(tmp_path), "e")
    assert attachments.copy_into_journal(stored, "e") == stored


def test_missing_source_raises_so_the_caller_can_link_instead(tmp_path):
    with pytest.raises(OSError):
        attachments.copy_into_journal(str(tmp_path / "gone.bin"), "e")


def test_odd_entry_ids_cannot_escape_the_folder(tmp_path):
    stored = attachments.copy_into_journal(_file(tmp_path), "../../evil")
    assert attachments.is_managed(stored)


def test_prune_removes_only_unused_copies_and_never_outside_files(tmp_path):
    outside = _file(tmp_path, "linked.txt")
    kept = attachments.copy_into_journal(_file(tmp_path, "keep.txt"), "e")
    dropped = attachments.copy_into_journal(_file(tmp_path, "drop.txt"), "e")
    entry = {"id": "e", "blocks": [
        {"id": "1", "type": "attachment", "content": kept},
        {"id": "2", "type": "attachment", "content": outside},     # an old-style link
    ]}
    assert attachments.prune_unreferenced(entry) == 1
    assert os.path.exists(kept) and not os.path.exists(dropped) and os.path.exists(outside)


def test_remove_file_refuses_files_it_did_not_create(tmp_path):
    outside = _file(tmp_path)
    attachments._remove_file(outside)
    assert os.path.exists(outside)


def test_deleting_an_entry_deletes_its_copies(tmp_path):
    entry = build_new_entry()
    stored = attachments.copy_into_journal(_file(tmp_path), entry["id"])
    add_block_to_entry(entry, "attachment", stored)
    save_entry(entry)
    assert os.path.exists(stored)
    assert delete_entry(entry["id"]) is True
    assert not os.path.exists(stored)


# ── editor UI ────────────────────────────────────────────────────────────────

def _editor(page, entry, edit=True, on_back=lambda: None):
    from modules.journal.ui_editor import build_editor_page

    view = build_editor_page(page=page, entry=entry, initial_edit_mode=edit, on_back=on_back)
    page.add(view)
    return view


def _entry_with(kind, content="", **meta):
    entry = build_new_entry()
    add_block_to_entry(entry, kind, content, meta=meta or None)
    return entry


def _button(view, label):
    (button,) = [n for n in _walk(view) if _label(n) == label]
    return button


def test_c8_entry_with_attachment_can_be_edited(run_ui, tmp_path):
    entry = _entry_with("attachment", _file(tmp_path, "notes.txt"))

    async def scenario(session, page):
        view = _editor(page, entry)                 # used to raise TypeError
        await asyncio.sleep(0.05)
        assert _button(view, "Choose File")
        assert "notes.txt" in [n.value for n in _walk(view) if isinstance(n, ft.Text)]

    run_ui(scenario)


def test_choosing_a_file_copies_it_and_saving_cleans_up_the_old_copy(run_ui, tmp_path, monkeypatch):
    from modules.journal.ui_editor import page as editor_page

    first, second = _file(tmp_path, "one.txt", b"1"), _file(tmp_path, "two.txt", b"2")
    picks = [first, second]
    monkeypatch.setattr(editor_page, "pick_open_file",
                        lambda page, on_result, allowed_extensions=None: on_result(picks.pop(0)))
    entry = _entry_with("attachment")

    async def scenario(session, page):
        view = _editor(page, entry)
        await _click(session, _button(view, "Choose File"))
        await asyncio.sleep(0.2)
        stored_one = next(b["content"] for b in entry["blocks"] if b["type"] == "attachment")
        assert attachments.is_managed(stored_one) and os.path.basename(stored_one) == "one.txt"
        assert os.path.exists(first)

        await _click(session, _button(view, "Save"))
        assert dm.load_data()["journal"][0]["blocks"][-1]["content"] == stored_one

        await _click(session, _button(view, "Choose File"))        # replace it
        await asyncio.sleep(0.2)
        stored_two = next(b["content"] for b in entry["blocks"] if b["type"] == "attachment")
        assert os.path.basename(stored_two) == "two.txt"
        assert os.path.exists(stored_one), "kept until the entry is saved"
        await _click(session, _button(view, "Save"))
        assert not os.path.exists(stored_one) and os.path.exists(stored_two)
        assert os.path.exists(first) and os.path.exists(second)

    run_ui(scenario)


def test_an_unreadable_file_falls_back_to_a_link_with_a_warning(run_ui, tmp_path, monkeypatch):
    from modules.journal.ui_editor import page as editor_page

    missing = str(tmp_path / "vanished.bin")
    monkeypatch.setattr(editor_page, "pick_open_file",
                        lambda page, on_result, allowed_extensions=None: on_result(missing))
    entry = _entry_with("attachment")

    async def scenario(session, page):
        view = _editor(page, entry)
        await _click(session, _button(view, "Choose File"))
        await asyncio.sleep(0.2)
        assert next(b["content"] for b in entry["blocks"] if b["type"] == "attachment") == missing
        assert any(isinstance(d, ft.SnackBar) for d in _open_dialogs(page))

    run_ui(scenario)


# ── editor UI: Run / Stop ────────────────────────────────────────────────────

async def _wait_for(predicate, seconds=8.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return False


def test_run_does_not_freeze_the_app_and_stop_ends_it(run_ui):
    entry = _entry_with("code", "import time\nprint('working', flush=True)\ntime.sleep(60)", language="python")

    async def scenario(session, page):
        view = _editor(page, entry)
        run = _button(view, "▶ Run")

        ticks = []

        async def heartbeat():                       # stands in for the Pomodoro timer
            while True:
                ticks.append(time.monotonic())
                await asyncio.sleep(0.02)

        beat = asyncio.ensure_future(heartbeat())
        began = time.monotonic()
        await _click(session, run)
        assert time.monotonic() - began < 1.0, "the click handler waited for the program"
        assert run.content == "■ Stop"

        await asyncio.sleep(0.8)
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        assert len(ticks) > 15 and max(gaps) < 0.5, "the event loop stalled while code ran"

        await _click(session, run)                   # Stop
        assert await _wait_for(lambda: run.content == "▶ Run")
        beat.cancel()

        texts = [n.value for n in _walk(view) if isinstance(n, ft.Text)]
        assert any("Stopped" in t for t in texts if t)
        assert not any(isinstance(n, ft.ProgressRing) and n.visible for n in _walk(view))

    run_ui(scenario)


def test_rebuilding_the_editor_mid_run_reattaches_to_the_same_run(run_ui):
    entry = _entry_with("code", "import time\ntime.sleep(60)", language="python")

    async def scenario(session, page):
        view = _editor(page, entry)
        await _click(session, _button(view, "▶ Run"))

        (outline,) = [n for n in _walk(view) if isinstance(n, ft.IconButton) and n.tooltip == "Toggle outline"]
        await _click(session, outline)               # any rebuild of the blocks
        run = _button(view, "■ Stop")                # a fresh button, still showing Stop

        from modules.journal.ui_editor import edit_code
        assert len(edit_code._running) == 1

        await _click(session, run)
        assert await _wait_for(lambda: not edit_code._running)
        assert await _wait_for(lambda: run.content == "▶ Run")

    run_ui(scenario)


def test_controls_inside_blocks_stay_editable_after_a_rebuild(run_ui):
    """
    Flet 0.85 freezes controls under a key that matches one from the previous
    build.  The block wrappers are keyed, so after any rebuild (outline toggle,
    add / move / collapse a block) the language dropdown and Run button raised
    "Frozen controls cannot be updated".
    """
    from types import SimpleNamespace

    entry = _entry_with("code", "print(1)", language="python")

    async def scenario(session, page):
        view = _editor(page, entry)
        for _ in range(3):
            outline = next(n for n in _walk(view) if isinstance(n, ft.IconButton) and n.tooltip == "Toggle outline")
            await _click(session, outline)

        (dropdown,) = [n for n in _walk(view) if isinstance(n, ft.Dropdown)
                       and any(o.key == "python" or o.text == "python" for o in n.options)]
        run = _button(view, "▶ Run")
        dropdown.value = "javascript"
        dropdown.on_select(SimpleNamespace(control=dropdown))        # used to raise
        assert run.visible is False
        dropdown.value = "python"
        dropdown.on_select(SimpleNamespace(control=dropdown))
        assert run.visible is True

    run_ui(scenario)


def test_finished_output_is_saved_for_the_next_visit(run_ui):
    from modules.journal.ui_editor.code_output_store import load_saved_output

    entry = _entry_with("code", "print('hello journal')", language="python")
    bid = entry["blocks"][-1]["id"]

    async def scenario(session, page):
        view = _editor(page, entry)
        run = _button(view, "▶ Run")
        await _click(session, run)
        assert await _wait_for(lambda: load_saved_output(bid) is not None)
        assert load_saved_output(bid)["output"] == "hello journal"
        assert await _wait_for(lambda: "hello journal" in [n.value for n in _walk(view) if isinstance(n, ft.Text)])

    run_ui(scenario)


# ── editor UI: settings dialog ───────────────────────────────────────────────

def test_changing_the_bash_path_in_the_dialog_is_saved(run_ui):
    from modules.journal.ui_editor.utils import _open_python_path_dialog

    cr.set_custom_runners({"bash": r"D:\Git\bin\bash.exe", "ruby": sys.executable})

    async def scenario(session, page):
        _open_python_path_dialog(page, lambda: None, "bash")
        path_field = next(n for d in _open_dialogs(page) for n in _walk(d) if isinstance(n, ft.TextField))

        path_field.value = "/definitely/not/a/file"
        await _click(session, _find(_open_dialogs(page), lambda n: _label(n) == "Save")[0])
        assert path_field.error, "a path that does not exist must be refused"
        assert cr.get_custom_runners()["bash"] == r"D:\Git\bin\bash.exe"

        path_field.value = sys.executable
        await _click(session, _find(_open_dialogs(page), lambda n: _label(n) == "Save")[0])
        # Before: the stale list in the second box overwrote this with the old path.
        assert cr.get_custom_runners() == {"bash": sys.executable, "ruby": sys.executable}

    run_ui(scenario)


# ── autosave ─────────────────────────────────────────────────────────────────

def _body_field(view):
    (field,) = [n for n in _walk(view) if isinstance(n, ft.TextField) and n.min_lines == 3]
    return field


def test_leaving_by_any_route_saves_the_entry(run_ui):
    entry = build_new_entry()

    async def scenario(session, page):
        view = _editor(page, entry)
        field = _body_field(view)
        field.value = "written, then I clicked another tab"
        await session.dispatch_event(field._i, "change", field.value)
        assert dm.load_data()["journal"] == [], "nothing is written while typing"

        assert autosave.flush_unsaved() is True      # what main._leave_page does
        saved = dm.load_data()["journal"]
        assert len(saved) == 1 and saved[0]["blocks"][0]["content"] == field.value
        assert autosave.flush_unsaved() is False     # nothing left to save

    run_ui(scenario)


def test_an_untouched_new_entry_is_not_saved(run_ui):
    async def scenario(session, page):
        _editor(page, build_new_entry())
        assert autosave.flush_unsaved() is False
        assert dm.load_data()["journal"] == []

    run_ui(scenario)


def test_back_saves_and_unregisters(run_ui):
    entry = build_new_entry()
    went_back = []

    async def scenario(session, page):
        view = _editor(page, entry, on_back=lambda: went_back.append(True))
        field = _body_field(view)
        field.value = "typed"
        await session.dispatch_event(field._i, "change", "typed")
        (back,) = [n for n in _walk(view) if isinstance(n, ft.IconButton) and n.tooltip == "Back to journal list"]
        await _click(session, back)
        assert went_back and dm.load_data()["journal"][0]["blocks"][0]["content"] == "typed"
        assert autosave._flush is None

    run_ui(scenario)


def test_a_failing_save_never_breaks_navigation(monkeypatch):
    def boom():
        raise OSError("disk full")

    autosave.register(boom)
    assert autosave.flush_unsaved() is False         # logged, not raised


def test_main_flushes_the_journal_before_leaving_a_page():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    (leave,) = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_leave_page"]
    called = {c.func.id for c in ast.walk(leave) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    assert "flush_journal" in called


# ── static guards ────────────────────────────────────────────────────────────

JOURNAL_SOURCES = sorted((ROOT / "modules" / "journal").rglob("*.py"))


def test_no_shell_true_and_no_mktemp_in_the_journal():
    bad = []
    for path in JOURNAL_SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                bad.append(f"{path.name}:{node.value.lineno} shell=")
            if isinstance(node, ast.Attribute) and node.attr == "mktemp":
                bad.append(f"{path.name}:{node.lineno} mktemp")
    assert not bad, bad


def test_the_ui_never_runs_subprocesses_directly():
    """subprocess.run/call on the UI thread is what froze the app."""
    bad = []
    for path in JOURNAL_SOURCES:
        if path.name == "code_runner.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"run", "call", "check_output", "check_call"}
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"):
                bad.append(f"{path.name}:{node.lineno}")
    assert not bad, bad
