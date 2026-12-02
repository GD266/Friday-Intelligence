"""Offscreen tests for the UI-2 layout restructure."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from friday.config.settings import AppSettings, ProviderSettings, Settings
from friday.core.service import CoreService
from friday.memory.conversations import Conversation
from friday.ui import theme
from friday.ui.main_window import (
    HEADER_HEIGHT,
    INPUT_MAX_LINES,
    SIDEBAR_WIDTH,
    MainWindow,
    composer_input_height,
    reading_column_margin,
)
from friday.ui.voice_input import VoiceInputResult

PARENTS = [
    ("_wordmark_label", "_header"),
    ("_sidebar_toggle_button", "_header"),
    ("_status_label", "_header"),
    ("_facts_status_label", "_header"),
    ("_model_label", "_header"),
    ("_memory_button", "_header"),
    ("_tools_button", "_header"),
    ("_ping_button", "_header"),
    ("_new_chat_button", "_sidebar"),
    ("_search_box", "_sidebar"),
    ("_conversation_list", "_sidebar"),
    ("_input", "_composer"),
    ("_speak_checkbox", "_composer"),
    ("_stop_speaking_button", "_composer"),
    ("_voice_button", "_composer"),
    ("_stop_button", "_composer"),
    ("_send_button", "_composer"),
    ("_voice_status_label", "_footer"),
    ("_output_label", "_footer"),
]


def _window(*, debug: bool | None = None, model: str | None = None):
    parts: dict = {}
    if debug is not None:
        parts["app"] = AppSettings(debug=debug)
    if model is not None:
        parts["provider"] = ProviderSettings(model=model)
    settings = Settings(**parts) if parts else None
    return MainWindow(CoreService(settings=settings))


def _shown(window: MainWindow, width: int, height: int) -> MainWindow:
    window.resize(width, height)
    window.show()
    QApplication.processEvents()
    return window


def _close(window: MainWindow) -> None:
    window.close()
    window.deleteLater()
    QApplication.processEvents()


def _layout_widgets(layout) -> list:
    widgets = []
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget = item.widget()
        if widget is not None:
            widgets.append(widget)
        child = item.layout()
        if child is not None:
            widgets.extend(_layout_widgets(child))
    return widgets


def _window_layout_widgets(window: MainWindow) -> list:
    central = window.centralWidget()
    assert central is not None
    root = central.layout()
    assert root is not None
    widgets = list(_layout_widgets(root))
    index = 0
    while index < len(widgets):
        child_layout = widgets[index].layout()
        if child_layout is not None:
            widgets.extend(_layout_widgets(child_layout))
        index += 1
    return widgets


def _rect_inside_window(window: MainWindow, widget) -> bool:
    origin = widget.mapTo(window, QPoint(0, 0))
    width = widget.width()
    height = widget.height()
    return (
        width > 0
        and height > 0
        and origin.x() >= 0
        and origin.y() >= 0
        and origin.x() + width <= window.width()
        and origin.y() + height <= window.height()
    )


@pytest.mark.parametrize(
    ("widget_name", "parent_name"),
    PARENTS,
    ids=[row[0].lstrip("_") for row in PARENTS],
)
def test_moved_widgets_have_intended_parent(
    qt_app: QApplication, widget_name: str, parent_name: str
) -> None:
    window = _window()
    try:
        widget = getattr(window, widget_name)
        assert widget.parent() is getattr(window, parent_name)
    finally:
        _close(window)


def test_ping_button_is_not_in_any_layout(qt_app: QApplication) -> None:
    window = _window()
    try:
        assert window._ping_button not in _window_layout_widgets(window)
    finally:
        _close(window)


def test_ping_button_is_hidden_without_debug(qt_app: QApplication) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        assert window._ping_button.isVisible() is False
    finally:
        _close(window)


def test_ping_button_is_shown_with_debug(qt_app: QApplication) -> None:
    window = _shown(_window(debug=True), 1100, 720)
    try:
        assert window._ping_button.isVisible() is True
    finally:
        _close(window)


def test_ping_handler_still_works(qt_app: QApplication) -> None:
    window = _window()
    try:
        sent: list[str] = []
        window._core.send_ping = lambda request_id: sent.append(request_id)
        window._on_ping_clicked()
        assert sent == ["ui-ping"]
        assert window._output_label.text() == "Sent ping..."
    finally:
        _close(window)


def test_ctrl_b_shortcut_hides_and_shows_the_sidebar(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        assert window._sidebar.isVisible() is True
        window._sidebar_shortcut.activated.emit()
        QApplication.processEvents()
        assert window._sidebar.isVisible() is False
        window._sidebar_shortcut.activated.emit()
        QApplication.processEvents()
        assert window._sidebar.isVisible() is True
    finally:
        _close(window)


def test_sidebar_toggle_button_hides_and_shows_the_sidebar(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        window._sidebar_toggle_button.click()
        QApplication.processEvents()
        assert window._sidebar.isVisible() is False
        window._sidebar_toggle_button.click()
        QApplication.processEvents()
        assert window._sidebar.isVisible() is True
    finally:
        _close(window)


def test_sidebar_width_is_restored_after_reopening(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        assert window._sidebar.width() == SIDEBAR_WIDTH
        window._sidebar_shortcut.activated.emit()
        QApplication.processEvents()
        window._sidebar_shortcut.activated.emit()
        QApplication.processEvents()
        assert window._sidebar.width() == SIDEBAR_WIDTH
        assert window._sidebar.minimumWidth() == 200
    finally:
        _close(window)


def test_conversation_list_stays_functional_in_the_sidebar(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        opened: list[int] = []
        window._core.open_conversation = lambda cid: opened.append(cid)
        conversation = Conversation(
            id=5,
            title="Sidebar chat",
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )
        window._on_conversations_loaded([conversation])
        item = window._conversation_list.item(0)
        window._conversation_list.itemClicked.emit(item)
        assert opened == [5]
    finally:
        _close(window)


def test_input_grows_from_one_to_six_lines(qt_app: QApplication) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        heights = []
        for lines in (1, 3, INPUT_MAX_LINES):
            window._input.setPlainText("\n".join("x" * 1 for _ in range(lines)))
            QApplication.processEvents()
            heights.append(window._input.height())
        assert heights[0] < heights[1] < heights[2]
        assert heights[2] > heights[0]
    finally:
        _close(window)


def test_input_height_is_clamped_at_six_lines(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        window._input.setPlainText("\n".join("x" for _ in range(6)))
        QApplication.processEvents()
        six_line_height = window._input.height()
        window._input.setPlainText("\n".join("x" for _ in range(14)))
        QApplication.processEvents()
        assert window._input.height() == six_line_height
    finally:
        _close(window)


def test_input_scrolls_past_six_lines(qt_app: QApplication) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        window._input.setPlainText("\n".join("x" for _ in range(14)))
        QApplication.processEvents()
        assert window._input.verticalScrollBar().maximum() > 0
    finally:
        _close(window)


def test_enter_sends_and_shift_enter_inserts_a_newline(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        sent: list[str] = []
        window._core.chat_send = lambda text: sent.append(text)
        window._input.setFocus()
        QTest.keyClicks(window._input, "hello")
        QTest.keyClick(window._input, Qt.Key.Key_Return)
        QApplication.processEvents()
        assert sent == ["hello"]
        assert window._input.toPlainText() == ""

        QTest.keyClicks(window._input, "line")
        QTest.keyClick(
            window._input,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ShiftModifier,
        )
        QApplication.processEvents()
        assert window._input.toPlainText() == "line\n"
        assert sent == ["hello"]
    finally:
        _close(window)


def test_composer_focus_property_toggles(qt_app: QApplication) -> None:
    window = _window()
    try:
        assert window._composer.property("focused") is False
        window._composer_filter.eventFilter(
            window._input, QFocusEvent(QEvent.Type.FocusIn)
        )
        assert window._composer.property("focused") is True
        window._composer_filter.eventFilter(
            window._input, QFocusEvent(QEvent.Type.FocusOut)
        )
        assert window._composer.property("focused") is False
    finally:
        _close(window)


def test_voice_dictation_appends_without_sending(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        sent: list[str] = []
        window._core.chat_send = lambda text: sent.append(text)
        result = VoiceInputResult(
            text="dictated words",
            language="en",
            language_probability=0.9,
            duration_seconds=1.0,
            duration_after_vad_seconds=0.9,
            segment_count=1,
            captured_seconds=1.1,
            peak=0.4,
            rms_dbfs=-20.0,
        )
        window._on_voice_result(result)
        assert window._input.toPlainText() == "dictated words"
        assert sent == []
    finally:
        _close(window)


def test_empty_state_is_visible_on_a_fresh_window(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        assert window._empty_state.isVisible() is True
        assert window._hero_greeting.text() != ""
        assert window._hero_hint.text() == (
            "Type below, or press Record voice to dictate."
        )
    finally:
        _close(window)


def test_empty_state_hides_after_the_first_message(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        window._append_user("hello")
        QApplication.processEvents()
        assert window._empty_state.isVisible() is False
    finally:
        _close(window)


def test_empty_state_returns_after_new_chat(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1100, 720)
    try:
        window._append_user("hello")
        window._on_conversation_opened(0, [])
        QApplication.processEvents()
        assert window._empty_state.isVisible() is True
    finally:
        _close(window)


def test_empty_state_is_mouse_transparent(qt_app: QApplication) -> None:
    window = _window()
    try:
        assert window._empty_state.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
    finally:
        _close(window)


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (700, 24),
        (820, 24),
        (900, 40),
        (1100, 140),
        (1600, 390),
    ],
    ids=["narrow", "exactly-820", "900", "1100", "1600"],
)
def test_reading_column_margin_table(width: int, expected: int) -> None:
    assert reading_column_margin(width) == expected


def test_reading_column_margin_has_a_24_pixel_floor() -> None:
    assert reading_column_margin(0) == 24
    assert reading_column_margin(500) == 24


def test_transcript_uses_the_reading_column_margins(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 1600, 900)
    try:
        margins = window._transcript.viewportMargins()
        expected = reading_column_margin(window._transcript.width())
        assert margins.left() == expected
        assert margins.right() == expected
        assert margins.left() >= 24
    finally:
        _close(window)


@pytest.mark.parametrize(
    ("width", "height"),
    [(900, 600), (1100, 720), (1600, 900)],
    ids=["900x600", "1100x720", "1600x900"],
)
def test_geometry_keeps_key_widgets_visible(
    qt_app: QApplication, width: int, height: int
) -> None:
    window = _shown(_window(), width, height)
    try:
        assert window._header.height() == HEADER_HEIGHT
        compose_y = window._composer.mapTo(window, QPoint(0, 0)).y()
        transcript_y = window._transcript.mapTo(window, QPoint(0, 0)).y()
        assert compose_y >= transcript_y + window._transcript.height()

        for widget in (
            window._send_button,
            window._voice_button,
            window._input,
            window._conversation_list,
            window._transcript,
        ):
            assert _rect_inside_window(window, widget), widget.objectName()
        if width == 900:
            assert window._transcript.width() > 400
    finally:
        _close(window)


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_new_surfaces_use_token_colours(mode: str) -> None:
    tokens = theme.DARK if mode == "dark" else theme.LIGHT
    sheet = theme.build_stylesheet(tokens)
    for selector, colour in (
        ('QFrame[uiRole="header"]', tokens.window),
        ('QFrame[uiRole="composer"]', tokens.surface),
        ('QWidget[uiRole="footer"]', tokens.window),
        ('QLabel[chip="true"]', tokens.elevated),
        ('QLabel[uiRole="wordmark"]', tokens.text),
        ('QLabel[uiRole="empty"]', tokens.text_muted),
    ):
        start = sheet.index(selector)
        block = sheet[start:]
        assert colour in block[:400], selector


def test_composer_input_height_clamps_between_one_and_six() -> None:
    line = 14
    frame = 10
    assert composer_input_height(0, line, frame) == line + frame
    assert composer_input_height(line, line, frame) == line + frame
    assert (
        composer_input_height(line * INPUT_MAX_LINES, line, frame)
        == line * INPUT_MAX_LINES + frame
    )
    assert (
        composer_input_height(line * 40, line, frame)
        == line * INPUT_MAX_LINES + frame
    )
