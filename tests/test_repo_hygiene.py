"""Guards for patch 11: the repo stays clean, and the logging rules stay followed."""
import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_DIRS = ("modules",)
APP_FILES = ("main.py", "data_manager.py", "db_store.py")

# import name -> name on PyPI, for the packages the app really uses
DIST_FOR_MODULE = {
    "flet": "flet",
    "flet_charts": "flet-charts",
    "flet_audio": "flet-audio",
    "win10toast": "win10toast",
}
# needed at run time without being imported by name
RUNTIME_ONLY = {"flet-desktop", "setuptools"}
LOCAL_MODULES = {"data_manager", "db_store", "main", "modules"}


def _app_sources():
    files = [ROOT / name for name in APP_FILES]
    for d in APP_DIRS:
        files += sorted((ROOT / d).rglob("*.py"))
    return files


def _requirement_names(path):
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0]
        names.add(name.lower().replace("_", "-"))
    return names


def _imported_top_level():
    found = set()
    for path in _app_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return {m for m in found if m not in sys.stdlib_module_names and m not in LOCAL_MODULES}


def test_requirements_is_plain_utf8():
    raw = (ROOT / "requirements.txt").read_bytes()
    assert not raw.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")), "no byte-order mark"
    assert b"\x00" not in raw, "UTF-16 text has NUL bytes"
    assert b"\r" not in raw, "use LF line endings"
    raw.decode("utf-8")


def test_every_third_party_import_is_declared():
    declared = _requirement_names(ROOT / "requirements.txt")
    imported = _imported_top_level()
    unknown = imported - set(DIST_FOR_MODULE)
    assert not unknown, f"third-party imports with no known package, add them to DIST_FOR_MODULE: {unknown}"
    missing = {DIST_FOR_MODULE[m] for m in imported} - declared
    assert not missing, f"imported but not in requirements.txt: {missing}"


def test_requirements_lists_nothing_unused():
    declared = _requirement_names(ROOT / "requirements.txt")
    used = {DIST_FOR_MODULE[m] for m in _imported_top_level()} | RUNTIME_ONLY
    assert declared <= used, f"in requirements.txt but never used: {declared - used}"


def test_dev_requirements_pull_in_runtime_requirements():
    text = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in text
    names = _requirement_names(ROOT / "requirements-dev.txt")
    assert {"pytest", "ruff"} <= names


def test_no_silent_broad_except():
    """`except Exception: pass` hides real failures; log it (debug is fine) or narrow it."""
    offenders = []
    for path in _app_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.ExceptHandler) and node.type is not None
                    and ast.unparse(node.type) in {"Exception", "BaseException"}
                    and all(isinstance(b, ast.Pass) for b in node.body)):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not offenders, offenders


def test_no_print_calls_in_app_code():
    offenders = []
    for path in _app_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not offenders, offenders


def test_gitignore_covers_generated_files():
    lines = {ln.strip() for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for pattern in ("focusos.db", "backups/", "logs/", "/assets/journal/", "/matplotlib_test_output.png",
                    "/modules/journal/code_settings.json", "/modules/journal/journal_categories.json"):
        assert pattern in lines, pattern


def test_ci_runs_lint_and_tests():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ruff check ." in workflow and "pytest" in workflow
