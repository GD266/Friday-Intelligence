"""Contract checks against the real PySide6 classes used by the UI.

These tests exist because fake multimedia objects can silently drift from
the installed PySide6 API: the fakes previously defined ``QAudioSource.Error``
which Qt 6 does not have.
"""

# PySide6 must load after pydantic is fully initialised: shiboken's import
# hook breaks pydantic's lazy imports on this interpreter.
# ruff: noqa: I001

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest
from PySide6.QtCore import (
    QEvent,
    QIODevice,
    QObject,
    QPointF,
    QRectF,
    QTimer,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPen,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtMultimedia import (
    QAudio,
    QAudioDevice,
    QAudioFormat,
    QAudioSource,
    QMediaDevices,
    QMediaPlayer,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QSplitter,
    QTextEdit,
    QWidget,
)

ROOT = Path(__file__).resolve().parents[2]
UI_DIR = ROOT / "src" / "friday" / "ui"
SOURCES = (
    UI_DIR / "audio_recorder.py",
    UI_DIR / "audio_player.py",
    UI_DIR / "theme.py",
    UI_DIR / "icons.py",
    UI_DIR / "main_window.py",
    UI_DIR / "presence.py",
    UI_DIR / "transcript_render.py",
)


def _qt_names(tree: ast.Module) -> dict[str, object]:
    """Map each name imported from PySide6 to the real object."""
    names: dict[str, object] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if not node.module.startswith("PySide6"):
                continue
            module = importlib.import_module(node.module)
            for alias in node.names:
                names[alias.asname or alias.name] = getattr(
                    module, alias.name
                )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("PySide6"):
                    names[alias.asname or alias.name.rsplit(".", 1)[-1]] = (
                        importlib.import_module(alias.name)
                    )
    return names


def _attribute_chains(tree: ast.Module) -> set[tuple[str, ...]]:
    """Collect every dotted chain rooted at a plain name."""
    chains: set[tuple[str, ...]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        parts: list[str] = []
        current: ast.expr = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name):
            continue
        parts.append(current.id)
        parts.reverse()
        chains.add(tuple(parts))
    return chains


@pytest.mark.parametrize("path", SOURCES, ids=lambda item: item.name)
def test_qt_attribute_chains_exist_on_real_classes(path: Path) -> None:
    """Every ``QtName.attr.attr`` used in the UI resolves in PySide6."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    qt_names = _qt_names(tree)
    missing: list[str] = []
    for chain in sorted(_attribute_chains(tree)):
        if chain[0] not in qt_names:
            continue
        dotted = ".".join(chain)
        target = qt_names[chain[0]]
        for attribute in chain[1:]:
            if not hasattr(target, attribute):
                missing.append(dotted)
                break
            target = getattr(target, attribute)
    assert not missing, f"missing Qt attributes: {missing}"


@pytest.mark.parametrize(
    ("qt_class", "signal_name"),
    [
        (QAudioSource, "stateChanged"),
        (QMediaPlayer, "mediaStatusChanged"),
        (QMediaPlayer, "errorOccurred"),
        (QIODevice, "readyRead"),
    ],
)
def test_qt_signals_exist(qt_class: type, signal_name: str) -> None:
    """Signals used by the player/recorder remain real Qt signals."""
    assert hasattr(qt_class, signal_name)


def test_audio_error_enum_lives_on_qaudio() -> None:
    """Qt 6 exposes the capture error enum as ``QAudio.Error``."""
    assert QAudio.Error.NoError.name == "NoError"
    assert hasattr(QAudioSource, "error")
    assert not hasattr(QAudioSource, "Error")


def test_real_qaudioformat_round_trip() -> None:
    """A 16 kHz mono Int16 format is accepted by the real QAudioFormat."""
    audio_format = QAudioFormat()
    audio_format.setSampleRate(16_000)
    audio_format.setChannelCount(1)
    audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)

    assert audio_format.sampleRate() == 16_000
    assert audio_format.channelCount() == 1
    assert audio_format.sampleFormat() == QAudioFormat.SampleFormat.Int16
    assert audio_format.bytesPerSample() == 2
    assert audio_format.isValid() is True


def test_real_media_devices_lists_audio_inputs(
    qt_app: QApplication,
) -> None:
    """The real QMediaDevices instance API returns a device list."""
    devices = QMediaDevices().audioInputs()
    assert isinstance(devices, list)
    assert all(isinstance(item, QAudioDevice) for item in devices)


def test_real_qaudio_source_constructs_with_default_device(
    qt_app: QApplication,
) -> None:
    """A real QAudioSource accepts the real default input device."""
    device = QMediaDevices().defaultAudioInput()
    if device.isNull():
        pytest.skip("Qt reports no default audio input device")

    audio_format = QAudioFormat()
    audio_format.setSampleRate(16_000)
    audio_format.setChannelCount(1)
    audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)

    source = QAudioSource(device, audio_format)
    try:
        assert source.error().value == QAudio.Error.NoError.value
        assert source.state().value == QAudio.State.StoppedState.value
        assert source.format().sampleRate() > 0
    finally:
        source.deleteLater()


def test_qsvg_renderer_ships_with_pyside6_essentials() -> None:
    """The icon renderer comes from the bundled QtSvg module."""
    from PySide6.QtSvg import QSvgRenderer

    assert QSvgRenderer.__module__ == "PySide6.QtSvg"


def test_qstylehints_exposes_the_os_color_scheme(qt_app: QApplication) -> None:
    """System theme detection uses the real QStyleHints API."""
    hints = qt_app.styleHints()
    assert hasattr(hints, "colorScheme")
    assert hasattr(hints, "setColorScheme")
    assert hasattr(Qt, "ColorScheme")


def test_layout_qt_names_exist_on_real_classes() -> None:
    """Splitter, shortcut, viewport-margin, and event-filter APIs are real."""
    for name in ("setHandleWidth", "setCollapsible", "setSizes"):
        assert hasattr(QSplitter, name)
    assert hasattr(QShortcut, "activated")
    assert QKeySequence("Ctrl+B").toString() == "Ctrl+B"
    assert hasattr(QAbstractScrollArea, "setViewportMargins")
    assert hasattr(QAbstractScrollArea, "viewportMargins")
    assert hasattr(QWidget, "installEventFilter")
    assert hasattr(QWidget, "removeEventFilter")
    for event_name in ("FocusIn", "FocusOut", "Paint", "Resize"):
        assert hasattr(QEvent.Type, event_name)


def test_polish_qt_names_exist_on_real_pyside6() -> None:
    """UI-4b delegate, elision, scrollbar, and checkbox APIs are real."""
    from PySide6.QtGui import QFontMetrics, QPainterPath
    from PySide6.QtWidgets import (
        QCheckBox,
        QListWidget,
        QStyle,
        QStyledItemDelegate,
        QStyleOptionViewItem,
    )

    assert hasattr(QStyledItemDelegate, "paint")
    assert hasattr(QStyledItemDelegate, "sizeHint")
    option = QStyleOptionViewItem()
    assert hasattr(option, "rect")
    assert hasattr(option, "state")
    assert hasattr(option, "font")
    assert hasattr(Qt.TextElideMode, "ElideRight")
    assert hasattr(Qt.ScrollBarPolicy, "ScrollBarAlwaysOff")
    for flag in ("State_Selected", "State_MouseOver", "State_Enabled"):
        assert hasattr(QStyle.StateFlag, flag)
    for name in (
        "setHorizontalScrollBarPolicy",
        "horizontalScrollBarPolicy",
    ):
        assert hasattr(QAbstractScrollArea, name)
    for name in ("setItemDelegate", "itemDelegate"):
        assert hasattr(QListWidget, name)
    for name in (
        "paintEvent",
        "isChecked",
        "isEnabled",
        "hasFocus",
        "underMouse",
        "setMinimumHeight",
    ):
        assert hasattr(QCheckBox, name)
    assert hasattr(QFontMetrics, "elidedText")
    for name in ("drawRoundedRect", "drawPath", "fillPath"):
        assert hasattr(QPainter, name)
    for name in ("addRoundedRect", "moveTo", "lineTo"):
        assert hasattr(QPainterPath, name)
    for name in ("setCapStyle", "setJoinStyle"):
        assert hasattr(QPen, name)
    assert hasattr(Qt.PenCapStyle, "RoundCap")
    assert hasattr(Qt.PenJoinStyle, "RoundJoin")


def test_presence_qt_names_exist_on_real_pyside6() -> None:
    """Every Qt API used by the presence orb exists in real PySide6."""
    for qt_class in (
        QObject,
        QPointF,
        QRectF,
        QTimer,
        QColor,
        QConicalGradient,
        QGuiApplication,
        QPainter,
        QPen,
        QRadialGradient,
    ):
        assert qt_class is not None

    assert hasattr(QTimer, "setTimerType")
    assert hasattr(QTimer, "setInterval")
    assert hasattr(QTimer, "start")
    assert hasattr(QTimer, "stop")
    assert hasattr(QTimer, "isActive")
    assert hasattr(QTimer, "timeout")
    assert hasattr(QWidget, "isVisible")
    assert hasattr(QWidget, "windowState")
    assert hasattr(QWidget, "window")
    assert hasattr(QWidget, "installEventFilter")
    assert hasattr(QWidget, "removeEventFilter")
    assert hasattr(QWidget, "setFixedSize")
    assert hasattr(QWidget, "setAttribute")
    assert hasattr(QWidget, "setAccessibleName")
    assert hasattr(QWidget, "setToolTip")
    assert hasattr(QGuiApplication, "applicationState")
    assert hasattr(QGuiApplication, "applicationStateChanged")
    assert hasattr(QPainter, "setRenderHint")
    assert hasattr(QPainter, "setPen")
    assert hasattr(QPainter, "setBrush")
    assert hasattr(QPainter, "drawEllipse")
    assert hasattr(QPainter, "drawArc")
    assert hasattr(QPainter, "end")
    assert hasattr(QColor, "setAlpha")
    assert hasattr(QConicalGradient, "setColorAt")
    assert hasattr(QRadialGradient, "setColorAt")
    for event_name in ("Hide", "Show", "WindowStateChange", "Close"):
        assert hasattr(QEvent.Type, event_name)


def test_real_viewport_margins_round_trip(qt_app: QApplication) -> None:
    """The reading column relies on the real QAbstractScrollArea margins."""
    edit = QTextEdit()
    try:
        edit.setViewportMargins(24, 0, 24, 0)
        margins = edit.viewportMargins()
        assert (margins.left(), margins.top()) == (24, 0)
        assert (margins.right(), margins.bottom()) == (24, 0)
    finally:
        edit.deleteLater()


def test_qtextdocument_has_a_default_stylesheet() -> None:
    """Transcript styling relies on the real document stylesheet hook."""
    from PySide6.QtGui import QTextDocument

    assert hasattr(QTextDocument, "setDefaultStyleSheet")


def test_transcript_render_qt_names_exist() -> None:
    """The markdown/code renderer uses only real PySide6 APIs."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import (
        QTextBlockFormat,
        QTextCharFormat,
        QTextCursor,
        QTextDocument,
        QTextDocumentFragment,
    )

    assert hasattr(QTextDocument, "setMarkdown")
    assert hasattr(QTextDocument, "loadResource")
    assert QTextDocumentFragment is not None
    assert hasattr(QTextCursor, "insertFragment")
    assert hasattr(QTextCursor, "insertBlock")
    assert hasattr(QTextCursor, "setBlockFormat")
    assert hasattr(QTextCursor, "setCharFormat")
    assert hasattr(QTextEdit, "anchorAt")
    assert hasattr(QTextBlockFormat, "setBackground")
    assert hasattr(QTextBlockFormat, "setLeftMargin")
    assert hasattr(QTextBlockFormat, "setHeadingLevel")
    assert hasattr(QTextCharFormat, "setAnchor")
    assert hasattr(QTextCharFormat, "setFont")
    assert hasattr(QTextCharFormat, "setBackground")
    assert hasattr(QTimer, "setSingleShot")
    assert hasattr(QTimer, "setInterval")


def test_guarded_document_overrides_load_resource(
    qt_app: QApplication,
) -> None:
    """Python subclasses can override QTextDocument.loadResource."""
    from PySide6.QtGui import QTextDocument

    from friday.ui.transcript_render import GuardedDocument

    document = GuardedDocument()
    try:
        result = document.loadResource(
            QTextDocument.ResourceType.ImageResource,
            "file:///C:/Windows/win.ini",
        )
        assert result is None
        assert document.resource_loads == 1
    finally:
        document.deleteLater()
