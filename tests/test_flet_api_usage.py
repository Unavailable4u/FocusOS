"""
Static guard: the app targets Flet 0.85, so APIs that 0.85 removed must not
creep back in.  Pure source scan - no Flet session is needed.
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [ROOT / "main.py", *sorted((ROOT / "modules").rglob("*.py"))]

REMOVED_PAGE_METHODS = {"open", "close", "set_clipboard", "get_clipboard", "show_snack_bar"}


def _parsed():
    for path in SOURCES:
        yield path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _rel(path):
    return path.relative_to(ROOT).as_posix()


def test_no_removed_page_methods():
    bad = []
    for path, tree in _parsed():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in REMOVED_PAGE_METHODS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "page"
            ):
                bad.append(f"{_rel(path)}:{node.lineno} page.{node.func.attr}()")
    assert not bad, "Removed in Flet 0.85 (use modules/flet_compat.py):\n" + "\n".join(bad)


def test_no_core_audio_control():
    bad = [
        f"{_rel(path)}:{node.lineno}"
        for path, tree in _parsed()
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr == "Audio"
        and isinstance(node.value, ast.Name)
        and node.value.id == "ft"
    ]
    assert not bad, "ft.Audio moved to the flet-audio package (flet_audio.Audio):\n" + "\n".join(bad)


def test_dropdowns_use_on_select_not_on_change():
    bad = []
    for path, tree in _parsed():
        for node in ast.walk(tree):
            # <name>.on_change = ... on a variable that is named like a dropdown
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr == "on_change"
                        and isinstance(target.value, ast.Name)
                        and ("dropdown" in target.value.id or target.value.id.endswith("_dd"))
                    ):
                        bad.append(f"{_rel(path)}:{node.lineno} {target.value.id}.on_change")
            # ft.Dropdown(..., on_change=...)
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name == "Dropdown" and any(k.arg == "on_change" for k in node.keywords):
                    bad.append(f"{_rel(path)}:{node.lineno} Dropdown(on_change=...)")
    assert not bad, "Dropdown.on_change was renamed on_select in Flet 0.85:\n" + "\n".join(bad)


def test_button_labels_use_content_not_text():
    bad = []
    for path, tree in _parsed():
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr == "text"
                        and isinstance(target.value, ast.Name)
                        and target.value.id.endswith(("_btn", "_button"))
                    ):
                        bad.append(f"{_rel(path)}:{node.lineno} {target.value.id}.text")
    assert not bad, "Button.text was renamed content in Flet 0.85:\n" + "\n".join(bad)
