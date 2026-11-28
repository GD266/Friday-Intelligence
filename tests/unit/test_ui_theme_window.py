"""Offscreen window inventory, roles, voice state, and dialogs per theme."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from friday.core.service import CoreService
from friday.ui.confirm_dialog import ConfirmDialog
from friday.ui.main_window import MainWindow
from friday.ui.theme import apply_theme

WIDGET_TEXTS = {
    "_status_label": ("QLabel", "Core: running | Idle"),
    "_facts_status_label": ("QLabel", "Using 0 facts"),
    "_output_label": ("QLabel", "Output will appear here..."),
    "_send_button": ("QPushButton", "Send"),
    "_stop_button": ("QPushButton", "Stop"),
    "_speak_checkbox": ("ThemedCheckBox", "Speak replies"),
    "_stop_speaking_button": ("QPushButton", "Stop speaking"),
    "_voice_button": ("QPushButton", "Record voice"),
    "_voice_status_label": ("QLabel", "Voice: idle"),
    "_new_chat_button": ("QPushButton", "New chat"),
    "_memory_button": ("QPushButton", "Memory"),
    "_tools_button": ("QPushButton", "Tools"),
    "_ping_button": ("QPushButton", "Ping core"),
    "_search_box": ("QLineEdit", ""),
    "_input": ("ChatInput", ""),
}

PLACEHOLDERS = {
    "_search_box": "Search chats...",
    "_input": (
        "Type a message... (Enter sends, Shift+Enter adds a newline)"
    ),
}

VOICE_STATES = [
    ("idle", "Voice: idle", "Record voice"),
    ("recording", "Voice: listening...", "Stop & transcribe"),
    ("processing", "Voice: transcribing...", "Cancel transcription"),
    ("completed", "Voice: ready - edit and send", "Record again"),
    ("error", "Voice: error - try again", "Try again"),
]


@pytest.fixture
def restored_app(qt_app: QApplication):
    palette = QPalette(qt_app.palette())
    sheet = qt_app.styleSheet()
    yield qt_app
    qt_app.setStyleSheet(sheet)
    qt_app.setPalette(palette)
    qt_app.processEvents()


def _widget_text(widget) -> str:
    if hasattr(widget, "text"):
        return widget.text()
    return widget.toPlainText()


def _block_color(window: MainWindow, index: int) -> str:
    document = window._transcript.document()
    block = document.findBlockByNumber(index)
    fragment = block.begin().fragment()
    return fragment.charFormat().foreground().color().name().lower()


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_window_inventory_is_unchanged(
    restored_app: QApplication, mode: str
) -> None:
    expected = apply_theme(restored_app, mode)
    window = MainWindow(CoreService())
    try:
        assert window._tokens is expected
        for name, (class_name, text) in WIDGET_TEXTS.items():
            widget = getattr(window, name)
            assert type(widget).__name__ == class_name
            assert _widget_text(widget) == text
        for name, placeholder in PLACEHOLDERS.items():
            assert getattr(window, name).placeholderText() == placeholder
        assert window._input.toPlainText() == ""
        assert window._transcript.toPlainText() == ""
        assert window.windowTitle() == "FRIDAY 2.0"
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_window_roles_and_icons(
    restored_app: QApplication, mode: str
) -> None:
    apply_theme(restored_app, mode)
    window = MainWindow(CoreService())
    try:
        assert window._send_button.property("role") == "primary"
        for name in (
            "_stop_speaking_button",
            "_voice_button",
            "_new_chat_button",
            "_memory_button",
            "_tools_button",
        ):
            assert getattr(window, name).property("role") == "secondary"
        assert window._stop_button.property("role") == "danger-outline"
        assert window._ping_button.property("role") == "ghost"
        assert window._voice_status_label.property("voiceState") == "idle"
        for name in (
            "_send_button",
            "_stop_button",
            "_stop_speaking_button",
            "_voice_button",
            "_new_chat_button",
            "_memory_button",
            "_tools_button",
        ):
            assert not getattr(window, name).icon().isNull()
    finally:
        window.close()
        window.deleteLater()


def test_existing_tooltips_are_unchanged(qt_app: QApplication) -> None:
    window = MainWindow(CoreService())
    try:
        assert window._voice_button.toolTip() == (
            "Record speech and insert the recognized text into the message "
            "box. Review and edit it before sending."
        )
        assert window._voice_status_label.toolTip() == (
            "Voice input only fills the message box; it never sends or runs "
            "commands automatically."
        )
        assert "Session setting" in window._speak_checkbox.toolTip()
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize(
    ("state", "label", "button_text"),
    VOICE_STATES,
    ids=[row[0] for row in VOICE_STATES],
)
def test_voice_state_property_follows_voice_state(
    qt_app: QApplication, state: str, label: str, button_text: str
) -> None:
    window = MainWindow(CoreService())
    try:
        window._on_voice_state_changed(state)
        assert window._voice_status_label.property("voiceState") == state
        assert window._voice_status_label.text() == label
        assert window._voice_button.text() == button_text
        assert not window._voice_button.icon().isNull()
    finally:
        window.close()
        window.deleteLater()


def test_recording_voice_state_uses_the_accent_icon(
    qt_app: QApplication,
) -> None:
    window = MainWindow(CoreService())
    try:
        window._on_voice_state_changed("recording")
        assert window._voice_button.property("role") == "secondary"
        assert window._voice_status_label.property("voiceState") == (
            "recording"
        )
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_transcript_prefix_text_is_unchanged(
    restored_app: QApplication, mode: str
) -> None:
    apply_theme(restored_app, mode)
    window = MainWindow(CoreService())
    try:
        window._append_user("hello")
        window._begin_assistant()
        window._append_token("partial answer")
        assert window._transcript.toPlainText() == (
            "You: hello\nFRIDAY: partial answer"
        )
    finally:
        window.close()
        window.deleteLater()


def test_transcript_labels_use_token_colours(
    qt_app: QApplication,
) -> None:
    window = MainWindow(CoreService())
    try:
        window._append_user("hello")
        window._begin_assistant()
        window._append_error("Boom", "something broke")
        assert _block_color(window, 0) == window._tokens.text_secondary.lower()
        assert _block_color(window, 1) == window._tokens.accent.lower()
        assert _block_color(window, 2) == window._tokens.danger.lower()
        assert window._transcript.toPlainText() == (
            "You: hello\nFRIDAY: \nError [Boom]: something broke"
        )
    finally:
        window.close()
        window.deleteLater()


def test_transcript_notices_keep_their_text(qt_app: QApplication) -> None:
    window = MainWindow(CoreService())
    try:
        window._append_notice("Facts (1):\n1. tea")
        window._append_notice("Speech skipped.", kind="speech")
        assert window._transcript.toPlainText() == (
            "Memory: Facts (1):\n1. tea\nMemory: Speech skipped."
        )
    finally:
        window.close()
        window.deleteLater()


def test_confirm_dialog_deny_is_still_the_default(
    qt_app: QApplication,
) -> None:
    dialog = ConfirmDialog("open_app", "Open the app", "{}")
    try:
        assert dialog._deny_button.text() == "Deny"
        assert dialog._deny_button.isDefault() is True
        assert dialog._deny_button.autoDefault() is True
        assert dialog._approve_button.text() == "Approve"
        assert dialog._approve_button.isDefault() is False
        assert dialog._approve_button.autoDefault() is False
        assert dialog._deny_button.property("role") == "primary"
        assert dialog._approve_button.property("role") == "secondary"
    finally:
        dialog.deleteLater()


def test_dialogs_receive_the_light_palette(
    restored_app: QApplication,
) -> None:
    tokens = apply_theme(restored_app, "light")
    dialog = ConfirmDialog("tool", "desc", "{}")
    try:
        window = dialog.palette().color(QPalette.ColorRole.Window)
        assert window.name().lower() == tokens.window.lower()
    finally:
        dialog.deleteLater()


def test_enabled_states_are_unchanged(qt_app: QApplication) -> None:
    window = MainWindow(CoreService())
    try:
        assert window._send_button.isEnabled() is True
        assert window._stop_button.isEnabled() is False
        assert window._stop_speaking_button.isEnabled() is False
        assert window._voice_button.isEnabled() is False
        assert window._speak_checkbox.isChecked() is False
    finally:
        window.close()
        window.deleteLater()
