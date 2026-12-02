"""Single source of truth for FRIDAY's colours, scale, and Qt styling.

Every visual value lives here as a token.  UI modules ask for a role or a
state instead of hardcoding colours, so the dark and light themes stay in
sync and the rest of the UI never needs a stylesheet of its own.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget


class ThemeError(ValueError):
    """Raised when a theme mode, widget role, or voice state is unknown."""


@dataclass(frozen=True, slots=True)
class Tokens:
    """One complete colour set for a light or dark theme."""

    mode: str
    window: str
    sidebar: str
    surface: str
    elevated: str
    border: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_subtle: str
    on_accent: str
    danger: str
    danger_subtle: str
    warning: str
    success: str


DARK = Tokens(
    mode="dark",
    window="#0E1116",
    sidebar="#12161C",
    surface="#171C23",
    elevated="#1E242D",
    border="#2A313B",
    text="#E6E9EF",
    text_secondary="#A0A9B8",
    text_muted="#6F7A8A",
    accent="#5B9DFF",
    accent_hover="#7DB2FF",
    accent_pressed="#4A87E0",
    accent_subtle="#1C2A40",
    on_accent="#08111F",
    danger="#FF6B6B",
    danger_subtle="#3A1E23",
    warning="#F5B14C",
    success="#4ADE80",
)

LIGHT = Tokens(
    mode="light",
    window="#F6F7F9",
    sidebar="#EEF0F4",
    surface="#FFFFFF",
    elevated="#FFFFFF",
    border="#D9DEE6",
    text="#1A1F29",
    text_secondary="#4A5565",
    text_muted="#6B7686",
    accent="#1F6FEB",
    accent_hover="#3B82F6",
    accent_pressed="#1858C4",
    accent_subtle="#F2F7FF",
    on_accent="#FFFFFF",
    danger="#C62828",
    danger_subtle="#FDECEC",
    warning="#9A6700",
    success="#1A7F37",
)

# Shared scale: spacing, radii, and the type ramp.
SPACING_XS = 4
SPACING_SM = 8
SPACING_MD = 12
SPACING_LG = 16
SPACING_XL = 24
SPACING = (SPACING_XS, SPACING_SM, SPACING_MD, SPACING_LG, SPACING_XL)

RADIUS_SMALL = 6
RADIUS_MEDIUM = 10
RADIUS_LARGE = 14
RADII = (RADIUS_SMALL, RADIUS_MEDIUM, RADIUS_LARGE)

FONT_STACK = ("Segoe UI Variable Text", "Segoe UI")
FONT_FAMILY_CSS = '"Segoe UI Variable Text", "Segoe UI", sans-serif'
FONT_CAPTION = 12
FONT_SECONDARY = 13
FONT_BODY = 14
FONT_TITLE = 16

CHIP_HEIGHT = 28
CHIP_PADDING = 10
CONVERSATION_ITEM_HEIGHT = 52
SELECTION_EDGE = 3
CHECK_INDICATOR_SIZE = 18
CHECK_TEXT_GAP = CHECK_INDICATOR_SIZE + SPACING_SM

WIDGET_ROLES = ("primary", "secondary", "ghost", "danger", "danger-outline")
VOICE_STATES = ("idle", "recording", "processing", "completed", "error")


def detect_color_scheme(app: QApplication) -> str | None:
    """Return ``"dark"``/``"light"`` from the OS, or None when unknown."""
    hints = app.styleHints()
    if hints is None:  # pragma: no cover - defensive
        return None
    scheme = hints.colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return "dark"
    if scheme == Qt.ColorScheme.Light:
        return "light"
    return None


def resolve_tokens(app: QApplication, mode: str) -> Tokens:
    """Resolve a settings mode into the token set to apply."""
    normalized = (mode or "system").strip().lower()
    if normalized == "dark":
        return DARK
    if normalized == "light":
        return LIGHT
    if normalized != "system":
        raise ThemeError(
            f"Unknown theme mode {mode!r}; "
            "expected 'system', 'dark' or 'light'."
        )
    scheme = detect_color_scheme(app)
    if scheme == "dark":
        return DARK
    if scheme == "light":
        return LIGHT
    window = app.palette().color(QPalette.ColorRole.Window)
    return DARK if window.lightness() < 128 else LIGHT


def tokens_for_app(app: QApplication | None = None) -> Tokens:
    """Return the token set that matches the current window palette."""
    if app is None:
        app = QApplication.instance()
    if app is None:  # pragma: no cover - defensive
        return DARK
    window = app.palette().color(QPalette.ColorRole.Window)
    return DARK if window.lightness() < 128 else LIGHT


def build_palette(tokens: Tokens) -> QPalette:
    """Build the QPalette that matches one token set."""
    palette = QPalette()
    colors = {
        QPalette.ColorRole.Window: tokens.window,
        QPalette.ColorRole.WindowText: tokens.text,
        QPalette.ColorRole.Base: tokens.surface,
        QPalette.ColorRole.AlternateBase: tokens.elevated,
        QPalette.ColorRole.Text: tokens.text,
        QPalette.ColorRole.Button: tokens.elevated,
        QPalette.ColorRole.ButtonText: tokens.text,
        QPalette.ColorRole.BrightText: tokens.danger,
        QPalette.ColorRole.Highlight: tokens.accent,
        QPalette.ColorRole.HighlightedText: tokens.on_accent,
        QPalette.ColorRole.Link: tokens.accent,
        QPalette.ColorRole.LinkVisited: tokens.accent_pressed,
        QPalette.ColorRole.PlaceholderText: tokens.text_muted,
        QPalette.ColorRole.ToolTipBase: tokens.elevated,
        QPalette.ColorRole.ToolTipText: tokens.text,
        QPalette.ColorRole.Mid: tokens.border,
        QPalette.ColorRole.Midlight: tokens.border,
        QPalette.ColorRole.Dark: tokens.border,
        QPalette.ColorRole.Light: tokens.border,
        QPalette.ColorRole.Shadow: tokens.border,
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    disabled = (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    )
    for role in disabled:
        palette.setColor(
            QPalette.ColorGroup.Disabled, role, QColor(tokens.text_muted)
        )
    return palette


def build_stylesheet(tokens: Tokens) -> str:
    """Build the single application stylesheet for one token set."""
    t = tokens
    return f"""
    QWidget {{
        color: {t.text};
        font-family: {FONT_FAMILY_CSS};
        font-size: {FONT_BODY}px;
    }}
    QMainWindow, QDialog {{
        background-color: {t.window};
    }}
    QSplitter {{
        background-color: {t.window};
    }}
    QSplitter::handle {{
        background-color: {t.border};
    }}
    QWidget[uiRole="sidebar"] {{
        background-color: {t.sidebar};
        border: 1px solid {t.border};
        border-radius: {RADIUS_LARGE}px;
    }}
    QLabel[uiRole="sectionTitle"] {{
        color: {t.text};
        font-size: {FONT_TITLE}px;
        font-weight: 600;
    }}
    QLabel[uiRole="status"] {{
        color: {t.text};
        font-size: {FONT_BODY}px;
        font-weight: 600;
    }}
    QLabel[uiRole="caption"] {{
        color: {t.text_secondary};
        font-size: {FONT_CAPTION}px;
    }}
    QLabel[uiRole="muted"] {{
        color: {t.text_muted};
        font-size: {FONT_SECONDARY}px;
    }}
    QLabel[chip="true"] {{
        background-color: {t.elevated};
        color: {t.text_secondary};
        border: none;
        border-radius: {RADIUS_LARGE}px;
        padding: 0 {CHIP_PADDING}px;
        font-size: {FONT_CAPTION}px;
        font-weight: 600;
    }}
    QLabel[uiRole="wordmark"] {{
        color: {t.text};
        font-size: {FONT_TITLE}px;
        font-weight: 700;
        letter-spacing: 1px;
    }}
    QLabel[uiRole="empty"] {{
        color: {t.text_muted};
        font-size: {FONT_BODY}px;
    }}
    QLabel[uiRole="heroTitle"] {{
        color: {t.text};
        font-size: {FONT_TITLE}px;
        font-weight: 600;
    }}
    QLabel[uiRole="heroHint"] {{
        color: {t.text_secondary};
        font-size: {FONT_SECONDARY}px;
    }}
    QFrame[uiRole="header"] {{
        background-color: {t.window};
        border: none;
        border-bottom: 1px solid {t.border};
    }}
    QWidget[uiRole="footer"] {{
        background-color: {t.window};
    }}
    QFrame[uiRole="composer"] {{
        background-color: {t.surface};
        border: 1px solid {t.border};
        border-radius: {RADIUS_LARGE}px;
    }}
    QFrame[uiRole="composer"][focused="true"] {{
        border: 1px solid {t.accent};
    }}
    QLabel[voiceState="idle"] {{
        color: {t.text_secondary};
        border: 1px solid transparent;
        border-radius: {RADIUS_SMALL}px;
        padding: 2px 6px;
    }}
    QLabel[voiceState="recording"] {{
        color: {t.accent};
        background-color: {t.accent_subtle};
        border: 1px solid {t.accent};
        border-radius: {RADIUS_SMALL}px;
        padding: 2px 6px;
    }}
    QLabel[voiceState="processing"] {{
        color: {t.warning};
        border: 1px solid {t.border};
        border-radius: {RADIUS_SMALL}px;
        padding: 2px 6px;
    }}
    QLabel[voiceState="completed"] {{
        color: {t.success};
        border: 1px solid {t.border};
        border-radius: {RADIUS_SMALL}px;
        padding: 2px 6px;
    }}
    QLabel[voiceState="error"] {{
        color: {t.danger};
        border: 1px solid {t.danger};
        border-radius: {RADIUS_SMALL}px;
        padding: 2px 6px;
    }}
    QLineEdit, QPlainTextEdit, QTextEdit {{
        background-color: {t.surface};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: {RADIUS_MEDIUM}px;
        padding: 8px;
        selection-background-color: {t.accent};
        selection-color: {t.on_accent};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {t.accent};
    }}
    QLineEdit[uiRole="search"] {{
        background-color: {t.surface};
        padding: 6px 10px;
    }}
    QTextEdit[uiRole="transcript"] {{
        border: 1px solid {t.border};
        border-radius: {RADIUS_MEDIUM}px;
        padding: 10px;
    }}
    QPlainTextEdit[uiRole="chatInput"] {{
        border: 1px solid {t.border};
        border-radius: {RADIUS_MEDIUM}px;
        padding: 8px;
    }}
    QListWidget {{
        background-color: transparent;
        border: none;
        outline: none;
    }}
    QListWidget[uiRole="conversationList"] {{
        background-color: {t.sidebar};
        border: none;
        padding: 10px;
    }}
    QListWidget::item {{
        color: {t.text_secondary};
        border-radius: {RADIUS_SMALL}px;
        padding: 6px 8px;
    }}
    QListWidget::item:hover {{
        background-color: {t.elevated};
        color: {t.text};
    }}
    QListWidget::item:selected {{
        background-color: {t.accent_subtle};
        color: {t.text};
        border-left-width: 2px;
        border-left-style: solid;
        border-left-color: {t.accent};
    }}
    QPushButton {{
        background-color: {t.elevated};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: {RADIUS_MEDIUM}px;
        padding: 6px 12px;
    }}
    QPushButton:hover {{
        border-color: {t.accent};
    }}
    QPushButton:pressed {{
        background-color: {t.accent_subtle};
    }}
    QPushButton:disabled {{
        color: {t.text_muted};
        background-color: {t.surface};
        border-color: {t.border};
    }}
    QPushButton[role="primary"] {{
        background-color: {t.accent};
        color: {t.on_accent};
        border: 1px solid {t.accent};
    }}
    QPushButton[role="primary"]:hover {{
        background-color: {t.accent_hover};
        border-color: {t.accent_hover};
    }}
    QPushButton[role="primary"]:pressed {{
        background-color: {t.accent_pressed};
        border-color: {t.accent_pressed};
    }}
    QPushButton[role="primary"]:disabled {{
        background-color: {t.accent_subtle};
        color: {t.text_muted};
        border-color: {t.border};
    }}
    QPushButton[role="secondary"] {{
        background-color: {t.elevated};
        color: {t.text};
        border: 1px solid {t.border};
    }}
    QPushButton[role="secondary"]:hover {{
        background-color: {t.surface};
        border-color: {t.accent};
    }}
    QPushButton[role="ghost"] {{
        background-color: transparent;
        color: {t.text_secondary};
        border: 1px solid transparent;
    }}
    QPushButton[role="ghost"]:hover {{
        background-color: {t.elevated};
        color: {t.text};
    }}
    QPushButton[role="danger"], QPushButton[role="danger-outline"] {{
        background-color: transparent;
        color: {t.danger};
        border: 1px solid {t.danger};
    }}
    QPushButton[role="danger"]:hover,
    QPushButton[role="danger-outline"]:hover {{
        background-color: {t.accent_subtle};
    }}
    QCheckBox {{
        color: {t.text_secondary};
        spacing: 8px;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border: 1px solid {t.border};
        border-radius: 4px;
        background-color: {t.surface};
    }}
    QCheckBox::indicator:hover {{
        border-color: {t.accent};
    }}
    QCheckBox::indicator:checked {{
        background-color: {t.accent};
        border-color: {t.accent};
    }}
    QCheckBox[themedIndicator="true"] {{
        padding-left: {CHECK_TEXT_GAP}px;
        spacing: 0;
    }}
    QCheckBox[themedIndicator="true"]::indicator {{
        width: 0;
        height: 0;
        border: none;
        background-color: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background-color: {t.border};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{
        background-color: {t.text_muted};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background-color: {t.border};
        border-radius: 4px;
        min-width: 24px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background-color: {t.text_muted};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0;
    }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
    }}
    QToolTip {{
        background-color: {t.elevated};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: {RADIUS_SMALL}px;
        padding: 4px 8px;
    }}
    QMenu {{
        background-color: {t.elevated};
        color: {t.text};
        border: 1px solid {t.border};
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 16px;
        border-radius: {RADIUS_SMALL}px;
    }}
    QMenu::item:selected {{
        background-color: {t.accent_subtle};
        color: {t.text};
    }}
    QTableWidget {{
        background-color: {t.surface};
        alternate-background-color: {t.elevated};
        color: {t.text};
        border: 1px solid {t.border};
        border-radius: {RADIUS_MEDIUM}px;
        gridline-color: {t.border};
    }}
    QHeaderView::section {{
        background-color: {t.elevated};
        color: {t.text_secondary};
        border: none;
        padding: 6px 8px;
    }}
    """


def transcript_stylesheet(tokens: Tokens) -> str:
    """Build the QTextDocument stylesheet for transcript classes."""
    t = tokens
    return f"""
    body {{
        color: {t.text};
        font-size: {FONT_BODY}px;
    }}
    .friday-user {{
        color: {t.text_secondary};
        font-weight: 600;
    }}
    .friday-assistant {{
        color: {t.accent};
        font-weight: 600;
    }}
    .friday-tool {{
        color: {t.warning};
        font-weight: 600;
    }}
    .friday-error {{
        color: {t.danger};
        font-weight: 600;
    }}
    .friday-memory {{
        color: {t.text_secondary};
        font-weight: 600;
    }}
    .friday-speech {{
        color: {t.success};
        font-weight: 600;
    }}
    """


def repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property changes."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def set_ui_role(widget: QWidget, role: str) -> None:
    """Tag a widget with a structural role the stylesheet can target."""
    widget.setProperty("uiRole", role)
    if role in ("sidebar", "header", "footer", "composer"):
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    repolish(widget)


def set_role(widget: QWidget, role: str) -> None:
    """Tag a button with a visual role (primary, ghost, ...)."""
    if role not in WIDGET_ROLES:
        raise ThemeError(f"Unknown widget role {role!r}.")
    widget.setProperty("role", role)
    repolish(widget)


def set_voice_state(widget: QWidget, state: str) -> None:
    """Tag the voice status label with its current voice state."""
    if state not in VOICE_STATES:
        raise ThemeError(f"Unknown voice state {state!r}.")
    widget.setProperty("voiceState", state)
    repolish(widget)


def apply_theme(app: QApplication, mode: str = "system") -> Tokens:
    """Apply one token set to the application: style, palette, stylesheet."""
    tokens = resolve_tokens(app, mode)
    app.setStyle("Fusion")
    app.setPalette(build_palette(tokens))
    app.setStyleSheet(build_stylesheet(tokens))
    app.setProperty("fridayThemeMode", tokens.mode)
    return tokens


def apply_font() -> QFont:
    """Return the document font used by the transcript."""
    font = QFont()
    font.setFamilies(list(FONT_STACK))
    font.setPixelSize(FONT_BODY)
    return font


TOKENS_BY_MODE = {"dark": DARK, "light": LIGHT}


__all__ = [
    "CHECK_INDICATOR_SIZE",
    "CHECK_TEXT_GAP",
    "CHIP_HEIGHT",
    "CHIP_PADDING",
    "CONVERSATION_ITEM_HEIGHT",
    "DARK",
    "FONT_BODY",
    "FONT_CAPTION",
    "FONT_FAMILY_CSS",
    "FONT_SECONDARY",
    "FONT_STACK",
    "FONT_TITLE",
    "LIGHT",
    "RADII",
    "RADIUS_LARGE",
    "RADIUS_MEDIUM",
    "RADIUS_SMALL",
    "SELECTION_EDGE",
    "SPACING",
    "TOKENS_BY_MODE",
    "ThemeError",
    "Tokens",
    "VOICE_STATES",
    "WIDGET_ROLES",
    "apply_font",
    "apply_theme",
    "build_palette",
    "build_stylesheet",
    "detect_color_scheme",
    "repolish",
    "resolve_tokens",
    "set_role",
    "set_ui_role",
    "set_voice_state",
    "tokens_for_app",
    "transcript_stylesheet",
]
