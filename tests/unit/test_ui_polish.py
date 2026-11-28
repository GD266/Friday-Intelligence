"""Offscreen tests for the UI-4b polish pass.

Covers the header chips, the two-line conversation rows, the painted
checkbox indicator, transcript alignment, and bold runs around an
escaped ``<``.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPalette,
    QTextCursor,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyleOptionViewItem,
)

from friday.core.service import CoreService
from friday.memory.conversations import Conversation
from friday.memory.search import SearchResult
from friday.ui import main_window as main_window_module
from friday.ui.main_window import (
    CONVERSATION_TIME_ROLE,
    CONVERSATION_TITLE_ROLE,
    HEADER_HEIGHT,
    MainWindow,
    _relative_time,
)
from friday.ui.theme import (
    CHECK_INDICATOR_SIZE,
    CHIP_HEIGHT,
    CONVERSATION_ITEM_HEIGHT,
    FONT_BODY,
    FONT_CAPTION,
    SPACING_SM,
    SPACING_XS,
    apply_theme,
)
from friday.ui.transcript_render import markdown_document

OLD_TIMESTAMP = "2026-01-01T00:00:00+00:00"
LONG_TITLE = ("A very long conversation title " * 8)[:200]


@pytest.fixture(autouse=True)
def _restore_app(qt_app: QApplication):
    """Keep this module's theme changes from leaking into other tests."""
    palette = QPalette(qt_app.palette())
    sheet = qt_app.styleSheet()
    yield
    qt_app.setStyleSheet(sheet)
    qt_app.setPalette(palette)
    qt_app.processEvents()


def _window() -> MainWindow:
    return MainWindow(CoreService())


def _shown(window: MainWindow, width: int = 900, height: int = 700):
    window.resize(width, height)
    window.show()
    for _ in range(4):
        QApplication.processEvents()
    return window


def _close(window: MainWindow) -> None:
    window.close()
    window.deleteLater()
    QApplication.processEvents()


def _conversation(
    conversation_id: int, title: str, timestamp: str = OLD_TIMESTAMP
) -> Conversation:
    return Conversation(
        id=conversation_id,
        title=title,
        created_at=timestamp,
        updated_at=timestamp,
    )


def _pixels(image: QImage) -> bytes:
    return bytes(image.constBits())


# ---------------------------------------------------------------------------
# Header chips
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("width", [900, 1100], ids=["900", "1100"])
def test_header_chips_are_pills_centered_with_padding(
    qt_app: QApplication, width: int
) -> None:
    window = _shown(_window(), width)
    try:
        header = window._header
        assert header.height() == HEADER_HEIGHT
        center = header.height() / 2
        for name, text in (
            ("_status_label", "Core: running | Idle"),
            ("_facts_status_label", "Using 0 facts"),
        ):
            chip = getattr(window, name)
            assert chip.text() == text
            assert chip.property("chip") is True
            assert chip.height() <= 30
            assert chip.height() == CHIP_HEIGHT
            top = chip.mapTo(header, QPoint(0, 0)).y()
            assert top >= 8
            assert header.height() - (top + chip.height()) >= 8
            chip_center = top + chip.height() / 2
            assert abs(chip_center - center) <= 1
    finally:
        _close(window)


# ---------------------------------------------------------------------------
# Conversation list
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("width", [900, 1100], ids=["900", "1100"])
def test_conversation_list_never_shows_a_horizontal_scrollbar(
    qt_app: QApplication, width: int
) -> None:
    window = _shown(_window(), width, 600)
    try:
        window._on_conversations_loaded(
            [_conversation(1, LONG_TITLE)]
        )
        for _ in range(2):
            QApplication.processEvents()
        widget = window._conversation_list
        bar = widget.horizontalScrollBar()
        assert (
            widget.horizontalScrollBarPolicy()
            == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        assert bar.isVisible() is False
        assert bar.maximum() == 0
    finally:
        _close(window)


def _row_fonts(widget: QListWidget) -> tuple[QFont, QFont]:
    title_font = QFont(widget.font())
    title_font.setPixelSize(FONT_BODY)
    time_font = QFont(widget.font())
    time_font.setPixelSize(FONT_CAPTION)
    return title_font, time_font


def _row_time_rect(widget: QListWidget) -> QRect:
    title_font, time_font = _row_fonts(widget)
    title_height = QFontMetrics(title_font).height()
    time_height = QFontMetrics(time_font).height()
    top = SPACING_SM + title_height + SPACING_XS
    return QRect(0, top, widget.viewport().width(), time_height)


def _paint_row(window: MainWindow, title: str, relative: str) -> QImage:
    widget = window._conversation_list
    width = widget.viewport().width()
    image = QImage(width, CONVERSATION_ITEM_HEIGHT, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    item = QListWidgetItem(f"{title}   {relative}")
    item.setData(CONVERSATION_TITLE_ROLE, title)
    item.setData(CONVERSATION_TIME_ROLE, relative)
    widget.addItem(item)
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, width, CONVERSATION_ITEM_HEIGHT)
    option.font = widget.font()
    option.state = QStyle.StateFlag.State_Enabled
    painter = QPainter(image)
    try:
        widget.itemDelegate().paint(
            painter, option, widget.model().index(widget.count() - 1, 0)
        )
    finally:
        painter.end()
    return image


def _alpha_pixels(image: QImage, rect: QRect) -> int:
    return sum(
        1
        for y in range(rect.top(), rect.bottom() + 1)
        for x in range(rect.left(), rect.right() + 1)
        if image.pixelColor(x, y).alpha() > 0
    )


def test_long_title_is_elided_and_its_time_stays_visible(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 900, 600)
    try:
        widget = window._conversation_list
        title_font, _ = _row_fonts(widget)
        available = widget.viewport().width() - 2 * SPACING_SM
        elided = QFontMetrics(title_font).elidedText(
            LONG_TITLE, Qt.TextElideMode.ElideRight, available
        )
        assert elided != LONG_TITLE
        assert elided.endswith("\u2026")

        rendered = _paint_row(window, LONG_TITLE, "just now")
        expected = _paint_row(window, elided, "just now")
        assert _pixels(rendered) == _pixels(expected)

        time_rect = _row_time_rect(widget)
        assert _alpha_pixels(rendered, time_rect) > 0
    finally:
        _close(window)


def test_time_renders_at_the_same_x_for_short_and_long_titles(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 900, 600)
    try:
        widget = window._conversation_list
        short = _paint_row(window, "Short", "just now")
        long = _paint_row(window, LONG_TITLE, "just now")
        time_rect = _row_time_rect(widget)
        assert _alpha_pixels(short, time_rect) > 0
        assert _pixels(short.copy(time_rect)) == _pixels(long.copy(time_rect))
    finally:
        _close(window)


def test_conversation_and_search_item_text_is_unchanged(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        relative = _relative_time(OLD_TIMESTAMP)
        window._on_conversations_loaded(
            [_conversation(3, "Shopping list")]
        )
        item = window._conversation_list.item(0)
        assert item.text() == f"Shopping list   {relative}"
        assert item.data(CONVERSATION_TITLE_ROLE) == "Shopping list"
        assert item.data(CONVERSATION_TIME_ROLE) == relative

        window._search_box.setText("tea")
        result = SearchResult(
            conversation_id=3,
            conversation_title="Shopping list",
            message_id=9,
            role="user",
            snippet="tea and milk",
            created_at=OLD_TIMESTAMP,
        )
        window._on_search_results([result])
        window._search_timer.stop()
        search_item = window._conversation_list.item(0)
        assert search_item.text() == (
            f"Shopping list\ntea and milk   {relative}"
        )
        assert search_item.data(CONVERSATION_TITLE_ROLE) == "Shopping list"
        assert search_item.data(CONVERSATION_TIME_ROLE) == relative
    finally:
        _close(window)


def test_list_selection_and_context_menu_still_work(
    qt_app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _shown(_window(), 1100, 700)
    try:
        window._on_conversations_loaded(
            [_conversation(5, "Sidebar chat")]
        )
        opened: list[int] = []
        window._core.open_conversation = lambda cid: opened.append(cid)
        item = window._conversation_list.item(0)
        window._conversation_list.itemClicked.emit(item)
        assert opened == [5]

        shown_menus: list = []

        class RecordingMenu(main_window_module.QMenu):
            def exec(self, *args, **kwargs):
                shown_menus.append(self)
                return None

        monkeypatch.setattr(main_window_module, "QMenu", RecordingMenu)
        point = window._conversation_list.visualItemRect(item).center()
        window._on_conversation_context_menu(point)
        assert len(shown_menus) == 1
        assert [action.text() for action in shown_menus[0].actions()] == [
            "Rename",
            "Delete",
        ]
    finally:
        _close(window)


# ---------------------------------------------------------------------------
# Checkbox
# ---------------------------------------------------------------------------
def _indicator_box(checkbox) -> QRect:
    size = CHECK_INDICATOR_SIZE
    return QRect(0, (checkbox.height() - size) // 2, size, size)


def _color_count(image: QImage, rect: QRect, color: str) -> int:
    wanted = QColor(color).name().lower()
    return sum(
        1
        for y in range(rect.top(), rect.bottom() + 1)
        for x in range(rect.left(), rect.right() + 1)
        if image.pixelColor(x, y).name().lower() == wanted
    )


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_checkbox_paints_a_check_mark_in_both_themes(
    qt_app: QApplication, mode: str
) -> None:
    tokens = apply_theme(qt_app, mode)
    window = _shown(_window(), 900, 700)
    try:
        checkbox = window._speak_checkbox
        checkbox.setChecked(False)
        QApplication.processEvents()
        unchecked = checkbox.grab().toImage()
        checkbox.setChecked(True)
        QApplication.processEvents()
        checked = checkbox.grab().toImage()

        assert _pixels(unchecked) != _pixels(checked)
        box = _indicator_box(checkbox)
        assert _color_count(unchecked, box, tokens.accent) == 0
        assert _color_count(checked, box, tokens.accent) > 0
        assert _color_count(checked, box, tokens.on_accent) > 0
    finally:
        _close(window)


def test_checkbox_disabled_and_focused_states_differ(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 900, 700)
    try:
        checkbox = window._speak_checkbox
        checkbox.setChecked(True)
        QApplication.processEvents()
        enabled = checkbox.grab().toImage()

        checkbox.setEnabled(False)
        QApplication.processEvents()
        disabled = checkbox.grab().toImage()
        assert _pixels(disabled) != _pixels(enabled)

        checkbox.setEnabled(True)
        checkbox.setFocus(Qt.FocusReason.OtherFocusReason)
        QApplication.processEvents()
        assert checkbox.hasFocus() is True
        focused = checkbox.grab().toImage()
        assert _pixels(focused) != _pixels(enabled)

        checkbox.clearFocus()
        QApplication.processEvents()
        assert _pixels(checkbox.grab().toImage()) != _pixels(focused)
    finally:
        _close(window)


def test_checkbox_click_and_space_toggle_it(
    qt_app: QApplication,
) -> None:
    window = _shown(_window(), 900, 700)
    try:
        checkbox = window._speak_checkbox
        text = checkbox.text()
        tooltip = checkbox.toolTip()
        checkbox.setChecked(False)
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton)
        assert checkbox.isChecked() is True
        QTest.keyClick(checkbox, Qt.Key.Key_Space)
        assert checkbox.isChecked() is False
        assert checkbox.text() == text == "Speak replies"
        assert checkbox.toolTip() == tooltip
    finally:
        _close(window)


# ---------------------------------------------------------------------------
# Transcript alignment
# ---------------------------------------------------------------------------
TRANSCRIPT_TEXT = (
    "A paragraph of text that is long enough to wrap several times so "
    "the left edge can be measured reliably at this width.\n\n"
    "- A bullet item with enough words to measure\n\n"
    "```python\ncode_line = 1\n```"
)


def _aligned_transcript(window: MainWindow) -> None:
    window._append_user("a user message")
    window._begin_assistant()
    window._append_token(TRANSCRIPT_TEXT)
    window._on_message_done(TRANSCRIPT_TEXT)
    window._append_tool_started("run", "arg")
    for _ in range(8):
        QApplication.processEvents()
    document = window._transcript.document()
    document.documentLayout().documentSize()


def _block_starting_with(window: MainWindow, prefix: str):
    block = window._transcript.document().begin()
    while block.isValid():
        if block.text().startswith(prefix):
            return block
        block = block.next()
    raise AssertionError(f"block starting with {prefix!r} not found")


def _text_left(window: MainWindow, block) -> int:
    return window._transcript.cursorRect(QTextCursor(block)).left()


def _band_pixels(window: MainWindow, image: QImage, block, color: str):
    y = window._transcript.cursorRect(QTextCursor(block)).center().y()
    wanted = QColor(color).rgb()
    return [x for x in range(image.width()) if image.pixel(x, y) == wanted]


@pytest.mark.parametrize("width", [900, 1100], ids=["900", "1100"])
def test_transcript_left_edges_align(
    qt_app: QApplication, width: int
) -> None:
    window = _shown(_window(), width, 720 if width == 1100 else 600)
    try:
        _aligned_transcript(window)
        paragraph = _block_starting_with(window, "FRIDAY: A paragraph")
        bullet = _block_starting_with(window, "A bullet item")
        code = _block_starting_with(window, "code_line = 1")
        user = _block_starting_with(window, "You: a user message")

        paragraph_x = _text_left(window, paragraph)
        assert abs(_text_left(window, user) - paragraph_x) <= 1
        assert abs(_text_left(window, code) - paragraph_x) <= 1
        bullet_offset = _text_left(window, bullet) - paragraph_x
        assert 0 <= bullet_offset <= 24
    finally:
        _close(window)


@pytest.mark.parametrize("width", [900, 1100], ids=["900", "1100"])
def test_user_tool_and_code_bands_fill_the_text_column(
    qt_app: QApplication, width: int
) -> None:
    apply_theme(qt_app, "dark")
    window = _shown(_window(), width, 720 if width == 1100 else 600)
    try:
        _aligned_transcript(window)
        edit = window._transcript
        document = edit.document()
        margin = int(document.documentMargin())
        image = edit.viewport().grab().toImage()
        tokens = window._tokens

        for prefix, color in (
            ("You: a user message", tokens.elevated),
            ("Tool: run(arg)", tokens.accent_subtle),
            ("code_line = 1", tokens.elevated),
        ):
            block = _block_starting_with(window, prefix)
            xs = _band_pixels(window, image, block, color)
            assert xs, prefix
            assert min(xs) <= margin + 1, prefix
            assert max(xs) >= image.width() - margin - 2, prefix
    finally:
        _close(window)


# ---------------------------------------------------------------------------
# Bold runs around an escaped angle bracket
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("sample", "plain", "span", "attribute"),
    [
        (
            "**List<int>** in C# is",
            "List<int> in C# is",
            "List<int>",
            "weight",
        ),
        (
            "**Dictionary<string, int>** works",
            "Dictionary<string, int> works",
            "Dictionary<string, int>",
            "weight",
        ),
        ("*a<b* c", "a<b c", "a<b", "italic"),
    ],
    ids=["bold-list", "bold-dictionary", "italic"],
)
def test_emphasis_run_covers_the_escaped_angle_bracket(
    qt_app: QApplication,
    sample: str,
    plain: str,
    span: str,
    attribute: str,
) -> None:
    document = markdown_document(sample, apply_theme(qt_app, "dark"))
    block = document.firstBlock()
    assert block.text() == plain
    assert "\\" not in block.text()

    start = block.text().index(span)
    stop = start + len(span)
    for offset in range(start, stop):
        cursor = QTextCursor(document)
        cursor.setPosition(block.position() + offset)
        char_format = cursor.charFormat()
        if attribute == "weight":
            assert char_format.fontWeight() >= 700, block.text()[offset]
        else:
            assert char_format.fontItalic() is True, block.text()[offset]

    bracket = block.text().index("<")
    cursor = QTextCursor(document)
    cursor.setPosition(block.position() + bracket)
    assert cursor.charFormat().isAnchor() is False


def test_underscore_emphasis_stays_literal(
    qt_app: QApplication,
) -> None:
    # Qt's markdown parser does not treat __...__ as strong emphasis.
    document = markdown_document("__x<y__ z", apply_theme(qt_app, "dark"))
    block = document.firstBlock()
    assert block.text() == "x<y z"
    assert "\\" not in block.text()
    for offset in range(len(block.text())):
        cursor = QTextCursor(document)
        cursor.setPosition(block.position() + offset)
        assert cursor.charFormat().fontWeight() < 700
