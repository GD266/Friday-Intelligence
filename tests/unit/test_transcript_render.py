"""Transcript rendering: fences, sanitising, streaming, copy, and themes."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QPalette,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from friday.core.service import CoreService
from friday.memory.conversations import (
    STATUS_COMPLETE,
    STATUS_INCOMPLETE,
    StoredMessage,
)
from friday.ui.main_window import MainWindow
from friday.ui.theme import DARK, LIGHT, apply_theme
from friday.ui.transcript_render import (
    COPY_SCHEME,
    HEADING_PROPERTY,
    CodeRegistry,
    GuardedDocument,
    markdown_document,
    split_segments,
)

HOSTILE = [
    "[a](http://x)",
    "[a](javascript:alert(1))",
    "![i](file:///C:/Windows/win.ini)",
    "![i](http://x/a.png)",
    'raw <a href="http://x">t</a>',
    '<img src="file:///C:/x.png">',
    "<script>alert(1)</script>",
    '<a href="http://y" onclick="evil()" style="color:red">z</a>',
]


@pytest.fixture(autouse=True)
def _restore_app(qt_app: QApplication):
    """Keep this module's theme changes from leaking into other tests."""
    palette = QPalette(qt_app.palette())
    sheet = qt_app.styleSheet()
    yield
    qt_app.setStyleSheet(sheet)
    qt_app.setPalette(palette)
    qt_app.processEvents()


class FakeTimer(QObject):
    """Stands in for the 80 ms single-shot render timer."""

    timeout = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.starts = 0
        self.stops = 0

    def start(self) -> None:
        self.starts += 1

    def stop(self) -> None:
        self.stops += 1

    def fire(self) -> None:
        self.timeout.emit()


def _document_texts(document: QTextDocument) -> list[str]:
    texts = []
    block = document.begin()
    while block.isValid():
        texts.append(block.text())
        block = block.next()
    return texts


def _anchors(document: QTextDocument) -> list[tuple[str, str]]:
    found = []
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.charFormat().isAnchor():
                found.append(
                    (fragment.text(), fragment.charFormat().anchorHref())
                )
            iterator += 1
        block = block.next()
    return found


def _images(document: QTextDocument) -> list[str]:
    found = []
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.charFormat().isImageFormat():
                found.append(fragment.text())
            iterator += 1
        block = block.next()
    return found


def _fragments(document: QTextDocument):
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid():
                yield block, fragment
            iterator += 1
        block = block.next()


def _window(mode: str = "dark") -> MainWindow:
    apply_theme(QApplication.instance(), mode)
    return MainWindow(CoreService())


def _fake_stream(window: MainWindow) -> FakeTimer:
    timer = FakeTimer()
    window._stream._timer = timer
    timer.timeout.connect(window._stream._flush)
    return timer


def _copy_point(window: MainWindow, needle: str = "Copy"):
    block = window._transcript.document().begin()
    while block.isValid():
        text = block.text()
        if needle in text:
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + text.index(needle) + 1)
            return window._transcript.cursorRect(cursor).center()
        block = block.next()
    raise AssertionError("anchor not found")


def _click(window: MainWindow, point) -> None:
    QTest.mouseClick(
        window._transcript.viewport(), Qt.MouseButton.LeftButton, pos=point
    )
    QApplication.processEvents()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain text", [("md", "plain text")]),
        (
            "```\ncode\n```",
            [("code", "", "code", True)],
        ),
        (
            "```python\nx = 1\n```",
            [("code", "python", "x = 1", True)],
        ),
        (
            "~~~\ncode\n~~~",
            [("code", "", "code", True)],
        ),
        (
            "```\nstill open",
            [("code", "", "still open", False)],
        ),
        (
            "````\n```\ninner\n````",
            [("code", "", "```\ninner", True)],
        ),
        (
            "```\na\n```\n```\nb\n```",
            [
                ("code", "", "a", True),
                ("code", "", "b", True),
            ],
        ),
        ("```\n```", [("code", "", "", True)]),
        (
            "before\n```js\nx\n```\nafter",
            [
                ("md", "before"),
                ("code", "js", "x", True),
                ("md", "after"),
            ],
        ),
    ],
    ids=[
        "plain",
        "fence",
        "language",
        "tilde",
        "unclosed",
        "longer-closing",
        "back-to-back",
        "empty",
        "surrounding-text",
    ],
)
def test_split_segments(text: str, expected: list) -> None:
    assert split_segments(text) == expected


def test_paragraph_first_reply_keeps_the_prefix_inline(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("hello **world**")
        window._stream.finish()
        assert window._transcript.toPlainText() == "FRIDAY: hello world"
        assert window._transcript.document().firstBlock().text() == (
            "FRIDAY: hello world"
        )
    finally:
        window.close()
        window.deleteLater()


def test_list_first_reply_puts_the_prefix_in_its_own_block(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("- one\n- two")
        window._stream.finish()
        document = window._transcript.document()
        assert document.firstBlock().text() == "FRIDAY: "
        items = _document_texts(document)
        assert "one" in items and "two" in items
        assert all(
            block.blockFormat().indent() == 1
            for block in _blocks_with_text(document, {"one", "two"})
        )
    finally:
        window.close()
        window.deleteLater()


def test_code_first_reply_puts_the_prefix_above_the_code(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("```python\nprint(1)\n```")
        window._stream.finish()
        document = window._transcript.document()
        assert document.firstBlock().text() == "FRIDAY: "
        assert "python  ·  Copy" in _document_texts(document)
    finally:
        window.close()
        window.deleteLater()


def _blocks_with_text(document: QTextDocument, wanted: set[str]):
    block = document.begin()
    while block.isValid():
        if block.text() in wanted:
            yield block
        block = block.next()


@pytest.mark.parametrize("sample", HOSTILE, ids=range(len(HOSTILE)))
def test_hostile_markdown_has_no_live_links_or_images(
    qt_app: QApplication, sample: str
) -> None:
    document = markdown_document(sample, DARK)
    assert _anchors(document) == []
    assert _images(document) == []
    plain = document.toPlainText()
    html = document.toHtml()
    assert "<script" not in html
    assert '<a href="http://y"' not in html
    assert "&lt;a href" in html or not sample.startswith("<a")
    if sample.startswith("[a]"):
        assert plain.startswith("a")
    if sample.startswith("![i]"):
        assert plain == "i"


def test_link_text_and_url_stay_readable(qt_app: QApplication) -> None:
    document = markdown_document("[a](http://x)", DARK)
    assert document.toPlainText() == "a (http://x)"


def test_raw_html_is_literal_never_markup(qt_app: QApplication) -> None:
    document = markdown_document('<b>x</b> <script>alert(1)</script>', DARK)
    assert document.toPlainText() == "<b>x</b> <script>alert(1)</script>"
    assert _anchors(document) == []
    assert _images(document) == []


def test_guarded_document_never_loads_resources(
    qt_app: QApplication,
) -> None:
    document = GuardedDocument()
    result = document.loadResource(
        QTextDocument.ResourceType.ImageResource, "file:///C:/x.png"
    )
    assert result is None
    assert document.resource_loads == 1


def test_user_tool_and_error_text_stays_literal(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        text = "<b>x</b> &amp;"
        window._append_user(text)
        window._append_tool_started("run", text)
        window._append_error("Boom", text)
        plain = window._transcript.toPlainText()
        assert "You: <b>x</b> &amp;" in plain
        assert "Tool: run(<b>x</b> &amp;)" in plain
        assert "Error [Boom]: <b>x</b> &amp;" in plain
        assert "<b>" in plain
    finally:
        window.close()
        window.deleteLater()


def test_streaming_throttles_renders(qt_app: QApplication) -> None:
    window = _window()
    try:
        timer = _fake_stream(window)
        window._begin_assistant()
        for index in range(500):
            window._append_token(f"w{index} ")
        assert timer.starts == 500
        assert window._stream.render_count == 0
        timer.fire()
        assert window._stream.render_count == 1
        assert window._stream.render_count < 10
    finally:
        window.close()
        window.deleteLater()


def test_streaming_final_text_has_no_duplication(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        timer = _fake_stream(window)
        window._begin_assistant()
        full = ""
        for index in range(30):
            token = f"word{index} "
            window._append_token(token)
            full += token
            if index % 10 == 9:
                timer.fire()
        window._on_message_done(full.strip())
        assert window._transcript.toPlainText() == (
            f"FRIDAY: {full.strip()}"
        )
        assert window._stream.render_count == 4
    finally:
        window.close()
        window.deleteLater()


def test_message_done_renders_exactly_once(qt_app: QApplication) -> None:
    window = _window()
    try:
        timer = _fake_stream(window)
        window._begin_assistant()
        window._append_token("**done**")
        assert window._stream.render_count == 0
        window._on_message_done("**done**")
        assert window._stream.render_count == 1
        assert window._transcript.toPlainText() == "FRIDAY: done"
        assert timer.stops >= 1
    finally:
        window.close()
        window.deleteLater()


def _fill_transcript(window: MainWindow) -> None:
    for index in range(80):
        window._append_user(f"line {index}")
    window._transcript.verticalScrollBar().setValue(0)


def test_scrolled_up_position_is_preserved(qt_app: QApplication) -> None:
    window = _window()
    try:
        window.resize(900, 600)
        window.show()
        _fill_transcript(window)
        QApplication.processEvents()
        bar = window._transcript.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(10)
        timer = _fake_stream(window)
        window._begin_assistant()
        window._append_token("reply " * 80)
        timer.fire()
        assert bar.value() == 10
    finally:
        window.close()
        window.deleteLater()


def test_follows_the_bottom_when_already_there(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window.resize(900, 600)
        window.show()
        _fill_transcript(window)
        QTest.qWait(50)
        bar = window._transcript.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTest.qWait(50)
        timer = _fake_stream(window)
        window._begin_assistant()
        window._append_token("reply line\n\n" * 20)
        timer.fire()
        QTest.qWait(60)
        assert bar.value() == bar.maximum()
    finally:
        window.close()
        window.deleteLater()


def test_copy_anchor_copies_the_raw_code(qt_app: QApplication) -> None:
    window = _window()
    try:
        window.resize(900, 600)
        window.show()
        code = "def f():\n    return 1"
        window._begin_assistant()
        window._append_token(f"```python\n{code}\n```")
        window._stream.finish()
        QApplication.processEvents()

        QApplication.clipboard().setText("sentinel")
        window._output_label.setText("Idle")
        _click(window, _copy_point(window))

        assert QApplication.clipboard().text() == code
        assert window._output_label.text() == "Copied code"
        window._copy_timer.timeout.emit()
        assert window._output_label.text() == "Idle"
    finally:
        window.close()
        window.deleteLater()


def test_non_copy_anchor_does_nothing(qt_app: QApplication) -> None:
    window = _window()
    try:
        window.resize(900, 600)
        window.show()
        window._append_user("hello")
        cursor = QTextCursor(window._transcript.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertBlock()
        fmt = QTextCharFormat()
        fmt.setAnchor(True)
        fmt.setAnchorHref("http://example.com")
        cursor.insertText("external", fmt)
        QApplication.processEvents()

        QApplication.clipboard().setText("sentinel")
        _click(window, _copy_point(window, "external"))
        assert QApplication.clipboard().text() == "sentinel"
        assert window._output_label.text() != "Copied code"
    finally:
        window.close()
        window.deleteLater()


def test_registry_clears_on_new_chat(qt_app: QApplication) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("```\nx\n```")
        window._stream.finish()
        assert window._stream.registry.entries
        window._on_conversation_opened(0, [])
        assert window._stream.registry.entries == {}
    finally:
        window.close()
        window.deleteLater()


def test_registry_clears_when_another_conversation_opens(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("```\nx\n```")
        window._stream.finish()
        message = StoredMessage(
            id=1,
            conversation_id=2,
            role="user",
            content="hi",
            status=STATUS_COMPLETE,
            created_at="2026-01-01T00:00:00+00:00",
        )
        window._on_conversation_opened(2, [message])
        assert window._stream.registry.entries == {}
    finally:
        window.close()
        window.deleteLater()


def test_reopened_conversation_renders_markdown(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        messages = [
            StoredMessage(
                id=1,
                conversation_id=3,
                role="user",
                content="**hi**",
                status=STATUS_COMPLETE,
                created_at="2026-01-01T00:00:00+00:00",
            ),
            StoredMessage(
                id=2,
                conversation_id=3,
                role="assistant",
                content="## Title\n\n**bold**",
                status=STATUS_INCOMPLETE,
                created_at="2026-01-01T00:00:01+00:00",
            ),
        ]
        window._on_conversation_opened(3, messages)
        plain = window._transcript.toPlainText()
        assert "You: **hi**" in plain
        assert "Title" in plain
        assert "bold" in plain
        assert "(incomplete)" in plain
        document = window._transcript.document()
        assert any(
            block.blockFormat().intProperty(HEADING_PROPERTY) == 2
            for block in _blocks_with_text(document, {"Title"})
        )
    finally:
        window.close()
        window.deleteLater()


def test_code_block_caption_and_background(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("```python\nx = 1\n```")
        window._stream.finish()
        document = window._transcript.document()
        anchors = _anchors(document)
        assert len(anchors) == 1
        assert anchors[0][0] == "Copy"
        assert anchors[0][1].startswith(COPY_SCHEME)
        code_blocks = list(_blocks_with_text(document, {"x = 1"}))
        assert code_blocks
        for block in code_blocks:
            assert block.blockFormat().background().color().name() == (
                DARK.elevated.lower()
            )
            for _, fragment in _fragments_of(block):
                assert fragment.charFormat().font().pixelSize() == 13
                assert "Cascadia Mono" in (
                    fragment.charFormat().fontFamilies()
                )
    finally:
        window.close()
        window.deleteLater()


def _fragments_of(block):
    iterator = block.begin()
    while not iterator.atEnd():
        fragment = iterator.fragment()
        if fragment.isValid():
            yield block, fragment
        iterator += 1


def test_heading_sizes_and_weights(qt_app: QApplication) -> None:
    document = markdown_document("# a\n## b\n### c", DARK)
    sizes = []
    for _, fragment in _fragments(document):
        sizes.append(
            (fragment.text(), fragment.charFormat().font().pixelSize())
        )
    assert sizes == [("a", 16), ("b", 15), ("c", 14)]
    assert all(
        fragment.charFormat().fontWeight() == 600
        for _, fragment in _fragments(document)
    )


def test_inline_code_uses_monospace_on_elevated(
    qt_app: QApplication,
) -> None:
    document = markdown_document("use `x` now", DARK)
    matches = [
        fragment
        for _, fragment in _fragments(document)
        if fragment.text() == "x"
    ]
    assert matches
    fmt = matches[0].charFormat()
    assert fmt.font().pixelSize() == 13
    assert fmt.background().color().name() == DARK.elevated.lower()


def test_blockquote_is_muted_with_a_left_margin(
    qt_app: QApplication,
) -> None:
    document = markdown_document("> quoted", DARK)
    block = document.firstBlock()
    assert block.blockFormat().leftMargin() > 0
    fmt = block.begin().fragment().charFormat()
    assert fmt.foreground().color().name() == DARK.text_muted.lower()


@pytest.mark.parametrize("mode", ["dark", "light"], ids=["dark", "light"])
def test_surfaces_read_tokens(qt_app: QApplication, mode: str) -> None:
    tokens = apply_theme(qt_app, mode)
    window = MainWindow(CoreService())
    try:
        window._append_user("hello")
        window._begin_assistant()
        window._append_token("# Head\n\n```\nx\n```")
        window._stream.finish()
        window._append_tool_started("tool", "arg")
        window._append_error("Boom", "bad")
        window._append_notice("note")

        document = window._transcript.document()
        user = document.findBlockByNumber(0)
        assert user.blockFormat().background().color().name() == (
            tokens.elevated.lower()
        )
        assert user.begin().fragment().charFormat().foreground().color().name() == (
            tokens.text_secondary.lower()
        )

        by_text = {
            block.text(): block
            for block in _blocks_with_text(
                document,
                {"Tool: tool(arg)", "Error [Boom]: bad", "Memory: note"},
            )
        }
        tool = by_text["Tool: tool(arg)"]
        assert tool.blockFormat().background().color().name() == (
            tokens.accent_subtle.lower()
        )
        error = by_text["Error [Boom]: bad"]
        assert error.blockFormat().background().color().name() == (
            tokens.danger_subtle.lower()
        )
        notice = by_text["Memory: note"]
        assert notice.begin().fragment().charFormat().foreground().color().name() == (
            tokens.text_secondary.lower()
        )
        heading = next(
            block
            for block in _blocks_with_text(document, {"Head"})
        )
        heading_fragment = heading.begin().fragment()
        assert heading_fragment.charFormat().foreground().color().name() == (
            tokens.text.lower()
        )
    finally:
        window.close()
        window.deleteLater()


def test_registry_keeps_raw_indentation(qt_app: QApplication) -> None:
    registry = CodeRegistry()
    key = registry.add("  a\n    b")
    assert registry.get(key) == "  a\n    b"
    assert registry.from_anchor(f"{COPY_SCHEME}{key}") == "  a\n    b"
    registry.clear()
    assert registry.entries == {}


def test_theme_tokens_include_subtle_bands() -> None:
    assert QColor(DARK.danger_subtle).isValid()
    assert QColor(LIGHT.danger_subtle).isValid()
    assert QColor(DARK.accent_subtle).isValid()
    assert QColor(LIGHT.accent_subtle).isValid()


def test_angle_brackets_outside_and_inside_code_spans(
    qt_app: QApplication,
) -> None:
    outside = markdown_document("Use List<int> here", DARK)
    assert outside.toPlainText() == "Use List<int> here"

    inside = markdown_document(
        "Call `List<int>.Add(item)` and `Span<int>`", DARK
    )
    assert inside.toPlainText() == "Call List<int>.Add(item) and Span<int>"
    assert "&lt;" not in inside.toPlainText()

    multi = markdown_document("``a<b``", DARK)
    assert multi.toPlainText() == "a<b"
    assert "&lt;" not in multi.toPlainText()


def test_indented_code_block_keeps_angle_brackets(
    qt_app: QApplication,
) -> None:
    document = markdown_document(
        "    <html>\n    </html>", DARK
    )
    plain = document.toPlainText()
    assert "<html>" in plain
    assert "</html>" in plain
    assert "&lt;" not in plain


def test_list_items_keep_code_span_angle_brackets(
    qt_app: QApplication,
) -> None:
    document = markdown_document(
        "- `Span<int>` item\n- plain item", DARK
    )
    plain = document.toPlainText()
    assert "Span<int> item" in plain
    assert "&lt;" not in plain
    items = list(_blocks_with_text(document, {"Span<int> item", "plain item"}))
    assert len(items) == 2
    assert all(block.textList() is not None for block in items)


@pytest.mark.parametrize("marker", ["-", "*"], ids=["dash", "star"])
def test_bullets_become_real_list_items(
    qt_app: QApplication, marker: str
) -> None:
    document = markdown_document(f"{marker} a\n{marker} b", DARK)
    items = list(_blocks_with_text(document, {"a", "b"}))
    assert len(items) == 2
    assert all(block.textList() is not None for block in items)
    plain = document.toPlainText()
    assert plain == "a\nb"
    assert f"{marker} " not in plain


def test_ampersand_entity_only_decodes_outside_code(
    qt_app: QApplication,
) -> None:
    inside = markdown_document("`a &amp; b`", DARK)
    assert inside.toPlainText() == "a &amp; b"
    outside = markdown_document("a &amp; b", DARK)
    assert outside.toPlainText() == "a & b"


def test_unclosed_backtick_is_safe_and_literal(
    qt_app: QApplication,
) -> None:
    document = markdown_document("`unclosed <int>", DARK)
    plain = document.toPlainText()
    assert plain == "`unclosed <int>"
    assert "&lt;" not in plain


@pytest.mark.parametrize(
    "sample",
    [
        "`<script>alert(1)</script>`",
        "`<img src=\"file:///C:/x.png\">`",
        '`<a href="http://x" onclick="evil()">z</a>`',
    ],
    ids=["script", "image", "anchor"],
)
def test_hostile_markup_inside_inline_code_is_literal(
    qt_app: QApplication, sample: str
) -> None:
    document = markdown_document(sample, DARK)
    plain = document.toPlainText()
    assert "<" in plain
    assert "&lt;" not in plain
    assert _anchors(document) == []
    assert _images(document) == []
    html = document.toHtml()
    assert "<script" not in html
    assert "<img" not in html


def test_streaming_mid_code_span_has_no_entities(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        timer = _fake_stream(window)
        window._begin_assistant()
        window._append_token("Use `List<int>")
        timer.fire()
        window._on_message_done("Use `List<int>` and `Span<int>`")
        plain = window._transcript.toPlainText()
        assert plain == "FRIDAY: Use List<int> and Span<int>"
        assert "&lt;" not in plain
    finally:
        window.close()
        window.deleteLater()


def test_tool_line_anchor_survives_assistant_rerender(
    qt_app: QApplication,
) -> None:
    window = _window()
    try:
        window._begin_assistant()
        window._append_token("hello")
        window._append_tool_started("run", "arg")

        stream = window._stream
        stream._open = True
        stream._text = "a much longer assistant reply than before"
        stream._dirty = True
        stream._flush()
        stream._open = False

        window._finish_tool_line("run", "ok", "summary")

        texts = _document_texts(window._transcript.document())
        tool_lines = [text for text in texts if text.startswith("Tool: ")]
        assert tool_lines == ["Tool: run(arg) -> ok: summary"]
        assistant_lines = [
            text for text in texts if text.startswith("FRIDAY: ")
        ]
        assert assistant_lines == [
            "FRIDAY: a much longer assistant reply than before"
        ]
        assert " -> ok" not in assistant_lines[0]
    finally:
        window.close()
        window.deleteLater()
