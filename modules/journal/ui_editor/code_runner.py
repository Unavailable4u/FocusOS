"""
modules/journal/editor/code_runner.py
──────────────────────────────────────
Code-execution back-end for the journal editor.

Responsibilities
────────────────
* Load / persist  code_settings.json  (Python interpreter path + custom
  per-language runner commands).
* Expose get_python_path() / set_python_path() / get_custom_runners() so
  callers never touch the private dict directly.
* _run_code(code, lang, plot_output_path) → (output_str, has_plot).

Import order: imports only from the standard library — no intra-package
imports — so every other editor module can safely depend on this one.
"""
from __future__ import annotations
import json
import os
import platform
import subprocess
import sys
import tempfile

# ── Settings file location ────────────────────────────────────────────────────
# code_settings.json lives one level above the editor/ sub-package,
# i.e. alongside the original ui_editor.py.
_CODE_SETTINGS_PATH: str = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "code_settings.json",
)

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

# ── Module-level settings state ───────────────────────────────────────────────
_code_settings: dict = {
    "python_path":    sys.executable,
    "custom_runners": {},
}


def load_code_settings() -> None:
    """Read code_settings.json into _code_settings; silently use defaults on error."""
    try:
        if os.path.isfile(_CODE_SETTINGS_PATH):
            with open(_CODE_SETTINGS_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            _code_settings.update(loaded)
            # Guarantee python_path is always a non-empty string.
            if not _code_settings.get("python_path"):
                _code_settings["python_path"] = sys.executable
    except Exception:
        pass


def save_code_settings() -> None:
    """Persist _code_settings to code_settings.json."""
    try:
        with open(_CODE_SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(_code_settings, f, indent=2)
    except Exception:
        pass


def get_python_path() -> str:
    """Return the active Python interpreter path."""
    return _code_settings.get("python_path") or sys.executable


def set_python_path(path: str) -> None:
    """Update the Python interpreter path and persist it."""
    _code_settings["python_path"] = path.strip() or sys.executable
    save_code_settings()


def get_custom_runners() -> dict[str, str]:
    """Return the {language: runner_command} dict (a copy)."""
    return dict(_code_settings.get("custom_runners", {}))


def set_custom_runners(runners: dict[str, str]) -> None:
    """Replace the custom-runners dict and persist it."""
    _code_settings["custom_runners"] = runners
    save_code_settings()


def is_runnable(lang: str) -> bool:
    """Return True when *lang* can be executed (built-in or custom runner)."""
    if lang in ("python", "bash"):
        return True
    return lang in _code_settings.get("custom_runners", {})


# ── Execution ─────────────────────────────────────────────────────────────────

def _run_code(code: str, lang: str, plot_output_path: str) -> tuple[str, bool]:
    """
    Execute *code* in *lang* and return (output_text, has_plot).

    Python
    ──────
    Writes user code to a temp .py file.  When the code references
    matplotlib / plt, injects the Agg backend and a savefig call so the
    resulting PNG path is written to *plot_output_path*.

    Bash
    ────
    Uses the custom runner path if configured and the file exists; otherwise
    falls back to shell=True so the system shell handles execution on any OS.

    Other languages
    ───────────────
    Looked up in custom_runners; returns an informative error if absent.
    """
    # ── Python ────────────────────────────────────────────────────────────────
    if lang == "python":
        py_path   = get_python_path()
        uses_mpl  = "matplotlib" in code or "plt" in code

        lines: list[str] = []
        if uses_mpl:
            lines.append("import matplotlib; matplotlib.use('Agg')")
        lines.append(code)
        if uses_mpl:
            lines.append("import matplotlib.pyplot as _plt")
            lines.append(
                f"if _plt.get_fignums(): "
                f"_plt.savefig(r'{plot_output_path}', bbox_inches='tight')"
            )

        with tempfile.NamedTemporaryFile(
            "w", suffix=".py", delete=False, encoding="utf-8"
        ) as f:
            f.write("\n".join(lines))
            tmp = f.name

        try:
            result = subprocess.run(
                [py_path, tmp],
                capture_output=True, text=True, timeout=15,
            )
            has_plot = uses_mpl and os.path.isfile(plot_output_path)
            out = result.stdout
            if result.stderr:
                out = (out + "\n" + result.stderr).strip()
            return out.strip() or "(no output)", has_plot

        except subprocess.TimeoutExpired:
            return "⏱ Timed out (15 s limit).", False
        except FileNotFoundError:
            return (
                f"Python interpreter not found:\n  {py_path}\n\n"
                "Use ⚙ Python Path to set the correct path.",
                False,
            )
        except Exception as ex:
            return f"Error: {ex}", False
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass

    # ── Bash ──────────────────────────────────────────────────────────────────
    # BUG 2 FIX: Use the configured bash path as the executable when available;
    # fall back to shell=True so the system shell works on all platforms without
    # requiring a separate interpreter path.
    elif lang == "bash":
        runners = get_custom_runners()
        bash_path = runners.get("bash", "")

        try:
            if bash_path and os.path.isfile(bash_path):
                with tempfile.NamedTemporaryFile(
                    "w", suffix=".sh", delete=False, encoding="utf-8"
                ) as f:
                    f.write(code)
                    tmp = f.name
                try:
                    result = subprocess.run(
                        [bash_path, tmp],
                        capture_output=True, text=True, timeout=10,
                    )
                finally:
                    try:
                        os.unlink(tmp)
                    except Exception:
                        pass
            else:
                result = subprocess.run(
                    code, shell=True,
                    capture_output=True, text=True, timeout=10,
                )

            out = result.stdout + (result.stderr if result.stderr else "")
            return out.strip() or "(no output)", False

        except subprocess.TimeoutExpired:
            return "⏱ Timed out (10 s).", False
        except Exception as ex:
            return f"Error: {ex}", False

    # ── Custom runners for other languages ────────────────────────────────────
    else:
        runner = _code_settings.get("custom_runners", {}).get(lang)
        if not runner:
            return (
                f"Execution not supported for '{lang}'.\n"
                "Add a custom runner via ⚙ Python Path.",
                False,
            )

        ext = _LANG_EXTENSIONS.get(lang, ".txt")
        with tempfile.NamedTemporaryFile(
            "w", suffix=ext, delete=False, encoding="utf-8"
        ) as f:
            f.write(code)
            tmp = f.name

        try:
            result = subprocess.run(
                [runner, tmp],
                capture_output=True, text=True, timeout=15,
            )
            out = result.stdout
            if result.stderr:
                out = (out + "\n" + result.stderr).strip()
            return out.strip() or "(no output)", False

        except subprocess.TimeoutExpired:
            return "⏱ Timed out (15 s).", False
        except FileNotFoundError:
            return f"Runner not found: {runner}", False
        except Exception as ex:
            return f"Error: {ex}", False
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass


# Load settings at import time so values are available immediately.
load_code_settings()