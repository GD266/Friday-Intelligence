"""Main window for FRIDAY 2.0."""

import logging
import sys
import time
from datetime import datetime, timezone

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from friday.core.service import CoreService, parse_command
from friday.core.ui_bridge import QtUIBridge
from friday.memory.conversations import (
    STATUS_INCOMPLETE,
    Conversation,
    StoredMessage,
)
from friday.memory.facts import Fact
from friday.memory.search import SearchResult
from friday.ui.audio_player import AudioPlayer
from friday.ui.audio_recorder import AudioRecorder
from friday.ui.confirm_dialog import ConfirmDialog
from friday.ui.icons import icon
from friday.ui.memory_dialog import MemoryDialog
from friday.ui.presence import PresenceOrb
from friday.ui.theme import (
    CHECK_INDICATOR_SIZE,
    CHIP_HEIGHT,
    CONVERSATION_ITEM_HEIGHT,
    FONT_BODY,
    FONT_CAPTION,
    RADIUS_SMALL,
    SELECTION_EDGE,
    SPACING_SM,
    SPACING_XL,
    SPACING_XS,
    Tokens,
    apply_font,
    repolish,
    set_role,
    set_ui_role,
    set_voice_state,
    tokens_for_app,
    transcript_stylesheet,
)
from friday.ui.tools_dialog import ToolsDialog
from friday.ui.transcript_render import (
    AssistantStream,
    CopyAnchorFilter,
)
from friday.ui.voice_input import (
    VOICE_COMPLETED,
    VOICE_ERROR,
    VOICE_IDLE,
    VOICE_PROCESSING,
    VOICE_RECORDING,
    VOICE_STATES,
    VoiceInputController,
    VoiceInputResult,
)
from friday.ui.window_state import WindowState, WindowStateStore


def _speech_tooltip(engine: str) -> str:
    """Tooltip for the session-only speech checkbox."""
    suffix = (
        "Session setting: edit config.toml to change the default."
    )
    if engine == "windows":
        return f"Spoken offline on this PC. {suffix}"
    return f"Reply text is sent to Microsoft to create the voice. {suffix}"


logger = logging.getLogger(__name__)

MIN_WINDOW_WIDTH = 900
MIN_WINDOW_HEIGHT = 600
DEFAULT_WINDOW_WIDTH = 1100
DEFAULT_WINDOW_HEIGHT = 720
HEADER_HEIGHT = 52
FOOTER_HEIGHT = 28
SIDEBAR_WIDTH = 260
SIDEBAR_MIN_WIDTH = 200
READING_COLUMN_WIDTH = 820
READING_COLUMN_MIN_MARGIN = 24
INPUT_MAX_LINES = 6
HERO_ORB_SIZE = 120
HERO_HINT = "Type below, or press Record voice to dictate."
GLOW_FADE_STOP = 0.45
GLOW_ALPHA = 178
STATE_SAVE_DELAY_MS = 500
CONVERSATION_TITLE_ROLE = int(Qt.ItemDataRole.UserRole) + 1
CONVERSATION_TIME_ROLE = int(Qt.ItemDataRole.UserRole) + 2


def reading_column_margin(width: int) -> int:
    """Return the left/right margin that centers an 820 px reading column."""
    return max(READING_COLUMN_MIN_MARGIN, (width - READING_COLUMN_WIDTH) // 2)


def composer_input_height(
    document_height: float,
    line_height: int,
    frame: int,
    max_lines: int = INPUT_MAX_LINES,
) -> int:
    """Clamp the composer input height between one and ``max_lines`` lines."""
    minimum = line_height + frame
    maximum = line_height * max_lines + frame
    return int(max(minimum, min(document_height + frame, maximum)))


def greeting_for(now: datetime, display_name: str = "") -> str:
    """Return the local time-of-day greeting, addressed by name if set."""
    hour = now.hour
    if 5 <= hour < 12:
        greeting = "Good morning"
    elif 12 <= hour < 17:
        greeting = "Good afternoon"
    elif 17 <= hour < 22:
        greeting = "Good evening"
    else:
        greeting = "Hello"
    name = display_name.strip()
    if not name:
        return greeting
    return f"{greeting}, {name}"


class _ResizeFilter(QObject):
    """Run a callback whenever the watched widget is resized."""

    def __init__(self, callback, parent: QObject | None = None):
        super().__init__(parent)
        self._callback = callback

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._callback()
        return super().eventFilter(watched, event)


class _ComposerFocusFilter(QObject):
    """Mirror the input's focus into a ``focused`` property on the card."""

    def __init__(self, composer: QWidget, parent: QObject | None = None):
        super().__init__(parent)
        self._composer = composer

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn:
            self._composer.setProperty("focused", True)
            repolish(self._composer)
        elif event.type() == QEvent.Type.FocusOut:
            self._composer.setProperty("focused", False)
            repolish(self._composer)
        return super().eventFilter(watched, event)


def _relative_time(timestamp: str) -> str:
    """Format an ISO-8601 UTC timestamp for the conversation list."""
    try:
        then = datetime.fromisoformat(timestamp)
    except ValueError:
        return ""
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)

    seconds = int((datetime.now(timezone.utc) - then).total_seconds())
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    if seconds < 7 * 86400:
        return f"{seconds // 86400}d ago"
    return then.astimezone().strftime("%b %d")


class HeaderGlowLine(QWidget):
    """One-pixel accent fade under the header; static and mouse-transparent."""

    def __init__(
        self, tokens: Tokens, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens
        self.setFixedHeight(1)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        """Paint the accent-to-border gradient for this theme."""
        painter = QPainter(self)
        try:
            width = float(max(1, self.width()))
            gradient = QLinearGradient(0.0, 0.0, width, 0.0)
            accent = QColor(self._tokens.accent)
            accent.setAlpha(GLOW_ALPHA)
            border = QColor(self._tokens.border)
            gradient.setColorAt(0.0, accent)
            gradient.setColorAt(GLOW_FADE_STOP, border)
            gradient.setColorAt(1.0, border)
            painter.fillRect(self.rect(), gradient)
        finally:
            painter.end()


class ConversationItemDelegate(QStyledItemDelegate):
    """Two-line conversation row: elided title above its relative time."""

    def __init__(self, tokens: Tokens, parent: QObject | None = None):
        super().__init__(parent)
        self._tokens = tokens

    def sizeHint(  # noqa: N802 - Qt API
        self, option: QStyleOptionViewItem, index
    ) -> QSize:
        width = option.rect.width()
        parent = self.parent()
        if width <= 0 and parent is not None:
            width = parent.viewport().width()
        return QSize(max(0, width), CONVERSATION_ITEM_HEIGHT)

    def paint(  # noqa: N802 - Qt API
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index,
    ) -> None:
        tokens = self._tokens
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect)
        selected = bool(
            option.state & QStyle.StateFlag.State_Selected
        )
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)

        background = QPainterPath()
        background.addRoundedRect(rect, RADIUS_SMALL, RADIUS_SMALL)
        if selected:
            painter.fillPath(background, QColor(tokens.accent_subtle))
        elif hovered:
            painter.fillPath(background, QColor(tokens.elevated))

        if selected:
            painter.save()
            painter.setClipPath(background)
            painter.fillRect(
                QRectF(
                    rect.left(),
                    rect.top(),
                    SELECTION_EDGE,
                    rect.height(),
                ),
                QColor(tokens.accent),
            )
            painter.restore()

        title = index.data(CONVERSATION_TITLE_ROLE) or ""
        relative = index.data(CONVERSATION_TIME_ROLE) or ""
        left = rect.left() + SPACING_SM
        width = max(0, int(rect.width() - 2 * SPACING_SM))

        title_font = QFont(option.font)
        title_font.setPixelSize(FONT_BODY)
        time_font = QFont(option.font)
        time_font.setPixelSize(FONT_CAPTION)
        title_metrics = QFontMetrics(title_font)
        time_metrics = QFontMetrics(time_font)
        title_height = title_metrics.height()
        time_height = time_metrics.height()
        title_top = rect.top() + SPACING_SM
        time_top = title_top + title_height + SPACING_XS

        title_color = QColor(
            tokens.text
            if selected or hovered
            else tokens.text_secondary
        )
        if not enabled:
            title_color = QColor(tokens.text_muted)
        painter.setFont(title_font)
        painter.setPen(title_color)
        painter.drawText(
            QRectF(left, title_top, width, title_height),
            int(
                Qt.AlignmentFlag.AlignLeft
                | Qt.AlignmentFlag.AlignVCenter
            ),
            title_metrics.elidedText(
                str(title), Qt.TextElideMode.ElideRight, width
            ),
        )

        painter.setFont(time_font)
        painter.setPen(QColor(tokens.text_muted))
        painter.drawText(
            QRectF(left, time_top, width, time_height),
            int(
                Qt.AlignmentFlag.AlignLeft
                | Qt.AlignmentFlag.AlignVCenter
            ),
            time_metrics.elidedText(
                str(relative), Qt.TextElideMode.ElideRight, width
            ),
        )
        painter.restore()


class ThemedCheckBox(QCheckBox):
    """A checkbox with a token-painted indicator and visible check mark."""

    def __init__(
        self,
        text: str,
        tokens: Tokens,
        parent: QWidget | None = None,
    ):
        super().__init__(text, parent)
        self._tokens = tokens
        self.setMinimumHeight(CHECK_INDICATOR_SIZE)
        self.setProperty("themedIndicator", True)
        repolish(self)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        tokens = self._tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = CHECK_INDICATOR_SIZE
        rect = QRectF(
            self.rect().left(),
            (self.height() - size) / 2,
            size,
            size,
        )
        enabled = self.isEnabled()
        checked = self.isChecked()
        accent = QColor(tokens.accent)
        muted = QColor(tokens.text_muted)
        border = muted if not enabled else QColor(tokens.border)
        if enabled and self.underMouse() and not checked:
            border = accent

        if checked:
            fill = muted if not enabled else accent
            painter.setPen(QPen(fill, 1))
            painter.setBrush(fill)
        else:
            painter.setPen(QPen(border, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, RADIUS_SMALL, RADIUS_SMALL)

        if checked:
            pen = QPen(QColor(tokens.on_accent), 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(
                rect.left() + size * 0.24,
                rect.top() + size * 0.52,
            )
            path.lineTo(
                rect.left() + size * 0.43,
                rect.top() + size * 0.71,
            )
            path.lineTo(
                rect.left() + size * 0.78,
                rect.top() + size * 0.30,
            )
            painter.drawPath(path)

        if enabled and self.hasFocus():
            ring = QRectF(
                rect.left() - 2,
                rect.top() - 2,
                rect.width() + 4,
                rect.height() + 4,
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(accent, 1))
            painter.drawRoundedRect(
                ring, RADIUS_SMALL + 2, RADIUS_SMALL + 2
            )
        painter.end()


class ChatInput(QPlainTextEdit):
    """Multi-line input: Enter sends, Shift+Enter inserts a newline."""

    submit = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if is_enter and not shift:
            self.submit.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(
        self,
        core_service: CoreService,
        *,
        clock=None,
        window_state_store: WindowStateStore | None = None,
    ):
        super().__init__()
        self._core = core_service
        self._tokens: Tokens = tokens_for_app(QApplication.instance())
        self._clock = clock if clock is not None else datetime.now
        self._window_state_store = window_state_store
        self._restored_window_state: WindowState | None = (
            window_state_store.load()
            if window_state_store is not None
            else None
        )
        self._maximized_restored = False
        self._hero_greeting_text = ""
        self._display_name = ""
        self._streaming = False
        self._presence_streaming = False
        self._presence_speaking = False
        self._presence_core_failed = False
        self._presence_speech_error = False
        self._presence_chat_error = False
        self._presence_send_attempted = False
        self._presence_send_was_command = False
        self._assistant_open = False
        self._assistant_has_tokens = False
        self._conversations: dict[int, Conversation] = {}
        self._facts: list[Fact] = []
        self._search_results: list[SearchResult] = []
        self._search_active = False
        self._facts_list_pending = 0
        self._memory_dialog: MemoryDialog | None = None
        self._tools_dialog: ToolsDialog | None = None
        self._confirm_dialog: ConfirmDialog | None = None
        self._tool_lines: list[tuple[str, QTextCursor]] = []
        self._history_seed = 0
        self._copy_previous = ""
        self._current_conversation_id = 0
        self._ui_bridge = QtUIBridge(
            self._core.signals.confirm_requested, self
        )
        self._core.set_ui_bridge(self._ui_bridge)
        self._ui_bridge.clipboard_requested.connect(
            self._on_clipboard_requested
        )
        self._state_save_timer = QTimer(self)
        self._state_save_timer.setSingleShot(True)
        self._state_save_timer.setInterval(STATE_SAVE_DELAY_MS)
        self._state_save_timer.timeout.connect(self._save_window_state)
        # Create AudioPlayer and connect bridge signals
        self._audio_player = AudioPlayer(self)
        self._ui_bridge.play_audio_requested.connect(self._on_play_audio_requested)
        self._ui_bridge.stop_audio_requested.connect(self._audio_player.stop)
        self._audio_player.play_finished.connect(self._ui_bridge.resolve_audio)
        self._audio_player.play_error.connect(
            lambda req_id, kind, msg: self._ui_bridge.resolve_audio(req_id, kind, msg)
        )
        self._setup_ui()
        self._voice_input = VoiceInputController(
            self._core,
            recorder_factory=self._create_recorder,
            before_record=self._before_voice_record,
            after_record=self._after_voice_record,
            parent=self,
        )
        self._voice_input.state_changed.connect(self._on_voice_state_changed)
        self._voice_input.result_ready.connect(self._on_voice_result)
        self._voice_input.failed.connect(self._on_voice_failed)
        self._voice_input.progress.connect(self._on_voice_progress)
        self._voice_input.notice.connect(self._on_voice_notice)
        self._voice_input.level_changed.connect(self._on_voice_level)
        self._voice_input.state_changed.connect(
            self._on_presence_voice_state_changed
        )
        self._voice_input.level_changed.connect(
            self._on_presence_voice_level
        )
        self._on_voice_state_changed(VOICE_IDLE)
        self._connect_signals()

    def _setup_ui(self) -> None:
        """Set up the user interface."""
        settings = getattr(self._core, "_settings", None)
        app_settings = getattr(settings, "app", None)
        self._debug_enabled = bool(getattr(app_settings, "debug", False))
        provider_settings = getattr(settings, "provider", None)
        self._model_text = str(
            getattr(provider_settings, "model", "") or ""
        )
        ui_settings = getattr(settings, "ui", None)
        animations_enabled = bool(
            getattr(ui_settings, "animations", True)
        )
        configured_width = getattr(
            ui_settings, "window_width", DEFAULT_WINDOW_WIDTH
        )
        configured_height = getattr(
            ui_settings, "window_height", DEFAULT_WINDOW_HEIGHT
        )
        self._display_name = str(
            getattr(ui_settings, "display_name", "") or ""
        )

        self.setWindowTitle("FRIDAY 2.0")
        self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        saved = self._restored_window_state
        if saved is not None:
            self.setGeometry(
                saved.x, saved.y, saved.width, saved.height
            )
        else:
            self.resize(
                max(int(configured_width), MIN_WINDOW_WIDTH),
                max(int(configured_height), MIN_WINDOW_HEIGHT),
            )

        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._header = QFrame()
        set_ui_role(self._header, "header")
        self._header.setFixedHeight(HEADER_HEIGHT)
        header_layout = QHBoxLayout(self._header)
        header_layout.setContentsMargins(12, 0, 12, 0)
        header_layout.setSpacing(8)

        self._sidebar_toggle_button = QPushButton()
        self._sidebar_toggle_button.setToolTip(
            "Show/hide conversations (Ctrl+B)"
        )
        set_role(self._sidebar_toggle_button, "ghost")
        self._sidebar_toggle_button.setIcon(
            icon("sidebar", self._tokens.text_secondary, 20)
        )
        self._sidebar_toggle_button.setIconSize(QSize(16, 16))
        self._sidebar_toggle_button.clicked.connect(self._toggle_sidebar)
        header_layout.addWidget(self._sidebar_toggle_button)

        self._presence_orb = PresenceOrb(
            self._tokens,
            animations=animations_enabled,
        )
        header_layout.addWidget(self._presence_orb)

        self._wordmark_label = QLabel("FRIDAY")
        set_ui_role(self._wordmark_label, "wordmark")
        header_layout.addWidget(self._wordmark_label)

        self._status_label = QLabel("Core: running | Idle")
        set_ui_role(self._status_label, "status")
        self._status_label.setProperty("chip", True)
        self._status_label.setFixedHeight(CHIP_HEIGHT)
        repolish(self._status_label)
        header_layout.addWidget(
            self._status_label, 0, Qt.AlignmentFlag.AlignVCenter
        )

        self._facts_status_label = QLabel("Using 0 facts")
        set_ui_role(self._facts_status_label, "muted")
        self._facts_status_label.setProperty("chip", True)
        self._facts_status_label.setFixedHeight(CHIP_HEIGHT)
        repolish(self._facts_status_label)
        header_layout.addWidget(
            self._facts_status_label, 0, Qt.AlignmentFlag.AlignVCenter
        )

        self._model_label = QLabel()
        set_ui_role(self._model_label, "muted")
        self._model_label.setFixedWidth(160)
        self._model_label.setToolTip(self._model_text)
        self._update_model_label()
        header_layout.addWidget(self._model_label)

        header_layout.addStretch(1)

        self._memory_button = QPushButton("Memory")
        self._decorate_button(
            self._memory_button,
            "secondary",
            "brain",
            self._tokens.text_secondary,
        )
        self._memory_button.clicked.connect(self._on_memory_clicked)
        header_layout.addWidget(self._memory_button)

        self._tools_button = QPushButton("Tools")
        self._decorate_button(
            self._tools_button,
            "secondary",
            "wrench",
            self._tokens.text_secondary,
        )
        self._tools_button.clicked.connect(self._on_tools_clicked)
        header_layout.addWidget(self._tools_button)

        # Debug-only control: kept out of every layout on purpose.
        self._ping_button = QPushButton("Ping core")
        set_role(self._ping_button, "ghost")
        self._ping_button.clicked.connect(self._on_ping_clicked)
        self._ping_button.setParent(self._header)
        self._ping_button.adjustSize()
        self._ping_button.setVisible(self._debug_enabled)
        root_layout.addWidget(self._header)

        self._glow_line = HeaderGlowLine(self._tokens)
        root_layout.addWidget(self._glow_line)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setHandleWidth(1)
        self._splitter.setChildrenCollapsible(False)
        root_layout.addWidget(self._splitter, 1)

        self._sidebar = QWidget()
        set_ui_role(self._sidebar, "sidebar")
        self._sidebar.setMinimumWidth(SIDEBAR_MIN_WIDTH)
        sidebar_layout = QVBoxLayout(self._sidebar)
        sidebar_layout.setContentsMargins(12, 12, 12, 12)
        sidebar_layout.setSpacing(8)

        sidebar_title = QLabel("Conversations")
        set_ui_role(sidebar_title, "sectionTitle")
        sidebar_layout.addWidget(sidebar_title)

        self._new_chat_button = QPushButton("New chat")
        self._decorate_button(
            self._new_chat_button,
            "secondary",
            "plus",
            self._tokens.text_secondary,
        )
        self._new_chat_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._new_chat_button.clicked.connect(self._on_new_chat_clicked)
        sidebar_layout.addWidget(self._new_chat_button)

        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Search chats...")
        self._search_box.setClearButtonEnabled(True)
        set_ui_role(self._search_box, "search")
        self._search_box.textChanged.connect(self._on_search_text_changed)
        sidebar_layout.addWidget(self._search_box)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self._search_timer.timeout.connect(self._run_search)

        self._conversation_list = QListWidget()
        self._conversation_list.setMinimumWidth(200)
        self._conversation_list.setMaximumWidth(260)
        self._conversation_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._conversation_list.setItemDelegate(
            ConversationItemDelegate(
                self._tokens, self._conversation_list
            )
        )
        set_ui_role(self._conversation_list, "conversationList")
        self._conversation_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self._conversation_list.customContextMenuRequested.connect(
            self._on_conversation_context_menu
        )
        self._conversation_list.itemClicked.connect(
            self._on_conversation_clicked
        )
        sidebar_layout.addWidget(self._conversation_list, 1)

        self._splitter.addWidget(self._sidebar)
        self._splitter.setCollapsible(0, True)

        main_column = QWidget()
        layout = QVBoxLayout(main_column)
        layout.setSpacing(8)
        layout.setContentsMargins(16, 12, 16, 8)
        self._splitter.addWidget(main_column)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._sidebar_width = SIDEBAR_WIDTH
        self._splitter.setSizes([SIDEBAR_WIDTH, 840])
        if saved is not None:
            self._sidebar_width = saved.sidebar_width
            self._splitter.setSizes(
                [saved.sidebar_width, max(1, saved.width - saved.sidebar_width)]
            )
            if not saved.sidebar_visible:
                self._sidebar.setVisible(False)

        self._transcript = QTextEdit()
        self._transcript.setReadOnly(True)
        set_ui_role(self._transcript, "transcript")
        document = self._transcript.document()
        document.setDefaultStyleSheet(
            transcript_stylesheet(self._tokens)
        )
        document.setDefaultFont(apply_font())
        document.setIndentWidth(SPACING_SM)
        self._transcript_resize_filter = _ResizeFilter(
            self._apply_reading_column, self
        )
        self._transcript.installEventFilter(self._transcript_resize_filter)
        self._stream = AssistantStream(
            self._transcript, self._tokens, self
        )
        self._copy_filter = CopyAnchorFilter(
            self._transcript, self._stream.registry, self._on_copy_code, self
        )
        self._transcript.viewport().installEventFilter(self._copy_filter)
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(1500)
        self._copy_timer.timeout.connect(self._restore_output_label)

        self._transcript_panel = QWidget()
        panel_layout = QGridLayout(self._transcript_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.addWidget(self._transcript, 0, 0)

        self._empty_state = QWidget(self._transcript.viewport())
        self._empty_state.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self._hero_resize_filter = _ResizeFilter(
            self._layout_hero, self
        )
        self._transcript.viewport().installEventFilter(
            self._hero_resize_filter
        )
        hero_layout = QVBoxLayout(self._empty_state)
        hero_layout.setContentsMargins(0, 0, 0, 0)
        hero_layout.setSpacing(SPACING_SM)
        hero_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._hero_orb = PresenceOrb(
            self._tokens,
            diameter=HERO_ORB_SIZE,
            idle_breathing=True,
            animations=animations_enabled,
            parent=self._empty_state,
        )
        hero_layout.addWidget(
            self._hero_orb, 0, Qt.AlignmentFlag.AlignHCenter
        )

        self._hero_greeting = QLabel()
        set_ui_role(self._hero_greeting, "heroTitle")
        self._hero_greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hero_greeting.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        hero_layout.addWidget(
            self._hero_greeting, 0, Qt.AlignmentFlag.AlignHCenter
        )

        self._hero_hint = QLabel(HERO_HINT)
        set_ui_role(self._hero_hint, "heroHint")
        self._hero_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hero_layout.addWidget(
            self._hero_hint, 0, Qt.AlignmentFlag.AlignHCenter
        )

        layout.addWidget(self._transcript_panel, 1)

        self._sidebar_shortcut = QShortcut(
            QKeySequence("Ctrl+B"), self
        )
        self._sidebar_shortcut.activated.connect(self._toggle_sidebar)

        self._composer = QFrame()
        set_ui_role(self._composer, "composer")
        self._composer.setProperty("focused", False)
        composer_layout = QVBoxLayout(self._composer)
        composer_layout.setContentsMargins(10, 10, 10, 10)
        composer_layout.setSpacing(8)

        self._input = ChatInput()
        self._input.setPlaceholderText(
            "Type a message... (Enter sends, Shift+Enter adds a newline)"
        )
        set_ui_role(self._input, "chatInput")
        self._input.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._input.submit.connect(self._on_presence_send_attempted)
        self._input.submit.connect(self._on_send_clicked)
        self._input.submit.connect(self._on_presence_send_clicked)
        self._input.textChanged.connect(self._apply_input_height)
        composer_layout.addWidget(self._input)

        self._composer_filter = _ComposerFocusFilter(self._composer, self)
        self._input.installEventFilter(self._composer_filter)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)

        self._speak_checkbox = ThemedCheckBox(
            "Speak replies", self._tokens
        )
        self._speak_checkbox.setChecked(self._core.speech_enabled)
        self._speak_checkbox.setToolTip(
            _speech_tooltip(self._core.speech_engine)
        )
        self._speak_checkbox.toggled.connect(self._on_speak_toggled)
        button_row.addWidget(self._speak_checkbox)
        button_row.addStretch(1)

        self._stop_speaking_button = QPushButton("Stop speaking")
        self._stop_speaking_button.setEnabled(False)
        self._decorate_button(
            self._stop_speaking_button,
            "secondary",
            "speaker-off",
            self._tokens.text_secondary,
        )
        self._stop_speaking_button.clicked.connect(
            self._on_stop_speaking_clicked
        )
        button_row.addWidget(self._stop_speaking_button)

        self._voice_button = QPushButton("Record voice")
        self._decorate_button(
            self._voice_button,
            "secondary",
            "mic",
            self._tokens.text_secondary,
        )
        self._voice_button.setToolTip(
            "Record speech and insert the recognized text into the message "
            "box. Review and edit it before sending."
        )
        self._voice_button.clicked.connect(self._on_voice_clicked)
        button_row.addWidget(self._voice_button)

        self._stop_button = QPushButton("Stop")
        self._stop_button.setEnabled(False)
        self._decorate_button(
            self._stop_button, "danger-outline", "stop", self._tokens.danger
        )
        self._stop_button.clicked.connect(self._on_stop_clicked)
        self._stop_button.setVisible(False)
        button_row.addWidget(self._stop_button)

        self._send_button = QPushButton("Send")
        self._decorate_button(
            self._send_button, "primary", "send", self._tokens.on_accent
        )
        self._send_button.clicked.connect(self._on_presence_send_attempted)
        self._send_button.clicked.connect(self._on_send_clicked)
        self._send_button.clicked.connect(self._on_presence_send_clicked)
        button_row.addWidget(self._send_button)
        composer_layout.addLayout(button_row)
        layout.addWidget(self._composer)

        self._footer = QWidget()
        set_ui_role(self._footer, "footer")
        self._footer.setFixedHeight(FOOTER_HEIGHT)
        footer_layout = QHBoxLayout(self._footer)
        footer_layout.setContentsMargins(4, 0, 4, 0)
        footer_layout.setSpacing(8)

        self._voice_status_label = QLabel("Voice: idle")
        self._voice_status_label.setToolTip(
            "Voice input only fills the message box; it never sends or runs "
            "commands automatically."
        )
        set_voice_state(self._voice_status_label, VOICE_IDLE)
        footer_layout.addWidget(self._voice_status_label)
        footer_layout.addStretch(1)

        self._output_label = QLabel("Output will appear here...")
        self._output_label.setWordWrap(False)
        self._output_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._output_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._output_label.setMinimumWidth(0)
        set_ui_role(self._output_label, "caption")
        footer_layout.addWidget(self._output_label, 1)
        layout.addWidget(self._footer)

        self._apply_input_height()
        self._layout_hero()
        self._update_empty_state()

    def _apply_input_height(self) -> None:
        """Grow the composer input from one to six lines, then scroll."""
        document = self._input.document()
        line_height = self._input.fontMetrics().lineSpacing()
        frame = (
            int(document.documentMargin()) * 2
            + 2 * self._input.frameWidth()
            + 2 * SPACING_SM
        )
        lines = 0
        block = document.firstBlock()
        while block.isValid():
            block_layout = block.layout()
            count = block_layout.lineCount() if block_layout else 0
            lines += max(1, count)
            block = block.next()
        self._input.setFixedHeight(
            composer_input_height(
                lines * line_height, line_height, frame
            )
        )

    def _update_model_label(self) -> None:
        """Show the configured model name, elided, with the full tooltip."""
        if not self._model_text:
            self._model_label.setText("")
            return
        metrics = self._model_label.fontMetrics()
        width = max(40, self._model_label.width())
        self._model_label.setText(
            metrics.elidedText(
                self._model_text, Qt.TextElideMode.ElideRight, width
            )
        )
        self._model_label.setToolTip(self._model_text)

    def _apply_reading_column(self) -> None:
        """Center the transcript's reading column on resize."""
        margin = reading_column_margin(self._transcript.width())
        if self._transcript.viewportMargins().left() == margin:
            return
        self._transcript.setViewportMargins(margin, 0, margin, 0)

    def _update_empty_state(self) -> None:
        """Show the hero only while the transcript is empty."""
        empty = self._transcript.document().isEmpty()
        if empty and not self._empty_state.isVisible():
            self._refresh_hero_greeting()
            self._layout_hero()
        self._empty_state.setVisible(empty)

    def _layout_hero(self) -> None:
        """Cover exactly the transcript viewport so the hero centers in it."""
        if not hasattr(self, "_empty_state"):
            return
        self._empty_state.setGeometry(self._transcript.viewport().rect())
        self._elide_hero_text()

    def _refresh_hero_greeting(self) -> None:
        """Recompute the greeting when the hero becomes visible."""
        self._hero_greeting_text = greeting_for(
            self._clock(), self._display_name
        )
        self._elide_hero_text()

    def _elide_hero_text(self) -> None:
        """Keep the hero inside the transcript viewport at any width."""
        if not hasattr(self, "_hero_greeting"):
            return
        available = max(
            HERO_ORB_SIZE,
            self._transcript.viewport().width() - 2 * SPACING_XL,
        )
        self._hero_greeting.setMaximumWidth(available)
        metrics = QFontMetrics(self._hero_greeting.font())
        self._hero_greeting.setText(
            metrics.elidedText(
                self._hero_greeting_text,
                Qt.TextElideMode.ElideRight,
                available,
            )
        )
        self._hero_hint.setMaximumWidth(available)

    def _toggle_sidebar(self) -> None:
        """Hide or show the conversation sidebar (session only)."""
        if self._sidebar.isVisible():
            self._sidebar_width = self._sidebar.width()
            self._sidebar.hide()
            self._schedule_state_save()
            return
        self._sidebar.show()
        total = max(self._splitter.width(), self.width())
        self._splitter.setSizes(
            [self._sidebar_width, max(1, total - self._sidebar_width)]
        )
        self._schedule_state_save()

    def _schedule_state_save(self) -> None:
        """Debounce the sidebar-triggered state write."""
        if self._window_state_store is not None:
            self._state_save_timer.start()

    def _save_window_state(self) -> bool:
        """Write the current geometry and sidebar preference."""
        if self._window_state_store is None:
            return False
        rect = (
            self.normalGeometry() if self.isMaximized() else self.geometry()
        )
        width = self._sidebar.width() if self._sidebar.isVisible() else 0
        sidebar_width = max(
            1, width or self._sidebar_width or SIDEBAR_WIDTH
        )
        return self._window_state_store.save(
            WindowState(
                x=rect.x(),
                y=rect.y(),
                width=rect.width(),
                height=rect.height(),
                maximized=self.isMaximized(),
                sidebar_visible=self._sidebar.isVisible(),
                sidebar_width=sidebar_width,
            )
        )

    def showEvent(self, event) -> None:
        """Restore a maximized window once it has been shown."""
        super().showEvent(event)
        saved = self._restored_window_state
        if saved is not None and saved.maximized and not self._maximized_restored:
            self._maximized_restored = True
            self.showMaximized()

    def resizeEvent(self, event) -> None:
        """Keep the reading column, model label, and debug ping placed."""
        super().resizeEvent(event)
        if getattr(self, "_transcript", None) is None:
            return
        self._apply_reading_column()
        self._update_model_label()
        self._layout_hero()
        self._elide_hero_text()
        ping = getattr(self, "_ping_button", None)
        if ping is not None and ping.isVisible():
            ping.move(
                self._header.width() - ping.width() - 12,
                (HEADER_HEIGHT - ping.height()) // 2,
            )

    def _decorate_button(
        self,
        button: QPushButton,
        role: str,
        icon_name: str,
        color: str,
    ) -> None:
        """Apply a theme role and a token-coloured icon to a button."""
        set_role(button, role)
        button.setIcon(icon(icon_name, color, 20))
        button.setIconSize(QSize(16, 16))

    def _connect_signals(self) -> None:
        """Connect core service signals to UI slots."""
        self._core.signals.started.connect(self._on_core_started)
        self._core.signals.started.connect(self._on_presence_core_started)
        self._core.signals.stopped.connect(self._on_core_stopped)
        self._core.signals.stopped.connect(self._on_presence_core_stopped)
        self._core.signals.pong_received.connect(self._on_pong_received)
        self._core.signals.error_occurred.connect(self._on_error)
        self._core.signals.error_occurred.connect(
            self._on_presence_core_failed
        )
        self._core.signals.token.connect(self._on_token)
        self._core.signals.token.connect(self._on_presence_stream_started)
        self._core.signals.message_done.connect(self._on_message_done)
        self._core.signals.message_done.connect(
            self._on_presence_stream_finished
        )
        self._core.signals.chat_error.connect(self._on_chat_error)
        self._core.signals.chat_error.connect(self._on_presence_chat_error)
        self._core.signals.chat_cancelled.connect(self._on_chat_cancelled)
        self._core.signals.chat_cancelled.connect(
            self._on_presence_stream_cancelled
        )
        self._core.signals.conversations_loaded.connect(
            self._on_conversations_loaded
        )
        self._core.signals.conversation_opened.connect(
            self._on_conversation_opened
        )
        self._core.signals.conversation_created.connect(
            self._on_conversation_created
        )
        self._core.signals.conversation_deleted.connect(
            self._on_conversation_deleted
        )
        self._core.signals.memory_error.connect(self._on_memory_error)
        self._core.signals.facts_used.connect(self._on_facts_used)
        self._core.signals.facts_loaded.connect(self._on_facts_loaded)
        self._core.signals.memory_notice.connect(self._on_memory_notice)
        self._core.signals.search_results.connect(self._on_search_results)
        self._core.signals.tool_started.connect(self._on_tool_started)
        self._core.signals.tool_finished.connect(self._on_tool_finished)
        self._core.signals.confirm_requested.connect(
            self._on_confirm_requested
        )
        # Speech signals
        self._core.signals.speech_started.connect(self._on_speech_started)
        self._core.signals.speech_started.connect(
            self._on_presence_speech_started
        )
        self._core.signals.speech_finished.connect(self._on_speech_finished)
        self._core.signals.speech_finished.connect(
            self._on_presence_speech_finished
        )
        self._core.signals.speech_error.connect(self._on_speech_error)
        self._core.signals.speech_error.connect(
            self._on_presence_speech_error
        )
        self._core.signals.speech_notice.connect(self._on_speech_notice)

    # ------------------------------------------------------------------
    # Transcript helpers
    # ------------------------------------------------------------------
    def _cursor_at_end(self) -> QTextCursor:
        cursor = self._transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        return cursor

    def _block_format(self) -> QTextBlockFormat:
        block_format = QTextBlockFormat()
        block_format.setLineHeight(
            150,
            QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
        )
        block_format.setTopMargin(4)
        block_format.setBottomMargin(4)
        return block_format

    def _start_block(self, cursor: QTextCursor) -> None:
        block_format = self._block_format()
        if self._transcript.document().isEmpty():
            cursor.setBlockFormat(block_format)
        else:
            cursor.insertBlock(block_format)

    def _commit(self, cursor: QTextCursor) -> None:
        self._transcript.setTextCursor(cursor)
        self._transcript.ensureCursorVisible()
        self._update_empty_state()

    def _body_format(self, size: int = FONT_BODY) -> QTextCharFormat:
        text_format = QTextCharFormat()
        text_format.setForeground(QColor(self._tokens.text))
        font = QFont(self._transcript.font())
        font.setPixelSize(size)
        text_format.setFont(font)
        return text_format

    def _prefix_format(
        self, color: str, size: int = FONT_BODY
    ) -> QTextCharFormat:
        text_format = self._body_format(size)
        text_format.setForeground(QColor(color))
        font = QTextCharFormat(text_format).font()
        font.setWeight(QFont.Weight.DemiBold)
        text_format.setFont(font)
        return text_format

    def _band_blocks(
        self,
        start: int,
        end: int,
        background: str,
        top: int,
        bottom: int,
        side: int = 0,
    ) -> None:
        """Paint a continuous token-coloured band over inserted blocks."""
        document = self._transcript.document()
        block = document.findBlock(start)
        last = document.findBlock(max(start, end - 1))
        first = True
        while block.isValid():
            block_format = QTextBlockFormat(block.blockFormat())
            block_format.setBackground(QColor(background))
            block_format.setLeftMargin(side)
            block_format.setRightMargin(side)
            block_format.setTopMargin(top if first else 2)
            block_format.setBottomMargin(bottom if block == last else 2)
            cursor = QTextCursor(block)
            cursor.setBlockFormat(block_format)
            if block == last:
                break
            block = block.next()
            first = False

    def _error_color(self) -> QColor:
        return QColor(self._tokens.danger)

    def _cancelled_color(self) -> QColor:
        return QColor(self._tokens.warning)

    def _tool_color(self) -> QColor:
        return QColor(self._tokens.warning)

    def _append_tool_started(self, name: str, args_summary: str) -> None:
        """Append a tool activity line and remember its cursor position."""
        if self._assistant_open:
            self._stream.finish()
            self._assistant_open = False
            self._assistant_has_tokens = False
        cursor = self._cursor_at_end()
        self._start_block(cursor)
        start = cursor.position()
        cursor.insertText(
            "Tool: ",
            self._prefix_format(self._tokens.warning),
        )
        body = QTextCharFormat()
        body.setForeground(self._tool_color())
        cursor.insertText(f"{name}({args_summary})", body)
        position = cursor.position()
        self._band_blocks(
            start, position, self._tokens.accent_subtle, 6, 6
        )
        self._commit(cursor)
        # A cursor tracks its block through later edits above it, unlike a
        # raw character offset which would go stale.
        self._tool_lines.append((name, QTextCursor(cursor)))

    def _finish_tool_line(
        self, name: str, status: str, summary: str
    ) -> None:
        """Insert the real status after the matching tool activity line."""
        position = None
        for index in range(len(self._tool_lines) - 1, -1, -1):
            line_name, line_cursor = self._tool_lines[index]
            if line_name == name:
                position = QTextCursor(line_cursor)
                self._tool_lines.pop(index)
                break

        if position is None or position.isNull():
            cursor = self._cursor_at_end()
            self._start_block(cursor)
            start = cursor.position()
            status_format = QTextCharFormat()
            status_format.setForeground(
                self._error_color()
                if status in ("error", "denied")
                else self._tool_color()
            )
            status_format.setFontWeight(QFont.Weight.Bold)
            cursor.insertText(
                f"Tool: {name} -> {status}", status_format
            )
            if summary:
                cursor.insertText(f": {summary}", self._body_format())
            self._band_blocks(
                start, cursor.position(), self._tokens.accent_subtle, 6, 6
            )
            self._commit(cursor)
            return

        cursor = position
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        status_format = QTextCharFormat()
        status_format.setForeground(
            self._error_color()
            if status in ("error", "denied")
            else self._tool_color()
        )
        status_format.setFontWeight(QFont.Weight.Bold)
        cursor.insertText(f" -> {status}", status_format)
        if summary:
            cursor.insertText(f": {summary}", self._body_format())
        self._commit(self._cursor_at_end())

    def _append_user(self, text: str) -> None:
        cursor = self._cursor_at_end()
        self._start_block(cursor)
        start = cursor.position()
        cursor.insertText(
            "You: ", self._prefix_format(self._tokens.text_secondary)
        )
        cursor.insertText(text, self._body_format())
        self._band_blocks(
            start, cursor.position(), self._tokens.elevated, 10, 10
        )
        self._commit(cursor)

    def _begin_assistant(self) -> None:
        self._stream.begin()
        self._assistant_open = True
        self._assistant_has_tokens = False

    def _append_token(self, text: str) -> None:
        if not self._assistant_open:
            self._begin_assistant()
        self._stream.append_token(text)
        self._assistant_has_tokens = True

    def _insert_marker(self, text: str, color: QColor) -> None:
        self._stream.marker(text, color)

    def _append_error(self, kind: str, message: str) -> None:
        cursor = self._cursor_at_end()
        self._start_block(cursor)
        start = cursor.position()
        error_color = self._error_color()
        cursor.insertText(
            f"Error [{kind}]: ",
            self._prefix_format(self._tokens.danger),
        )
        body = QTextCharFormat()
        body.setForeground(error_color)
        cursor.insertText(message, body)
        self._band_blocks(
            start, cursor.position(), self._tokens.danger_subtle, 6, 6
        )
        self._commit(cursor)

    def _append_notice(self, text: str, kind: str = "memory") -> None:
        """Append a memory/command confirmation line."""
        cursor = self._cursor_at_end()
        self._start_block(cursor)
        color = (
            self._tokens.success
            if kind == "speech"
            else self._tokens.text_secondary
        )
        prefix = self._prefix_format(color, FONT_CAPTION)
        cursor.insertText("Memory: ", prefix)
        body = self._body_format(FONT_CAPTION)
        if kind == "speech":
            body.setForeground(QColor(self._tokens.success))
        else:
            body.setForeground(QColor(self._tokens.text_muted))
        cursor.insertText(text, body)
        self._commit(cursor)

    def _on_copy_code(self, code: str) -> None:
        """Copy the raw fence contents on an explicit user click."""
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(code)
        self._copy_previous = self._output_label.text()
        self._output_label.setText("Copied code")
        self._copy_timer.start()

    def _restore_output_label(self) -> None:
        if self._output_label.text() == "Copied code":
            self._output_label.setText(self._copy_previous)

    # ------------------------------------------------------------------
    # Streaming state
    # ------------------------------------------------------------------
    def _set_streaming(self, streaming: bool) -> None:
        self._streaming = streaming
        self._send_button.setEnabled(not streaming)
        self._stop_button.setEnabled(streaming)
        self._stop_button.setVisible(streaming)
        if self._core.is_running:
            state = "Streaming..." if streaming else "Idle"
            self._status_label.setText(f"Core: running | {state}")

    # ------------------------------------------------------------------
    # Chat slots
    # ------------------------------------------------------------------
    @Slot()
    def _on_send_clicked(self) -> None:
        text = self._input.toPlainText().strip()
        if not text:
            return

        self._input.clear()
        self._append_user(text)

        command = parse_command(text)
        if command is not None:
            name, _ = command
            if name == "/facts":
                self._facts_list_pending += 1
            try:
                self._core.send_command(text)
            except Exception as exc:
                if name == "/facts" and self._facts_list_pending:
                    self._facts_list_pending -= 1
                self._append_error(exc.__class__.__name__, str(exc))
            return

        self._begin_assistant()
        self._set_streaming(True)

        try:
            self._core.chat_send(text)
        except Exception as exc:
            self._assistant_open = False
            self._append_error(exc.__class__.__name__, str(exc))
            self._set_streaming(False)

    @Slot()
    def _on_stop_clicked(self) -> None:
        self._output_label.setText("Cancelling...")
        self._core.cancel_chat()

    @Slot()
    def _on_new_chat_clicked(self) -> None:
        if self._streaming:
            self._output_label.setText(
                "Stop the current reply before starting a new chat."
            )
            return
        try:
            self._core.new_conversation()
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))
            self._set_streaming(False)

    @Slot(str)
    def _on_token(self, text: str) -> None:
        self._append_token(text)

    @Slot(str)
    def _on_message_done(self, full_text: str) -> None:
        self._stream.finish(full_text)
        self._assistant_open = False
        self._set_streaming(False)
        self._output_label.setText(
            f"Reply complete ({len(full_text)} characters)"
        )

    @Slot(str, str)
    def _on_chat_error(self, kind: str, message: str) -> None:
        self._close_confirm_dialog()
        if self._assistant_open and self._assistant_has_tokens:
            self._insert_marker(" [incomplete]", self._error_color())
        self._assistant_open = False
        self._assistant_has_tokens = False
        self._tool_lines.clear()
        self._append_error(kind, message)
        self._set_streaming(False)
        self._output_label.setText(f"Request failed: {kind}")

    @Slot()
    def _on_chat_cancelled(self) -> None:
        self._close_confirm_dialog()
        if self._assistant_open:
            marker = " [cancelled]"
            if not self._assistant_has_tokens:
                marker = " [cancelled before any output]"
            self._insert_marker(marker, self._cancelled_color())
        self._assistant_open = False
        self._assistant_has_tokens = False
        self._tool_lines.clear()
        self._set_streaming(False)
        self._output_label.setText("Reply cancelled")

    # ------------------------------------------------------------------
    # Tool slots
    # ------------------------------------------------------------------
    @Slot(str, str)
    def _on_tool_started(self, name: str, args_summary: str) -> None:
        self._append_tool_started(name, args_summary)
        self._status_label.setText("Core: running | Running tool…")
        self._output_label.setText("Running tool…")

    @Slot(str, str, str)
    def _on_tool_finished(
        self, name: str, status: str, summary: str
    ) -> None:
        self._finish_tool_line(name, status, summary)
        state = "Streaming..." if self._streaming else "Idle"
        self._status_label.setText(f"Core: running | {state}")
        detail = f": {summary}" if summary else ""
        self._output_label.setText(f"Tool {name} -> {status}{detail}")

    @Slot(str, str, str, str)
    def _on_confirm_requested(
        self,
        request_id: str,
        tool: str,
        description: str,
        args_summary: str,
    ) -> None:
        self._output_label.setText(f"Waiting for approval: {tool}")
        dialog = ConfirmDialog(
            tool, description, args_summary, self
        )
        self._confirm_dialog = dialog
        try:
            approved = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._confirm_dialog = None
            dialog.deleteLater()
        self._core.confirm_response(request_id, approved)

    @Slot(str)
    def _on_clipboard_requested(self, request_id: str) -> None:
        """Read the clipboard on the UI thread and resolve the bridge."""
        text: str | None = None
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                mime_data = clipboard.mimeData()
                if mime_data is not None and mime_data.hasText():
                    text = clipboard.text()
        except Exception:
            text = None
        self._ui_bridge.resolve_clipboard(request_id, text)

    @Slot(str, str)
    def _on_play_audio_requested(self, request_id: str, path: str) -> None:
        """Handle play audio request from the bridge."""
        if self._core.is_microphone_active:
            # A request queued just before the gate opened must not play
            # into the microphone; resolve it without touching the player.
            self._ui_bridge.resolve_audio(request_id)
            return
        self._audio_player.play(path, request_id)

    @Slot()
    def _on_speech_started(self) -> None:
        """Speech playback started."""
        self._status_label.setText("Core: running | Speaking…")
        self._stop_speaking_button.setEnabled(True)

    def _clear_speaking_status(self) -> None:
        """Restore the normal status line after speech ended."""
        state = "Streaming…" if self._streaming else "Idle"
        self._status_label.setText(f"Core: running | {state}")

    @Slot()
    def _on_speech_finished(self) -> None:
        """Speech playback finished."""
        self._stop_speaking_button.setEnabled(False)
        self._clear_speaking_status()

    @Slot(str, str)
    def _on_speech_error(self, kind: str, message: str) -> None:
        """Speech playback error."""
        self._stop_speaking_button.setEnabled(False)
        self._clear_speaking_status()
        self._append_error(kind, message)
        self._output_label.setText(f"Speech error: {kind}")

    @Slot(bool)
    def _on_speak_toggled(self, checked: bool) -> None:
        """Apply the session speech setting to the core service."""
        self._core.set_speech_enabled_sync(checked)

    @Slot()
    def _on_stop_speaking_clicked(self) -> None:
        """Stop the current speech from the UI thread."""
        self._stop_speaking_button.setEnabled(False)
        self._core.stop_speaking()

    @Slot(str)
    def _on_speech_notice(self, message: str) -> None:
        """Speech notice (e.g., privacy skip)."""
        self._append_notice(message, kind="speech")
        self._output_label.setText(message)

    # ------------------------------------------------------------------
    # Presence slots (read-only views of existing state)
    # ------------------------------------------------------------------
    @Slot()
    def _update_presence(self) -> None:
        """Push existing voice, stream, speech, and core state to the orb."""
        voice_state = self._voice_input.state
        streaming = self._streaming or self._presence_streaming
        core_ok = not (
            self._presence_core_failed
            or self._presence_speech_error
            or self._presence_chat_error
        )
        for orb in (self._presence_orb, self._hero_orb):
            orb.set_inputs(
                voice_state,
                streaming,
                self._presence_speaking,
                core_ok,
            )

    @Slot(str)
    def _on_presence_voice_state_changed(self, state: str) -> None:
        """Refresh presence after the voice controller changes state."""
        self._update_presence()

    @Slot(float)
    def _on_presence_voice_level(self, level: float) -> None:
        """Forward the existing microphone level to both orbs only."""
        self._presence_orb.set_mic_level(level)
        self._hero_orb.set_mic_level(level)

    @Slot()
    def _on_presence_send_attempted(self) -> None:
        """Snapshot a send attempt before the existing send handler runs."""
        text = self._input.toPlainText().strip()
        self._presence_send_attempted = bool(text)
        self._presence_send_was_command = (
            parse_command(text) is not None if text else False
        )

    @Slot()
    def _on_presence_send_clicked(self) -> None:
        """Refresh presence after the existing send handler runs."""
        attempted = self._presence_send_attempted
        was_command = self._presence_send_was_command
        self._presence_send_attempted = False
        self._presence_send_was_command = False

        if attempted:
            self._presence_chat_error = False
            synchronous_failure = (
                not was_command
                and not self._streaming
                and not self._assistant_open
            ) or (
                was_command
                and not self._core.is_running
            )
            if synchronous_failure:
                self._presence_chat_error = True
        self._update_presence()

    @Slot(str)
    def _on_presence_stream_started(self, text: str) -> None:
        """Treat the first existing stream token as visible thinking."""
        self._presence_streaming = True
        self._presence_chat_error = False
        self._presence_speech_error = False
        self._update_presence()

    @Slot(str)
    def _on_presence_stream_finished(self, text: str) -> None:
        """Clear presence after the existing stream finishes."""
        self._presence_streaming = False
        self._update_presence()

    @Slot()
    def _on_presence_stream_cancelled(self) -> None:
        """Clear presence after the existing stream is cancelled."""
        self._presence_streaming = False
        self._update_presence()

    @Slot(str, str)
    def _on_presence_chat_error(self, kind: str, message: str) -> None:
        """Show the existing chat failure without changing core behaviour."""
        self._presence_streaming = False
        self._presence_chat_error = True
        self._update_presence()

    @Slot()
    def _on_presence_core_started(self) -> None:
        """Clear a previous core failure when the core starts."""
        self._presence_core_failed = False
        self._presence_chat_error = False
        self._presence_speech_error = False
        self._update_presence()

    @Slot()
    def _on_presence_core_stopped(self) -> None:
        """Clear transient activity when the existing core stops."""
        self._presence_streaming = False
        self._presence_speaking = False
        self._presence_chat_error = False
        self._presence_speech_error = False
        self._update_presence()

    @Slot(str)
    def _on_presence_core_failed(self, error: str) -> None:
        """Show the existing core failure signal."""
        self._presence_core_failed = True
        self._update_presence()

    @Slot()
    def _on_presence_speech_started(self) -> None:
        """Show speech while the existing playback signal is active."""
        self._presence_speaking = True
        self._presence_speech_error = False
        self._update_presence()

    @Slot()
    def _on_presence_speech_finished(self) -> None:
        """Clear speech after the existing playback finishes."""
        self._presence_speaking = False
        self._update_presence()

    @Slot(str, str)
    def _on_presence_speech_error(self, kind: str, message: str) -> None:
        """Show the existing speech failure."""
        self._presence_speaking = False
        self._presence_speech_error = True
        self._update_presence()

    # ------------------------------------------------------------------
    # Voice-input slots
    # ------------------------------------------------------------------
    def _create_recorder(self) -> AudioRecorder:
        """Build the UI-thread recorder from the configured voice options."""
        return AudioRecorder(**self._core.recording_options)

    def _before_voice_record(self) -> None:
        """Close Aria's mouth before the microphone opens (UI thread)."""
        self._core.set_microphone_active(True)
        self._core.stop_speaking()
        self._audio_player.stop()

    def _after_voice_record(self) -> None:
        """Reopen speech once the microphone is closed."""
        self._core.set_microphone_active(False)

    @Slot()
    def _on_voice_clicked(self) -> None:
        """Start, stop, or cancel voice input depending on the state."""
        try:
            self._voice_input.toggle()
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))
            self._output_label.setText("Voice input failed")

    @Slot(str)
    def _on_voice_state_changed(self, state: str) -> None:
        labels = {
            VOICE_IDLE: "Voice: idle",
            VOICE_RECORDING: "Voice: listening...",
            VOICE_PROCESSING: "Voice: transcribing...",
            VOICE_COMPLETED: "Voice: ready - edit and send",
            VOICE_ERROR: "Voice: error - try again",
        }
        buttons = {
            VOICE_IDLE: "Record voice",
            VOICE_RECORDING: "Stop & transcribe",
            VOICE_PROCESSING: "Cancel transcription",
            VOICE_COMPLETED: "Record again",
            VOICE_ERROR: "Try again",
        }
        self._voice_status_label.setText(labels.get(state, "Voice"))
        self._voice_button.setText(buttons.get(state, "Record voice"))
        self._voice_button.setEnabled(self._core.is_running)
        if state in VOICE_STATES:
            set_voice_state(self._voice_status_label, state)
        recording = state == VOICE_RECORDING
        icon_name = "mic-active" if recording else "mic"
        icon_color = (
            self._tokens.accent if recording else self._tokens.text_secondary
        )
        self._voice_button.setIcon(icon(icon_name, icon_color, 20))
        if state == VOICE_RECORDING:
            self._output_label.setText(
                "Listening... click the microphone button again to stop."
            )
        elif state == VOICE_PROCESSING:
            self._output_label.setText("Transcribing speech...")

    @Slot(object)
    def _on_voice_result(self, result: VoiceInputResult) -> None:
        """Insert recognized text for editing; never send it automatically."""
        self._insert_voice_text(result.text)
        language = result.language or "unknown"
        self._output_label.setText(
            f"Voice ready ({language}, "
            f"{result.language_probability:.0%}): edit and send."
        )

    @Slot(str, str)
    def _on_voice_failed(self, kind: str, message: str) -> None:
        self._append_error(kind, message)
        self._output_label.setText(f"Voice input failed: {kind}")

    @Slot(str)
    def _on_voice_progress(self, message: str) -> None:
        if self._voice_input.state in (VOICE_RECORDING, VOICE_PROCESSING):
            short = message.strip()
            if len(short) > 48:
                short = short[:45].rstrip() + "..."
            self._voice_status_label.setText(f"Voice: {short}")
            self._voice_status_label.setToolTip(message)

    @Slot(str)
    def _on_voice_notice(self, message: str) -> None:
        self._output_label.setText(message)

    @Slot(float)
    def _on_voice_level(self, level: float) -> None:
        if self._voice_input.state == VOICE_RECORDING:
            self._voice_status_label.setText(
                f"Voice: listening... {int(max(0.0, min(1.0, level)) * 100)}%"
            )

    def _insert_voice_text(self, text: str) -> None:
        """Append recognized text to the chat input as editable text."""
        cleaned = text.strip()
        if not cleaned:
            return
        existing = self._input.toPlainText()
        if existing and not existing.endswith((" ", "\n", "\t")):
            cleaned = " " + cleaned
        cursor = self._input.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._input.setTextCursor(cursor)
        self._input.insertPlainText(cleaned)
        self._input.setFocus()

    def _close_confirm_dialog(self) -> None:
        dialog = self._confirm_dialog
        if dialog is not None:
            dialog.reject()

    @Slot()
    def _on_tools_clicked(self) -> None:
        if not self._core.is_running:
            self._append_error(
                "CoreNotRunning", "Tools are unavailable while core is stopped."
            )
            return
        dialog = ToolsDialog(self._core, self)
        self._tools_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._tools_dialog = None
            dialog.deleteLater()

    @Slot()
    def _on_tools_loaded(self, tools: list, rows: list) -> None:
        if self._tools_dialog is not None:
            self._tools_dialog.set_contents(tools, rows)

    # ------------------------------------------------------------------
    # Conversation slots
    # ------------------------------------------------------------------
    @Slot(list)
    def _on_conversations_loaded(
        self, conversations: list[Conversation]
    ) -> None:
        self._conversations = {
            conversation.id: conversation for conversation in conversations
        }
        if not self._search_active:
            self._render_conversations(conversations)

    def _render_conversations(
        self, conversations: list[Conversation]
    ) -> None:
        self._conversation_list.clear()
        for conversation in conversations:
            title = conversation.title
            relative = _relative_time(conversation.updated_at)
            item = QListWidgetItem(f"{title}   {relative}")
            item.setData(
                Qt.ItemDataRole.UserRole, conversation.id
            )
            item.setData(CONVERSATION_TITLE_ROLE, title)
            item.setData(CONVERSATION_TIME_ROLE, relative)
            item.setToolTip(conversation.title)
            self._conversation_list.addItem(item)
        self._select_conversation(self._current_conversation_id)

    @Slot(str)
    def _on_search_text_changed(self, text: str) -> None:
        if not text.strip():
            self._search_timer.stop()
            self._search_active = False
            self._search_results = []
            self._render_conversations(list(self._conversations.values()))
            return
        self._search_timer.start()

    @Slot()
    def _run_search(self) -> None:
        query = self._search_box.text().strip()
        if not query:
            self._search_active = False
            self._render_conversations(list(self._conversations.values()))
            return
        try:
            self._core.search_chats(query)
        except Exception as exc:
            self._search_active = False
            self._append_error(exc.__class__.__name__, str(exc))
            self._render_conversations(list(self._conversations.values()))

    @Slot(list)
    def _on_search_results(self, results: list[SearchResult]) -> None:
        if not self._search_box.text().strip():
            self._search_active = False
            self._render_conversations(list(self._conversations.values()))
            return
        self._search_active = True
        self._search_results = list(results)
        self._conversation_list.clear()
        for result in self._search_results:
            snippet = result.snippet or result.role
            title = result.conversation_title
            relative = _relative_time(result.created_at)
            item = QListWidgetItem(
                f"{title}\n{snippet}   {relative}"
            )
            item.setData(
                Qt.ItemDataRole.UserRole, result.conversation_id
            )
            item.setData(CONVERSATION_TITLE_ROLE, title)
            item.setData(CONVERSATION_TIME_ROLE, relative)
            item.setToolTip(snippet)
            self._conversation_list.addItem(item)
        self._select_conversation(self._current_conversation_id)

    @Slot(int, list)
    def _on_conversation_opened(
        self, conversation_id: int, messages: list[StoredMessage]
    ) -> None:
        self._current_conversation_id = conversation_id
        self._render_messages(messages)
        self._select_conversation(conversation_id)
        if conversation_id == 0:
            self._output_label.setText("New chat")
        else:
            self._output_label.setText(
                f"Opened conversation "
                f"({len(messages)} messages)"
            )

    @Slot(int, str)
    def _on_conversation_created(
        self, conversation_id: int, title: str
    ) -> None:
        self._current_conversation_id = conversation_id
        self._select_conversation(conversation_id)

    @Slot(int)
    def _on_conversation_deleted(self, conversation_id: int) -> None:
        if conversation_id == self._current_conversation_id:
            self._current_conversation_id = 0
            self._assistant_open = False
            self._assistant_has_tokens = False
            self._stream.reset()
            self._transcript.clear()
            self._set_streaming(False)
            self._update_empty_state()
        self._output_label.setText("Conversation deleted")
        if self._search_active:
            self._run_search()

    @Slot(str, str)
    def _on_memory_error(self, kind: str, message: str) -> None:
        self._facts_list_pending = 0
        self._append_error(kind, message)
        self._output_label.setText(f"Memory error: {kind}")

    @Slot(int)
    def _on_facts_used(self, count: int) -> None:
        self._facts_status_label.setText(f"Using {count} facts")

    @Slot(list)
    def _on_facts_loaded(self, facts: list[Fact]) -> None:
        self._facts = list(facts)
        if self._memory_dialog is not None:
            self._memory_dialog.set_facts(self._facts)
        if self._facts_list_pending > 0:
            self._facts_list_pending -= 1
            self._append_facts_list(self._facts)

    def _append_facts_list(self, facts: list[Fact]) -> None:
        if not facts:
            self._append_notice("No facts saved.")
            return
        lines = [f"Facts ({len(facts)}):"]
        lines.extend(f"{fact.id}. {fact.content}" for fact in facts)
        self._append_notice("\n".join(lines))

    @Slot(str)
    def _on_memory_notice(self, text: str) -> None:
        self._append_notice(text)
        self._output_label.setText(text)

    @Slot()
    def _on_memory_clicked(self) -> None:
        if not self._core.is_running:
            self._append_error(
                "CoreNotRunning", "Memory is unavailable while core is stopped."
            )
            return
        try:
            self._core.refresh_facts()
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))
            return
        dialog = MemoryDialog(self._core, self._facts, self)
        self._memory_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._memory_dialog = None
            dialog.deleteLater()

    def _on_conversation_clicked(self, item: QListWidgetItem) -> None:
        conversation_id = item.data(Qt.ItemDataRole.UserRole)
        if conversation_id is None:
            return
        if self._streaming:
            self._output_label.setText(
                "Stop the current reply before opening another conversation."
            )
            self._select_conversation(self._current_conversation_id)
            return
        try:
            self._core.open_conversation(int(conversation_id))
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))

    @Slot(QPoint)
    def _on_conversation_context_menu(self, position) -> None:
        item = self._conversation_list.itemAt(position)
        if item is None:
            return
        conversation_id = item.data(Qt.ItemDataRole.UserRole)
        if conversation_id is None:
            return
        conversation = self._conversations.get(int(conversation_id))
        if conversation is None:
            return

        menu = QMenu(self)
        rename_action = menu.addAction(
            icon("edit", self._tokens.text_secondary, 16), "Rename"
        )
        delete_action = menu.addAction(
            icon("trash", self._tokens.danger, 16), "Delete"
        )
        chosen = menu.exec(
            self._conversation_list.viewport().mapToGlobal(position)
        )
        if chosen == rename_action:
            self._rename_conversation(conversation)
        elif chosen == delete_action:
            self._delete_conversation(conversation)

    def _rename_conversation(self, conversation: Conversation) -> None:
        title, accepted = QInputDialog.getText(
            self,
            "Rename conversation",
            "Title:",
            QLineEdit.EchoMode.Normal,
            conversation.title,
        )
        if not accepted:
            return
        title = title.strip()
        if not title:
            self._output_label.setText("Conversation title cannot be empty.")
            return
        try:
            self._core.rename_conversation(conversation.id, title)
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))

    def _delete_conversation(self, conversation: Conversation) -> None:
        if self._streaming:
            self._output_label.setText(
                "Stop the current reply before deleting a conversation."
            )
            return
        answer = QMessageBox.question(
            self,
            "Delete conversation",
            f'Delete "{conversation.title}" and all of its messages?',
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._core.delete_conversation(conversation.id)
        except Exception as exc:
            self._append_error(exc.__class__.__name__, str(exc))

    def _select_conversation(self, conversation_id: int) -> None:
        for row in range(self._conversation_list.count()):
            item = self._conversation_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == conversation_id:
                self._conversation_list.setCurrentItem(item)
                return

    def _render_messages(self, messages: list[StoredMessage]) -> None:
        started = time.perf_counter()
        self._stream.reset()
        self._transcript.clear()
        self._assistant_open = False
        self._assistant_has_tokens = False
        for message in messages:
            if message.role == "user":
                self._append_user(message.content)
            elif message.role == "assistant":
                self._begin_assistant()
                if message.content:
                    self._append_token(message.content)
                self._assistant_open = False
                self._assistant_has_tokens = False
                self._stream.finish(message.content)
                if message.status == STATUS_INCOMPLETE:
                    self._insert_marker(
                        " (incomplete)", self._error_color()
                    )
        self._set_streaming(False)
        self._update_empty_state()
        elapsed = (time.perf_counter() - started) * 1000.0
        logger.info(
            "Rendered conversation: %d messages in %.1f ms",
            len(messages),
            elapsed,
        )

    # ------------------------------------------------------------------
    # Core status / ping slots
    # ------------------------------------------------------------------
    @Slot()
    def _on_core_started(self) -> None:
        self._status_label.setText("Core: running | Idle")
        self._ping_button.setEnabled(True)
        self._voice_button.setEnabled(True)

    @Slot()
    def _on_ping_clicked(self) -> None:
        try:
            self._core.send_ping("ui-ping")
            self._output_label.setText("Sent ping...")
        except Exception as e:
            self._output_label.setText(f"Error sending ping: {e}")

    @Slot(str)
    def _on_pong_received(self, message: str) -> None:
        self._output_label.setText(message)

    @Slot(str)
    def _on_error(self, error: str) -> None:
        self._append_error("CoreError", error)
        self._status_label.setText("Core: error")

    @Slot()
    def _on_core_stopped(self) -> None:
        self._status_label.setText("Core: stopped")
        self._ping_button.setEnabled(False)
        self._memory_button.setEnabled(False)
        self._tools_button.setEnabled(False)
        self._send_button.setEnabled(False)
        self._stop_button.setEnabled(False)
        self._new_chat_button.setEnabled(False)
        self._stop_speaking_button.setEnabled(False)
        self._voice_button.setEnabled(False)

    def set_core_failed(self, message: str) -> None:
        """Mark the core as failed and disable core-dependent controls."""
        self._status_label.setText(f"Core: failed - {message}")
        self._ping_button.setEnabled(False)
        self._memory_button.setEnabled(False)
        self._tools_button.setEnabled(False)
        self._send_button.setEnabled(False)
        self._stop_button.setEnabled(False)
        self._new_chat_button.setEnabled(False)
        self._conversation_list.setEnabled(False)
        self._stop_speaking_button.setEnabled(False)
        self._speak_checkbox.setEnabled(False)
        self._voice_button.setEnabled(False)

    def closeEvent(self, event) -> None:
        """Save geometry, deny pending requests, and stop the core."""
        self._save_window_state()
        self._close_confirm_dialog()
        # Discard a recording and stop speech before tearing the core down.
        self._voice_input.dispose()
        self._core.stop_speaking()
        self._ui_bridge.shutdown()
        self._core.stop()
        event.accept()


def create_application() -> QApplication:
    """Create and configure the QApplication."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    app.setApplicationName("FRIDAY 2.0")
    app.setApplicationVersion("0.1.0")
    return app
