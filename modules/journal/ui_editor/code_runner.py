"""
modules/journal/ui_editor/code_runner.py
----------------------------------------
Code-execution back-end for journal code blocks.

What changed in patch 06
------------------------
* Runs never block the app.  ``CodeRun.execute()`` does the work on a worker
  thread, so the UI (and the Pomodoro timer) keep ticking, and
  ``CodeRun.stop()`` kills the process *and everything it started*.
* The old code used ``subprocess.run`` on the UI thread, which froze the whole
  window for up to 15 s.
* Interpreter settings live in the per-user data folder, not in a file next to
  the source.  The committed ``code_settings.json`` pointed at ``D:\\python`` and
  ``D:\\Git``; a configured path that does not exist on this machine is now
  ignored and the interpreter is found automatically.
* Python blocks are run unmodified.  Nothing is pasted into the user's code any
  more (that broke ``from __future__`` imports, paths containing ``'`` and any
  script that merely contained the letters "plt").  A small launcher saves the
  figure afterwards if matplotlib was really used.
* Bash blocks no longer fall back to ``shell=True`` (which meant cmd.exe on
  Windows).  A real bash is searched for; if there is none the block says so.
* Output is merged (stdout and stderr in the order they happened), decoded as
  UTF-8 and capped, so a runaway ``print`` cannot freeze the UI.

This module has no Flet imports and can be tested on its own.
"""
from __future__ import annotations

import asyncio
import atexit
import codecs
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass

from ..paths import code_settings_path

log = logging.getLogger("focusos.journal")

RUN_TIMEOUT_SECONDS = 30            # safety net; the Stop button is the normal exit
MAX_OUTPUT_CHARS = 100_000          # what is kept and shown
_HARD_OUTPUT_BYTES = 5 * 1024 * 1024  # a run that prints this much is killed

_CREATE_NO_WINDOW = 0x08000000      # Windows: no console flash from a GUI app

# Extension to write temp source files for custom runners.
_LANG_EXTENSIONS: dict[str, str] = {
    "javascript": ".js",
    "typescript": ".ts",
    "ruby":       ".rb",
    "go":         ".go",
    "java":       ".java",
    "php":        ".php",
    "perl":       ".pl",
    "lua":        ".lua",
    "r":          ".r",
    "bash":       ".sh",
    "python":     ".py",
}


# ── Settings (per-user file) ──────────────────────────────────────────────────

def _legacy_settings_path() -> str:
    """The old location: next to the source files (committed to the repo)."""
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "code_settings.json",
    )


def _exists(command: str) -> bool:
    """True if *command* is an existing file or a program found on PATH."""
    return bool(command) and (os.path.isfile(command) or shutil.which(command) is not None)


def _load_json(path: str):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _clean(data) -> dict:
    out: dict = {"python_path": "", "custom_runners": {}}
    if not isinstance(data, dict):
        return out
    if isinstance(data.get("python_path"), str):
        out["python_path"] = data["python_path"].strip()
    runners = data.get("custom_runners")
    if isinstance(runners, dict):
        out["custom_runners"] = {
            str(k).strip().lower(): str(v).strip()
            for k, v in runners.items()
            if str(k).strip() and str(v).strip()
        }
    return out


def _read_settings() -> dict:
    """
    Settings from the per-user file.  If it does not exist yet, seed from the
    old source-folder file but keep only paths that exist on this machine, so
    the author's ``D:\\`` paths are not inherited by anyone else.
    """
    path = code_settings_path()
    if os.path.isfile(path):
        return _clean(_load_json(path))
    legacy = _clean(_load_json(_legacy_settings_path()))
    return {
        "python_path": legacy["python_path"] if _exists(legacy["python_path"]) else "",
        "custom_runners": {k: v for k, v in legacy["custom_runners"].items() if _exists(v)},
    }


def _write_settings(settings: dict) -> None:
    path = code_settings_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        log.exception("Could not save the code runner settings to %s", path)


def default_python() -> str:
    """The interpreter used when none is configured (or the configured one is gone)."""
    if sys.executable and not getattr(sys, "frozen", False):
        return sys.executable
    for name in ("python3", "python", "py"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def get_configured_python_path() -> str:
    """What the user typed in settings ('' means automatic)."""
    return _read_settings()["python_path"]


def get_python_path() -> str:
    """The interpreter that will actually be used ('' if none can be found)."""
    configured = get_configured_python_path()
    return configured if _exists(configured) else default_python()


def set_python_path(path: str) -> None:
    """Remember the interpreter path ('' goes back to automatic) and save it."""
    settings = _read_settings()
    settings["python_path"] = (path or "").strip()
    _write_settings(settings)


def get_custom_runners() -> dict[str, str]:
    """The {language: runner} table as saved (a copy)."""
    return dict(_read_settings()["custom_runners"])


def set_custom_runners(runners: dict[str, str]) -> None:
    settings = _read_settings()
    settings["custom_runners"] = _clean({"custom_runners": runners})["custom_runners"]
    _write_settings(settings)


def is_runnable(lang: str) -> bool:
    """True when *lang* can be executed (built-in or custom runner)."""
    return lang in ("python", "bash") or lang in get_custom_runners()


def find_bash() -> str | None:
    """
    A bash that can run a script file, or None.

    Order: the configured path, then PATH, then the usual Git for Windows
    locations.  The ``System32\\bash.exe`` WSL launcher is skipped: it cannot
    read a Windows temp path.
    """
    configured = get_custom_runners().get("bash", "")
    if configured and _exists(configured):
        return shutil.which(configured) or configured

    found = shutil.which("bash")
    if found and not (os.name == "nt" and _is_wsl_launcher(found)):
        return found

    if os.name == "nt":
        roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)")]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots.append(os.path.join(local, "Programs"))
        for root in filter(None, roots):
            for sub in (("Git", "bin", "bash.exe"), ("Git", "usr", "bin", "bash.exe")):
                candidate = os.path.join(root, *sub)
                if os.path.isfile(candidate):
                    return candidate
    return None


def _is_wsl_launcher(path: str) -> bool:
    low = path.lower().replace("/", "\\")
    return "\\windows\\system32\\" in low or "\\windowsapps\\" in low


# ── Result ────────────────────────────────────────────────────────────────────

@dataclass
class RunResult:
    output: str
    status: str = "ok"              # ok | error | timeout | stopped
    plot_path: str = ""             # a temp file; copy it before cleanup()
    workdir: str = ""

    @property
    def has_plot(self) -> bool:
        return bool(self.plot_path) and os.path.isfile(self.plot_path)

    def cleanup(self) -> None:
        """Delete the scratch folder (call after the plot has been copied)."""
        if self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)
            self.workdir = ""
            self.plot_path = ""


# ── Python launcher ───────────────────────────────────────────────────────────
# Runs the user's file untouched (so __future__ imports, __file__ and tracebacks
# behave), shows only the user's own traceback frames, and saves the figure if
# matplotlib.pyplot was imported and a figure is open.  Paths arrive in argv, so
# quotes in them cannot break anything.
_PY_LAUNCHER = r"""
import runpy, sys, traceback
script, plot = sys.argv[1], sys.argv[2]
sys.argv = [script]
code = 0
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    if isinstance(exc.code, str):
        print(exc.code, file=sys.stderr)
except BaseException as exc:
    tb = exc.__traceback__
    while tb is not None and tb.tb_frame.f_code.co_filename != script:
        tb = tb.tb_next
    traceback.print_exception(type(exc), exc, tb)
    code = 1
plt = sys.modules.get("matplotlib.pyplot")
if plt is not None:
    try:
        if plt.get_fignums():
            plt.savefig(plot, bbox_inches="tight")
    except Exception as exc:
        print("(could not save the plot: %s)" % exc, file=sys.stderr)
sys.exit(code)
"""


# ── Process helpers ───────────────────────────────────────────────────────────

def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill *proc* and every process it started."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=10, creationflags=_CREATE_NO_WINDOW,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)   # own session, so pid == pgid
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


class _Capture:
    """Keeps the first MAX_OUTPUT_CHARS characters; counts the rest."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.chars = 0
        self.truncated = False
        self.total_bytes = 0

    def add(self, text: str) -> None:
        room = MAX_OUTPUT_CHARS - self.chars
        if room <= 0:
            self.truncated = self.truncated or bool(text)
            return
        if len(text) > room:
            text, self.truncated = text[:room], True
        self.parts.append(text)
        self.chars += len(text)

    def text(self) -> str:
        return "".join(self.parts)


_active: set["CodeRun"] = set()
_active_lock = threading.Lock()


def stop_all() -> None:
    """Stop every run in flight (registered to run when the app exits)."""
    with _active_lock:
        runs = list(_active)
    for run in runs:
        run.stop()


atexit.register(stop_all)


# ── The run ───────────────────────────────────────────────────────────────────

class CodeRun:
    """
    One execution of a code block.

        run = CodeRun(code, "python")
        result = await run.execute()      # from async code, or
        result = run.run_blocking()       # from a thread / a test
        run.stop()                        # from anywhere, any time
    """

    def __init__(self, code: str, lang: str, timeout: float = RUN_TIMEOUT_SECONDS) -> None:
        self.code = (code or "").replace("\r\n", "\n")
        self.lang = (lang or "").lower()
        self.timeout = timeout
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stopped = False
        self._overflow = False

    # -- public ---------------------------------------------------------------

    async def execute(self) -> RunResult:
        return await asyncio.to_thread(self.run_blocking)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._proc
        if proc is not None:
            _kill_tree(proc)

    def run_blocking(self) -> RunResult:
        workdir = tempfile.mkdtemp(prefix="focusos_run_")
        with _active_lock:
            _active.add(self)
        try:
            result = self._run(workdir)
        except Exception as ex:  # noqa: BLE001 - always give the user a message
            log.exception("Code run failed")
            result = RunResult(f"Error: {ex}", "error")
        finally:
            with _active_lock:
                _active.discard(self)
        if result.has_plot:
            result.workdir = workdir          # the caller copies the plot, then cleanup()
        else:
            shutil.rmtree(workdir, ignore_errors=True)
            result.plot_path = ""
        return result

    # -- internals ------------------------------------------------------------

    def _prepare(self, workdir: str) -> tuple[list[str], dict, str] | str:
        """Build (argv, extra_env, plot_path), or return an error message."""
        lang = self.lang
        env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}

        if lang == "python":
            py = get_python_path()
            if not py:
                return ("No Python interpreter was found.\n\n"
                        "Use the ⚙ button to set its path.")
            script = os.path.join(workdir, "block.py")
            plot = os.path.join(workdir, "plot.png")
            self._write(script)
            env["MPLBACKEND"] = "Agg"
            return [py, "-c", _PY_LAUNCHER, script, plot], env, plot

        if lang == "bash":
            bash = find_bash()
            if not bash:
                return ("No bash was found.\n\n"
                        "Install Git for Windows (or use Linux/macOS), or use the ⚙ "
                        "button to set the path to bash.")
            script = os.path.join(workdir, "block.sh")
            self._write(script)
            return [bash, script], env, ""

        runner = get_custom_runners().get(lang, "")
        if not runner:
            return (f"Execution is not supported for '{lang}'.\n"
                    "Add a runner with the ⚙ button.")
        if not _exists(runner):
            return f"Runner not found: {runner}\n\nUse the ⚙ button to fix the path."
        script = os.path.join(workdir, "block" + _LANG_EXTENSIONS.get(lang, ".txt"))
        self._write(script)
        return [shutil.which(runner) or runner, script], env, ""

    def _write(self, path: str) -> None:
        # newline="\n": on Windows the default would turn every line break into
        # CRLF, which bash reads as part of the command.
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(self.code)

    def _run(self, workdir: str) -> RunResult:
        prepared = self._prepare(workdir)
        if isinstance(prepared, str):
            return RunResult(prepared, "error")
        argv, extra_env, plot = prepared

        kwargs: dict = dict(
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=workdir, env={**os.environ, **extra_env},
        )
        if os.name == "nt":
            kwargs["creationflags"] = _CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True

        with self._lock:
            if self._stopped:
                return RunResult("■ Stopped.", "stopped")
            try:
                proc = subprocess.Popen(argv, **kwargs)
            except OSError as ex:
                return RunResult(f"Could not start:\n  {argv[0]}\n\n{ex}", "error")
            self._proc = proc

        capture = _Capture()

        def _pump() -> None:
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            stream = proc.stdout
            while True:
                chunk = stream.read1(65536)
                if not chunk:
                    capture.add(decoder.decode(b"", final=True))
                    return
                capture.total_bytes += len(chunk)
                capture.add(decoder.decode(chunk))
                if capture.total_bytes > _HARD_OUTPUT_BYTES and not self._overflow:
                    self._overflow = True
                    _kill_tree(proc)

        pump = threading.Thread(target=_pump, daemon=True)
        pump.start()

        timed_out = False
        try:
            proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc)
            proc.wait()
        pump.join(timeout=3)      # a surviving grandchild can keep the pipe open
        try:
            proc.stdout.close()
        except OSError:
            pass

        out = capture.text().strip()
        if capture.truncated:
            out += "\n… (output truncated)"
        if self._stopped:
            return RunResult((out + "\n\n■ Stopped.").strip(), "stopped", plot_path=plot)
        if self._overflow:
            return RunResult(out + "\n\n■ Stopped: the program printed too much output.",
                             "error", plot_path=plot)
        if timed_out:
            return RunResult(f"{out}\n\n⏱ Timed out after {self.timeout:g} s.".strip(),
                             "timeout", plot_path=plot)
        if not out:
            out = "(no output)" if proc.returncode == 0 else f"(exit code {proc.returncode})"
        return RunResult(out, "ok" if proc.returncode == 0 else "error", plot_path=plot)
