"""Render assistant markdown and code into the transcript safely.

The model output is untrusted.  Markdown is parsed by Qt into a temporary
document, raw HTML is escaped first, and the parsed document is then
sanitised: links lose their anchors (the URL stays readable as text) and
images become plain text.  Code fences are rendered by us, never by Qt, so
only ``friday-copy:`` anchors ever reach the transcript.
"""

from __future__ import annotations

import logging
import re
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextDocumentFragment,
    QTextFormat,
)
from PySide6.QtWidgets import QTextEdit

from friday.ui.theme import (
    FONT_BODY,
    FONT_CAPTION,
    SPACING_SM,
    Tokens,
    apply_font,
)

logger = logging.getLogger(__name__)

COPY_SCHEME = "friday-copy:"
CODE_FONT_SIZE = 13
CODE_FONT_FAMILIES = ("Cascadia Mono", "Consolas", "monospace")
RENDER_INTERVAL_MS = 80
SCROLL_BOTTOM_SLACK = 24
HEADING_PROPERTY = int(QTextFormat.Property.UserProperty)

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")


def split_segments(text: str) -> list[tuple]:
    """Split markdown into ("md", text) and ("code", lang, code, closed)."""
    lines = text.splitlines()
    segments: list[tuple] = []
    buffer: list[str] = []

    def flush_markdown() -> None:
        if buffer:
            segments.append(("md", "\n".join(buffer)))
            buffer.clear()

    index = 0
    while index < len(lines):
        match = _FENCE.match(lines[index])
        if match is None:
            buffer.append(lines[index])
            index += 1
            continue

        flush_markdown()
        fence = match.group(1)
        info = match.group(2).strip()
        language = info.split()[0] if info else ""
        closing = re.compile(
            r"^[ \t]*" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}[ \t]*$"
        )
        code_lines: list[str] = []
        closed = False
        cursor = index + 1
        while cursor < len(lines):
            if closing.match(lines[cursor]):
                closed = True
                break
            code_lines.append(lines[cursor])
            cursor += 1
        segments.append(
            ("code", language, "\n".join(code_lines), closed)
        )
        index = cursor + 1 if closed else cursor

    flush_markdown()
    return segments


def _prepare_markdown(text: str) -> str:
    """Turn markdown images into alt text and make raw HTML literal.

    Angle brackets are backslash-escaped only where Qt would parse them as
    HTML.  A backslash keeps the bracket literal without breaking the
    surrounding emphasis run.  Inline code spans and indented code blocks
    keep their text verbatim, because escapes are literal inside them.
    """
    text = _IMAGE.sub(
        lambda match: match.group(1).strip() or "[image]", text
    )
    return _escape_outside_code(text)


def _indent_width(line: str) -> int:
    width = 0
    for char in line:
        if char == " ":
            width += 1
        elif char == "\t":
            width += 4
        else:
            break
    return width


def _indented_code_lines(lines: list[str]) -> list[bool]:
    """Mark lines that Qt renders as indented code blocks."""
    flags = [False] * len(lines)
    in_code = False
    in_list = False
    previous_blank = True

    for index, line in enumerate(lines):
        if not line.strip():
            previous_blank = True
            continue

        indented = _indent_width(line) >= 4
        if in_code:
            if indented:
                flags[index] = True
                previous_blank = False
                continue
            in_code = False

        if indented and previous_blank and not in_list:
            in_code = True
            flags[index] = True
            previous_blank = False
            continue

        previous_blank = False
        if _LIST_ITEM.match(line):
            in_list = True
        elif _indent_width(line) == 0:
            in_list = False

    return flags


def _closing_run(text: str, start: int, length: int) -> int | None:
    """Find a backtick run of exactly ``length`` at or after ``start``."""
    index = start
    while index < len(text):
        if text[index] != "`":
            index += 1
            continue
        end = index
        while end < len(text) and text[end] == "`":
            end += 1
        if end - index == length:
            return index
        index = end
    return None


def _escape_paragraph(lines: list[str]) -> list[str]:
    """Escape ``<`` outside backtick spans within one paragraph.

    A backslash escape is used instead of ``&lt;``: Qt's markdown parser
    decodes ``&lt;`` before inline emphasis is resolved, which truncated
    bold runs at the escaped bracket.
    """
    text = "\n".join(lines)
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "`":
            end = index
            while end < len(text) and text[end] == "`":
                end += 1
            length = end - index
            closing = _closing_run(text, end, length)
            if closing is not None:
                out.append(text[index:closing + length])
                index = closing + length
                continue
            out.append(text[index:end])
            index = end
            continue
        out.append("\\<" if char == "<" else char)
        index += 1
    return "".join(out).split("\n")


def _escape_outside_code(text: str) -> str:
    """Escape raw HTML outside code spans and indented code blocks."""
    lines = text.split("\n")
    code_lines = _indented_code_lines(lines)
    out: list[str] = []
    index = 0
    while index < len(lines):
        if code_lines[index] or not lines[index].strip():
            out.append(lines[index])
            index += 1
            continue
        end = index
        while (
            end < len(lines)
            and not code_lines[end]
            and lines[end].strip()
        ):
            end += 1
        out.extend(_escape_paragraph(lines[index:end]))
        index = end
    return "\n".join(out)


def escape_raw_html(text: str) -> str:
    """Escape angle brackets so Qt never interprets embedded HTML."""
    return text.replace("<", "&lt;")


class GuardedDocument(QTextDocument):
    """A document that can never load a file or network resource."""

    def __init__(self) -> None:
        super().__init__()
        self.resource_loads = 0

    def loadResource(self, resource_type, url):  # noqa: N802 - Qt API
        self.resource_loads += 1
        logger.debug(
            "Blocked transcript resource load (%d total)", self.resource_loads
        )
        return None


def sanitize_document(document: QTextDocument) -> None:
    """Remove anchors and images; keep their text and URL readable."""
    replacements: list[tuple[int, int, str, QTextCharFormat]] = []

    for block in _blocks(document):
        run: list | None = None
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid():
                fmt = fragment.charFormat()
                if fmt.isImageFormat():
                    _close_run(run, replacements)
                    run = None
                    replacements.append(
                        (
                            fragment.position(),
                            fragment.position() + fragment.length(),
                            "[image]",
                            QTextCharFormat(),
                        )
                    )
                elif fmt.isAnchor():
                    href = fmt.anchorHref()
                    if (
                        run is not None
                        and run[2] == href
                        and run[1] == fragment.position()
                    ):
                        run[1] = fragment.position() + fragment.length()
                        run[3] += fragment.text()
                    else:
                        _close_run(run, replacements)
                        run = [
                            fragment.position(),
                            fragment.position() + fragment.length(),
                            href,
                            fragment.text(),
                            _plain_link_format(fmt),
                        ]
                else:
                    _close_run(run, replacements)
                    run = None
            iterator += 1
        _close_run(run, replacements)

    if not replacements:
        return

    cursor = QTextCursor(document)
    for start, end, text, fmt in sorted(
        replacements, key=lambda row: row[0], reverse=True
    ):
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text, fmt)


def _close_run(run, replacements) -> None:
    if run is None:
        return
    start, end, href, text, fmt = run
    suffix = f" ({href})" if href and href != text else ""
    replacements.append((start, end, text + suffix, fmt))


def _plain_link_format(fmt: QTextCharFormat) -> QTextCharFormat:
    plain = QTextCharFormat(fmt)
    plain.setAnchor(False)
    plain.setAnchorHref("")
    plain.setFontUnderline(False)
    return plain


def _blocks(document: QTextDocument):
    block = document.begin()
    while block.isValid():
        yield block
        block = block.next()


def _pixel_font(base: QFont, size: int, weight: int | None = None) -> QFont:
    font = QFont(base)
    font.setPixelSize(size)
    if weight is not None:
        font.setWeight(QFont.Weight(weight))
    return font


def markdown_document(text: str, tokens: Tokens) -> QTextDocument:
    """Parse one markdown segment and sanitise/style it."""
    document = GuardedDocument()
    document.setDefaultFont(apply_font())
    document.setMarkdown(_prepare_markdown(text))
    sanitize_document(document)
    style_document(document, tokens)
    return document


def style_document(document: QTextDocument, tokens: Tokens) -> None:
    """Apply the transcript type ramp and token colours to a markdown doc."""
    document.setIndentWidth(SPACING_SM)
    heading_sizes = {1: 16, 2: 15, 3: 14}
    body_color = QColor(tokens.text)
    inline_code_background = QColor(tokens.elevated)

    for block in _blocks(document):
        block_format = QTextBlockFormat(block.blockFormat())
        heading = block_format.headingLevel()
        text_list = block.textList()
        quoted = block_format.leftMargin() > 0 and text_list is None
        if text_list is not None:
            list_format = text_list.format()
            list_format.setIndent(1)
            text_list.setFormat(list_format)
            block_format.setIndent(1)
        if heading:
            block_format.setProperty(HEADING_PROPERTY, heading)
            # Heading levels scale the font in Qt; we set the size ourselves.
            block_format.setHeadingLevel(0)
            block_format.setTopMargin(8)
            block_format.setBottomMargin(4)
        else:
            block_format.setTopMargin(0)
            block_format.setBottomMargin(6)
        if quoted:
            block_format.setLeftMargin(12)
            block_format.setRightMargin(0)

        block_cursor = QTextCursor(block)
        block_cursor.setBlockFormat(block_format)

        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if not fragment.isValid():
                iterator += 1
                continue
            fmt = QTextCharFormat(fragment.charFormat())
            if heading:
                fmt.clearProperty(
                    QTextFormat.Property.FontSizeAdjustment
                )
                fmt.clearProperty(QTextFormat.Property.FontPointSize)
                fmt.setFont(
                    _pixel_font(
                        fmt.font(),
                        heading_sizes.get(heading, 14),
                        600,
                    )
                )
            elif fmt.fontFixedPitch():
                fmt.setFont(
                    _pixel_font(
                        QFont(CODE_FONT_FAMILIES[0]),
                        CODE_FONT_SIZE,
                    )
                )
                fmt.setFontFamilies(list(CODE_FONT_FAMILIES))
                fmt.setBackground(inline_code_background)
            if quoted:
                fmt.setForeground(QColor(tokens.text_muted))
            elif fmt.foreground().style() == Qt.BrushStyle.NoBrush:
                fmt.setForeground(body_color)
            cursor = QTextCursor(document)
            cursor.setPosition(fragment.position())
            cursor.setPosition(
                fragment.position() + fragment.length(),
                QTextCursor.MoveMode.KeepAnchor,
            )
            cursor.setCharFormat(fmt)
            iterator += 1


def _code_char_format(tokens: Tokens) -> QTextCharFormat:
    fmt = QTextCharFormat()
    font = QFont(CODE_FONT_FAMILIES[0])
    font.setFamilies(list(CODE_FONT_FAMILIES))
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPixelSize(CODE_FONT_SIZE)
    fmt.setFont(font)
    fmt.setForeground(QColor(tokens.text))
    return fmt


def _code_block_format(tokens: Tokens, top: int, bottom: int) -> QTextBlockFormat:
    block_format = QTextBlockFormat()
    block_format.setBackground(QColor(tokens.elevated))
    block_format.setLeftMargin(0)
    block_format.setRightMargin(0)
    block_format.setTopMargin(top)
    block_format.setBottomMargin(bottom)
    return block_format


class CodeRegistry:
    """Copy anchors to the raw code they represent."""

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self._next = 0

    def add(self, code: str, key: str | None = None) -> str:
        if key is None:
            key = f"code-{self._next}"
            self._next += 1
        self.entries[key] = code
        return key

    def get(self, key: str) -> str | None:
        return self.entries.get(key)

    def from_anchor(self, anchor: str) -> str | None:
        if not anchor.startswith(COPY_SCHEME):
            return None
        return self.entries.get(anchor[len(COPY_SCHEME):])

    def clear(self) -> None:
        self.entries.clear()
        self._next = 0


def code_document(
    language: str,
    code: str,
    closed: bool,
    tokens: Tokens,
    key: str,
) -> QTextDocument:
    """Build a code block ourselves: caption + monospace lines."""
    document = QTextDocument()
    document.setDefaultFont(apply_font())
    cursor = QTextCursor(document)
    cursor.setBlockFormat(_code_block_format(tokens, 6, 2))

    caption = QTextCharFormat()
    caption.setFont(_pixel_font(apply_font(), FONT_CAPTION))
    caption.setForeground(QColor(tokens.text_muted))
    cursor.insertText(f"{language or 'code'}  ·  ", caption)

    copy_format = QTextCharFormat(caption)
    copy_format.setAnchor(True)
    copy_format.setAnchorHref(f"{COPY_SCHEME}{key}")
    copy_format.setForeground(QColor(tokens.accent))
    copy_format.setFontUnderline(True)
    cursor.insertText("Copy", copy_format)

    body = _code_char_format(tokens)
    for line in (code.split("\n") if code else [""]):
        cursor.insertBlock(_code_block_format(tokens, 0, 0))
        cursor.insertText(line, body)
    return document


def _drop_empty_list_blocks(document: QTextDocument) -> None:
    """Remove the empty block Qt leaves before a fragment-led list."""
    block = document.begin()
    while block.isValid():
        following = block.next()
        if block.text() == "" and block.textList() is not None:
            start = block.position()
            end = (
                following.position()
                if following.isValid()
                else block.position() + block.length()
            )
            cursor = QTextCursor(document)
            cursor.setPosition(start)
            cursor.setPosition(
                end, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.removeSelectedText()
        block = following


def build_message_document(
    text: str,
    tokens: Tokens,
    registry: CodeRegistry,
    seed: str,
) -> QTextDocument:
    """Render a whole assistant reply (prefix included) for insertion."""
    segments = split_segments(text)
    parts: list[QTextDocument] = []
    for index, segment in enumerate(segments):
        if segment[0] == "md":
            parts.append(markdown_document(segment[1], tokens))
        else:
            _, language, code, closed = segment
            key = registry.add(code, key=f"{seed}-{index}")
            parts.append(
                code_document(language, code, closed, tokens, key)
            )

    prefix_format = QTextCharFormat()
    prefix_format.setFont(_pixel_font(apply_font(), FONT_BODY, 600))
    prefix_format.setForeground(QColor(tokens.accent))

    if not parts:
        document = QTextDocument()
        document.setDefaultFont(apply_font())
        cursor = QTextCursor(document)
        cursor.insertText("FRIDAY: ", prefix_format)
        return document

    first_block = parts[0].firstBlock()
    first_block_is_paragraph = (
        segments[0][0] == "md"
        and first_block.isValid()
        and first_block.blockFormat().intProperty(HEADING_PROPERTY) == 0
        and first_block.textList() is None
    )

    if first_block_is_paragraph:
        document = parts[0]
        prefix_cursor = QTextCursor(document)
        prefix_cursor.setPosition(first_block.position())
        prefix_cursor.insertText("FRIDAY: ", prefix_format)
    else:
        document = QTextDocument()
        document.setDefaultFont(apply_font())
        cursor = QTextCursor(document)
        cursor.insertText("FRIDAY: ", prefix_format)

    for part in parts[1:] if first_block_is_paragraph else parts:
        cursor = QTextCursor(document)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertBlock(part.firstBlock().blockFormat())
        cursor.insertFragment(QTextDocumentFragment(part))

    _drop_empty_list_blocks(document)
    return document


class AssistantStream(QObject):
    """One assistant message: raw tokens now, one debounced render later."""

    def __init__(
        self,
        edit: QTextEdit,
        tokens: Tokens,
        parent: QObject | None = None,
        timer: QObject | None = None,
    ):
        super().__init__(parent)
        self._edit = edit
        self._tokens = tokens
        self.registry = CodeRegistry()
        self._timer = timer if timer is not None else QTimer(self)
        if timer is None:
            self._timer.setSingleShot(True)
            self._timer.setInterval(RENDER_INTERVAL_MS)
        self._timer.timeout.connect(self._flush)
        self._open = False
        self._start = -1
        self._end = -1
        self._text = ""
        self._dirty = False
        self._follow = False
        self._seed = 0
        self.render_count = 0
        self.last_render_ms = 0.0

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def buffer(self) -> str:
        return self._text

    def begin(self) -> None:
        if self._open:
            return
        bar = self._edit.verticalScrollBar()
        was_at_bottom = (
            bar.value() >= bar.maximum() - SCROLL_BOTTOM_SLACK
        )
        document = self._edit.document()
        cursor = QTextCursor(document)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not document.isEmpty():
            block_format = QTextBlockFormat()
            block_format.setTopMargin(4)
            block_format.setBottomMargin(4)
            cursor.insertBlock(block_format)
        self._start = cursor.position()
        prefix = QTextCharFormat()
        prefix.setFont(_pixel_font(apply_font(), FONT_BODY, 600))
        prefix.setForeground(QColor(self._tokens.accent))
        cursor.insertText("FRIDAY: ", prefix)
        self._end = cursor.position()
        self._open = True
        self._text = ""
        self._dirty = False
        self._follow = was_at_bottom
        self._seed += 1
        self.render_count = 0

    def append_token(self, text: str) -> None:
        if not self._open:
            self.begin()
        body = QTextCharFormat()
        body.setFont(_pixel_font(apply_font(), FONT_BODY))
        body.setForeground(QColor(self._tokens.text))
        bar = self._edit.verticalScrollBar()
        if bar.value() >= bar.maximum() - SCROLL_BOTTOM_SLACK:
            self._follow = True
        cursor = QTextCursor(self._edit.document())
        cursor.setPosition(self._end)
        cursor.insertText(text, body)
        self._end = cursor.position()
        self._text += text
        self._dirty = True
        self._timer.start()

    def _flush(self) -> None:
        if not self._open or not self._dirty:
            return
        self._dirty = False
        started = time.perf_counter()
        document = build_message_document(
            self._text, self._tokens, self.registry, f"stream-{self._seed}"
        )
        bar = self._edit.verticalScrollBar()
        following = self._follow or (
            bar.value() >= bar.maximum() - SCROLL_BOTTOM_SLACK
        )
        previous = bar.value()
        cursor = QTextCursor(self._edit.document())
        cursor.setPosition(self._start)
        cursor.setPosition(self._end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertFragment(QTextDocumentFragment(document))
        self._end = cursor.position()
        self.render_count += 1
        self.last_render_ms = (time.perf_counter() - started) * 1000.0
        if following:
            def follow_bottom(attempt: int = 0) -> None:
                bar.setValue(bar.maximum())
                if attempt < 2:
                    QTimer.singleShot(
                        0, lambda: follow_bottom(attempt + 1)
                    )

            QTimer.singleShot(0, follow_bottom)
        else:
            bar.setValue(previous)
        self._follow = False

    def finish(self, full_text: str = "") -> None:
        """Render the final reply once, synchronously, and stop the timer."""
        self._timer.stop()
        if not self._open:
            return
        if full_text:
            self._text = full_text
        self._dirty = True
        self._flush()
        self._open = False

    def marker(self, text: str, color: QColor) -> None:
        """Append a status marker that must survive future renders."""
        self._timer.stop()
        if self._open:
            self._dirty = True
            self._flush()
            self._open = False
        cursor = QTextCursor(self._edit.document())
        cursor.setPosition(self._end)
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        fmt.setFontItalic(True)
        cursor.insertText(text, fmt)
        self._end = cursor.position()

    def reset(self) -> None:
        self._timer.stop()
        self.registry.clear()
        self._open = False
        self._start = -1
        self._end = -1
        self._text = ""
        self._dirty = False


class CopyAnchorFilter(QObject):
    """Point at and copy ``friday-copy:`` anchors in the transcript."""

    def __init__(
        self,
        edit: QTextEdit,
        registry: CodeRegistry,
        on_copy,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._edit = edit
        self._registry = registry
        self._on_copy = on_copy

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        try:
            viewport = self._edit.viewport()
        except RuntimeError:
            return False
        if watched is not viewport:
            return super().eventFilter(watched, event)
        if event.type() == QEvent.Type.MouseMove:
            anchor = self._edit.anchorAt(event.position().toPoint())
            shape = (
                Qt.CursorShape.PointingHandCursor
                if anchor.startswith(COPY_SCHEME)
                else Qt.CursorShape.IBeamCursor
            )
            viewport.setCursor(shape)
        elif (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            anchor = self._edit.anchorAt(event.position().toPoint())
            code = self._registry.from_anchor(anchor)
            if code is not None:
                self._on_copy(code)
                return True
        return super().eventFilter(watched, event)
