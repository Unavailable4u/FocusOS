import logging
import math
import re
import weakref

import flet as ft

from modules.theme import BG_APP, SIDEBAR_ALPHA, SIDEBAR_FALLBACK, border_all

log = logging.getLogger("focusos")

# ── Theme definitions ─────────────────────────────────────────────────────────
# Each entry holds a base card_bg and border colour.  The alpha written in
# card_bg is only a reference: the card's real opacity is the user's
# glass_opacity setting (DEFAULT_OPACITY until they move the slider), so every
# theme is as see-through as the slider says.

GLASS_THEMES = {
    "Glass Cyan": {
        "card_bg": "rgba(20, 30, 45, 0.45)",
        "border":  "rgba(102, 252, 241, 0.25)",
    },
    "Glass Amethyst": {
        "card_bg": "rgba(30, 20, 45, 0.45)",
        "border":  "rgba(187, 134, 252, 0.25)",
    },
    "Glass Slate": {
        "card_bg": "rgba(25, 25, 25, 0.50)",
        "border":  "rgba(255, 255, 255, 0.15)",
    },
    "Glass Forest": {
        "card_bg": "rgba(10, 28, 18, 0.50)",
        "border":  "rgba(72, 199, 116, 0.28)",
    },
    "Glass Midnight": {
        "card_bg": "rgba(8, 8, 24, 0.55)",
        "border":  "rgba(100, 120, 255, 0.28)",
    },
    "Glass Ember": {
        "card_bg": "rgba(40, 15, 10, 0.48)",
        "border":  "rgba(255, 120, 60, 0.28)",
    },
}

DEFAULT_THEME   = "Glass Cyan"
DEFAULT_OPACITY = 0.45
OPACITY_MIN     = 0.2
OPACITY_MAX     = 0.7

# Runtime state.  It starts as the defaults and is filled from the saved
# settings the first time it is read (or by apply_saved_theme() at startup).
# _loaded says whether that has happened; it is what lets a saved theme win
# over the defaults, instead of the defaults always looking "already set".
_active_theme_name: str   = DEFAULT_THEME
_active_opacity:    float = DEFAULT_OPACITY
_loaded:            bool  = False


# ── Wallpaper hook ────────────────────────────────────────────────────────────

_wallpaper_container_ref = None


def register_wallpaper_container(container: ft.Container) -> None:
    """Registers the root layout frame so background images can change dynamically."""
    global _wallpaper_container_ref
    _wallpaper_container_ref = container


def update_background_wallpaper(image_path: str) -> None:
    """Safely updates the background image without breaking control layouts."""
    if _wallpaper_container_ref:
        if image_path:
            _wallpaper_container_ref.image = ft.DecorationImage(
                src=image_path, fit=ft.BoxFit.COVER
            )
            _wallpaper_container_ref.bgcolor = None
        else:
            # Reset path: no image selected — restore the original dark
            # background instead of leaving the layout fully transparent.
            _wallpaper_container_ref.image = None
            _wallpaper_container_ref.bgcolor = BG_APP
        _wallpaper_container_ref.update()


# ── Alpha helpers ─────────────────────────────────────────────────────────────

def _parse_rgba(rgba_str: str) -> tuple[int, int, int, float] | None:
    """
    Parses "rgba(r, g, b, a)" → (r, g, b, a).
    Returns None if the string doesn't match.
    """
    m = re.match(
        r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*\)",
        rgba_str.strip(),
    )
    if not m:
        return None
    return int(m[1]), int(m[2]), int(m[3]), float(m[4])


def _set_alpha(rgba_str: str, alpha: float) -> str:
    """Returns a new rgba string with *alpha* substituted in."""
    parsed = _parse_rgba(rgba_str)
    if parsed is None:
        return rgba_str  # can't parse — leave unchanged
    r, g, b, _ = parsed
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


# ── Cleaning what comes out of settings ───────────────────────────────────────

def clean_theme_name(name) -> str:
    """*name* if it is a known theme, otherwise the default theme."""
    return name if isinstance(name, str) and name in GLASS_THEMES else DEFAULT_THEME


def clean_opacity(value) -> float:
    """*value* as a float inside the slider's range; the default if unusable."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_OPACITY
    if not math.isfinite(number):
        return DEFAULT_OPACITY
    return max(OPACITY_MIN, min(OPACITY_MAX, number))


def glass_colors(theme_name, opacity) -> dict:
    """
    The resolved ``{"card_bg": ..., "border": ...}`` for a theme at an opacity.

    The border colour is *not* affected by opacity so the edge glow stays
    readable however transparent the card body is.
    """
    theme = GLASS_THEMES[clean_theme_name(theme_name)]
    return {
        "card_bg": _set_alpha(theme["card_bg"], clean_opacity(opacity)),
        "border":  theme["border"],
    }


# ── Live repaint ──────────────────────────────────────────────────────────────
# Controls that follow the active theme are remembered (weakly, so a page that
# has been replaced is not kept alive) and repainted when the theme changes.

CARD = "card"        # glass panel: background and border
SIDEBAR = "sidebar"  # navigation: background only, nearly opaque

_themed: list = []   # [(weakref to control, role)]
_MIN_PRUNE_AT = 64
_prune_at = _MIN_PRUNE_AT


def register_themed(control, role: str = CARD) -> None:
    """Repaint *control* whenever the active glass theme or opacity changes."""
    global _prune_at
    _themed.append((weakref.ref(control), role))
    if len(_themed) >= _prune_at:
        _themed[:] = [(ref, r) for ref, r in _themed if ref() is not None]
        _prune_at = max(_MIN_PRUNE_AT, 2 * len(_themed))


def _paint(control, role: str, colors: dict) -> None:
    if role == SIDEBAR:
        control.bgcolor = _set_alpha(colors["card_bg"], SIDEBAR_ALPHA)
    else:
        control.bgcolor = colors["card_bg"]
        control.border = border_all(colors["border"])


def repaint_themed() -> None:
    """Give every registered control the active theme's colours."""
    colors = get_active_glass_theme()
    alive = []
    for ref, role in _themed:
        control = ref()
        if control is None:
            continue
        alive.append((ref, role))
        _paint(control, role, colors)
        try:
            control.update()
        except RuntimeError:
            pass    # not on screen: it shows the new colours when it is
        except Exception:
            log.debug("could not repaint %r", control, exc_info=True)
    _themed[:] = alive


# ── Active theme ──────────────────────────────────────────────────────────────

def _load_saved() -> None:
    """Read glass_theme / glass_opacity from the saved settings."""
    global _active_theme_name, _active_opacity, _loaded
    try:
        import data_manager as dm
        settings = dm.get_settings()
        if not isinstance(settings, dict):
            settings = {}
    except Exception:
        log.warning("could not read the saved glass theme", exc_info=True)
        settings = {}
    _active_theme_name = clean_theme_name(settings.get("glass_theme"))
    _active_opacity = clean_opacity(settings.get("glass_opacity", DEFAULT_OPACITY))
    _loaded = True


def apply_saved_theme() -> None:
    """
    Make the theme saved in settings the active one, and repaint what is on
    screen.  Called once at startup, and again after a backup is restored.
    """
    _load_saved()
    repaint_themed()


def reset_active_theme() -> None:
    """Forget the cached theme; the next read comes from the saved settings."""
    global _loaded
    _loaded = False


def get_active_glass_theme() -> dict:
    """
    Returns the resolved ``{"card_bg": ..., "border": ...}`` dict for the
    active theme.  The first call reads the user's saved choice; after that
    the value is kept in memory and Settings updates it live.

    Settings keys consumed
    ----------------------
    glass_theme   : str   – key into GLASS_THEMES (default: "Glass Cyan")
    glass_opacity : float – card background alpha, 0.2–0.7 (default: 0.45)
    """
    if not _loaded:
        _load_saved()
    return glass_colors(_active_theme_name, _active_opacity)


def set_active_glass_theme(theme_name: str, opacity: float | None = None) -> None:
    """
    Push a theme (and optionally an opacity) change into the running app and
    repaint every control that follows it.  Called from Settings so changes
    take effect without a page reload.  ``opacity=None`` keeps the current one.
    """
    global _active_theme_name, _active_opacity
    if not _loaded:
        _load_saved()
    _active_theme_name = clean_theme_name(theme_name)
    if opacity is not None:
        _active_opacity = clean_opacity(opacity)
    repaint_themed()


def sidebar_background() -> str:
    """The sidebar's colour: the active card colour, nearly opaque."""
    try:
        return _set_alpha(get_active_glass_theme()["card_bg"], SIDEBAR_ALPHA)
    except Exception:
        return SIDEBAR_FALLBACK


def create_glass_card(
    content_control,
    theme_name: str = "Glass Cyan",
    width=None,
    height=None,
    expand: bool = False,
) -> ft.Container:
    """
    Generates a frosted-glass panel.

    Pass ``theme_name=None`` to follow the user's chosen theme: the card takes
    the active colours now and is repainted if the theme changes while it is
    on screen.  A named theme pins the card to that theme.
    """
    follows_active = theme_name is None
    if follows_active:
        colors = get_active_glass_theme()
    else:
        colors = GLASS_THEMES.get(theme_name, GLASS_THEMES[DEFAULT_THEME])

    card = ft.Container(
        content=content_control,
        bgcolor=colors["card_bg"],
        padding=25,
        border_radius=16,
        width=width,
        height=height,
        expand=expand,
        blur=15,
        border=border_all(colors["border"]),
    )
    if follows_active:
        register_themed(card, CARD)
    return card
