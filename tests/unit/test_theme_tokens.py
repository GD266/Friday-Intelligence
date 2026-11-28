"""Token contrast, static styling hygiene, and ``apply_theme`` behaviour."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from friday.ui import theme
from friday.ui.theme import (
    DARK,
    LIGHT,
    ThemeError,
    apply_theme,
    build_palette,
    build_stylesheet,
    resolve_tokens,
    set_role,
    set_ui_role,
    set_voice_state,
    tokens_for_app,
    transcript_stylesheet,
)

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "src" / "friday" / "ui"
ALLOWED_STYLING = {"theme.py", "icons.py"}
HEX_COLOR = re.compile(r"#[0-9A-Fa-f]{3,8}\b")


def _channel_luminance(value: int) -> float:
    srgb = value / 255.0
    if srgb <= 0.04045:
        return srgb / 12.92
    return ((srgb + 0.055) / 1.055) ** 2.4


def _relative_luminance(color: QColor) -> float:
    return (
        0.2126 * _channel_luminance(color.red())
        + 0.7152 * _channel_luminance(color.green())
        + 0.0722 * _channel_luminance(color.blue())
    )


def _contrast(first: str, second: str) -> float:
    one = _relative_luminance(QColor(first))
    two = _relative_luminance(QColor(second))
    lighter = max(one, two)
    darker = min(one, two)
    return (lighter + 0.05) / (darker + 0.05)


def _base_style_name(app: QApplication) -> str:
    sheet = app.styleSheet()
    app.setStyleSheet("")
    name = app.style().objectName()
    app.setStyleSheet(sheet)
    return name


@pytest.fixture
def restored_app(qt_app: QApplication):
    """Restore the shared application after a theme test changes it."""
    palette = QPalette(qt_app.palette())
    sheet = qt_app.styleSheet()
    yield qt_app
    qt_app.setStyleSheet(sheet)
    qt_app.setPalette(palette)
    qt_app.processEvents()


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
@pytest.mark.parametrize("foreground", ["text", "text_secondary"])
def test_body_text_meets_wcag_aa(tokens, foreground) -> None:
    for background in ("window", "sidebar", "surface", "elevated"):
        ratio = _contrast(
            getattr(tokens, foreground), getattr(tokens, background)
        )
        assert ratio >= 4.5, f"{foreground} on {background}: {ratio:.2f}"


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
def test_muted_text_is_readable_for_captions(tokens) -> None:
    for background in ("window", "sidebar", "surface", "elevated"):
        ratio = _contrast(tokens.text_muted, getattr(tokens, background))
        assert ratio >= 3.0, f"text_muted on {background}: {ratio:.2f}"


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
def test_on_accent_meets_wcag_aa(tokens) -> None:
    assert _contrast(tokens.on_accent, tokens.accent) >= 4.5


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
@pytest.mark.parametrize("role", ["danger", "warning", "success"])
def test_status_colours_meet_wcag_aa(tokens, role) -> None:
    assert _contrast(getattr(tokens, role), tokens.surface) >= 4.5


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
def test_subtle_bands_meet_wcag_aa(tokens) -> None:
    assert _contrast(tokens.text, tokens.accent_subtle) >= 4.5
    assert _contrast(tokens.text, tokens.danger_subtle) >= 4.5
    assert _contrast(tokens.warning, tokens.accent_subtle) >= 4.5
    assert _contrast(tokens.danger, tokens.danger_subtle) >= 4.5


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
def test_border_is_visible_against_surface(tokens) -> None:
    assert _contrast(tokens.border, tokens.surface) >= 1.3


def _ui_sources() -> list[str]:
    return sorted(
        path.name
        for path in UI_DIR.glob("*.py")
        if path.name not in ALLOWED_STYLING
    )


@pytest.mark.parametrize("name", _ui_sources())
def test_ui_modules_have_no_inline_styling(name: str) -> None:
    source = (UI_DIR / name).read_text(encoding="utf-8")
    assert "setStyleSheet" not in source
    assert HEX_COLOR.search(source) is None


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("dark", DARK), ("light", LIGHT)],
    ids=["dark", "light"],
)
def test_apply_theme_selects_tokens(
    restored_app: QApplication, mode: str, expected
) -> None:
    tokens = apply_theme(restored_app, mode)
    assert tokens is expected
    assert _base_style_name(restored_app) == "fusion"
    assert restored_app.styleSheet() == build_stylesheet(expected)
    window = restored_app.palette().color(QPalette.ColorRole.Window)
    assert window.name().lower() == expected.window.lower()


def test_apply_theme_is_idempotent(restored_app: QApplication) -> None:
    first = apply_theme(restored_app, "dark")
    sheet = restored_app.styleSheet()
    second = apply_theme(restored_app, "dark")
    assert first is second
    assert restored_app.styleSheet() == sheet


@pytest.mark.parametrize(
    ("scheme", "expected"),
    [("dark", DARK), ("light", LIGHT)],
    ids=["dark", "light"],
)
def test_system_mode_uses_the_os_scheme(
    restored_app: QApplication, monkeypatch, scheme: str, expected
) -> None:
    monkeypatch.setattr(theme, "detect_color_scheme", lambda _app: scheme)
    assert apply_theme(restored_app, "system") is expected


def test_system_mode_falls_back_to_palette_lightness(
    restored_app: QApplication, monkeypatch
) -> None:
    monkeypatch.setattr(theme, "detect_color_scheme", lambda _app: None)
    palette = QPalette(restored_app.palette())
    palette.setColor(QPalette.ColorRole.Window, QColor(LIGHT.window))
    restored_app.setPalette(palette)
    assert apply_theme(restored_app, "system") is LIGHT
    palette.setColor(QPalette.ColorRole.Window, QColor(DARK.window))
    restored_app.setPalette(palette)
    assert apply_theme(restored_app, "system") is DARK


def test_unknown_mode_raises_a_clear_error(
    restored_app: QApplication,
) -> None:
    with pytest.raises(ThemeError, match="Unknown theme mode"):
        apply_theme(restored_app, "neon")


def test_tokens_for_app_follows_the_window_palette(
    restored_app: QApplication,
) -> None:
    palette = QPalette(restored_app.palette())
    palette.setColor(QPalette.ColorRole.Window, QColor(LIGHT.window))
    restored_app.setPalette(palette)
    assert tokens_for_app(restored_app) is LIGHT
    palette.setColor(QPalette.ColorRole.Window, QColor(DARK.window))
    restored_app.setPalette(palette)
    assert tokens_for_app(restored_app) is DARK


def test_resolve_tokens_rejects_unknown_mode(
    restored_app: QApplication,
) -> None:
    with pytest.raises(ThemeError):
        resolve_tokens(restored_app, "sepia")


def test_build_palette_matches_the_tokens() -> None:
    palette = build_palette(DARK)
    assert palette.color(QPalette.ColorRole.Window).name().lower() == (
        DARK.window.lower()
    )
    assert palette.color(QPalette.ColorRole.Base).name().lower() == (
        DARK.surface.lower()
    )
    assert palette.color(QPalette.ColorRole.Highlight).name().lower() == (
        DARK.accent.lower()
    )


@pytest.mark.parametrize(
    "role", ["primary", "secondary", "ghost", "danger", "danger-outline"]
)
def test_stylesheet_targets_every_button_role(role: str) -> None:
    assert f'[role="{role}"]' in build_stylesheet(DARK)


@pytest.mark.parametrize(
    "state", ["idle", "recording", "processing", "completed", "error"]
)
def test_stylesheet_targets_every_voice_state(state: str) -> None:
    assert f'[voiceState="{state}"]' in build_stylesheet(DARK)


@pytest.mark.parametrize(
    "selector",
    [
        "QMainWindow",
        "QSplitter",
        'QWidget[uiRole="sidebar"]',
        'QListWidget[uiRole="conversationList"]',
        'QLineEdit[uiRole="search"]',
        'QTextEdit[uiRole="transcript"]',
        'QPlainTextEdit[uiRole="chatInput"]',
        "QPushButton:disabled",
        "QCheckBox",
        "QScrollBar:vertical",
        "QToolTip",
        "QMenu",
        "QDialog",
        'QLabel[uiRole="status"]',
    ],
)
def test_stylesheet_covers_core_surfaces(selector: str) -> None:
    assert selector in build_stylesheet(DARK)


def test_stylesheet_uses_tag_specific_button_rules() -> None:
    sheet = build_stylesheet(LIGHT)
    assert "QPushButton[role=\"primary\"]" in sheet
    assert "QPushButton[role=\"secondary\"]" in sheet
    assert "QPushButton[role=\"ghost\"]" in sheet


@pytest.mark.parametrize(
    "css_class",
    [
        "friday-user",
        "friday-assistant",
        "friday-tool",
        "friday-error",
        "friday-memory",
        "friday-speech",
    ],
)
def test_transcript_stylesheet_defines_every_class(css_class: str) -> None:
    sheet = transcript_stylesheet(DARK)
    assert f".{css_class}" in sheet
    assert "14px" in sheet


def test_set_role_sets_the_dynamic_property(qt_app: QApplication) -> None:
    widget = QWidget()
    try:
        set_role(widget, "primary")
        assert widget.property("role") == "primary"
    finally:
        widget.deleteLater()


def test_set_role_rejects_unknown_roles(qt_app: QApplication) -> None:
    widget = QWidget()
    try:
        with pytest.raises(ThemeError, match="Unknown widget role"):
            set_role(widget, "invisible")
    finally:
        widget.deleteLater()


def test_set_voice_state_sets_the_dynamic_property(
    qt_app: QApplication,
) -> None:
    widget = QWidget()
    try:
        set_voice_state(widget, "recording")
        assert widget.property("voiceState") == "recording"
    finally:
        widget.deleteLater()


def test_set_voice_state_rejects_unknown_states(
    qt_app: QApplication,
) -> None:
    widget = QWidget()
    try:
        with pytest.raises(ThemeError, match="Unknown voice state"):
            set_voice_state(widget, "sleeping")
    finally:
        widget.deleteLater()


def test_sidebar_role_enables_styled_background(
    qt_app: QApplication,
) -> None:
    widget = QWidget()
    try:
        set_ui_role(widget, "sidebar")
        assert widget.property("uiRole") == "sidebar"
        assert widget.testAttribute(
            Qt.WidgetAttribute.WA_StyledBackground
        )
    finally:
        widget.deleteLater()


def test_default_font_uses_the_ui_stack() -> None:
    font = theme.apply_font()
    assert font.families()[:2] == [
        "Segoe UI Variable Text",
        "Segoe UI",
    ]
    assert font.pixelSize() == theme.FONT_BODY
