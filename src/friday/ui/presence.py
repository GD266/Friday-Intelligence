"""Read-only visual presence indicator for FRIDAY's current activity.

The pure :func:`resolve_presence` function maps existing application state
to one presentation state.  :class:`PresenceOrb` renders that state with a
small, CPU-only QPainter widget; it never changes application behaviour.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QGuiApplication,
    QPainter,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from friday.ui.theme import Tokens, tokens_for_app

PRESENCE_IDLE = "idle"
PRESENCE_LISTENING = "listening"
PRESENCE_TRANSCRIBING = "transcribing"
PRESENCE_THINKING = "thinking"
PRESENCE_SPEAKING = "speaking"
PRESENCE_ERROR = "error"

PRESENCE_STATES = (
    PRESENCE_IDLE,
    PRESENCE_LISTENING,
    PRESENCE_TRANSCRIBING,
    PRESENCE_THINKING,
    PRESENCE_SPEAKING,
    PRESENCE_ERROR,
)
ANIMATING_PRESENCE_STATES = frozenset(
    {
        PRESENCE_LISTENING,
        PRESENCE_TRANSCRIBING,
        PRESENCE_THINKING,
        PRESENCE_SPEAKING,
    }
)

PRESENCE_LABELS = {
    PRESENCE_IDLE: "Idle",
    PRESENCE_LISTENING: "Listening",
    PRESENCE_TRANSCRIBING: "Transcribing",
    PRESENCE_THINKING: "Thinking",
    PRESENCE_SPEAKING: "Speaking",
    PRESENCE_ERROR: "Error",
}

ORB_SIZE = 28
LARGE_ORB_SIZE = 64
IDLE_BREATH_PERIOD_MS = 4000
RING_ROTATION_PERIOD_MS = 30000
TIMER_INTERVAL_MS = 33
THINKING_PERIOD_MS = 2400
SPEAKING_PERIOD_MS = 1500


def _is_error(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> bool:
    return not core_ok or voice_state == PRESENCE_ERROR


def _is_listening(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> bool:
    return voice_state == "recording"


def _is_transcribing(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> bool:
    return voice_state == "processing"


def _is_thinking(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> bool:
    return bool(streaming)


def _is_speaking(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> bool:
    return bool(speaking)


# The table is ordered by priority.  Keeping the order explicit makes the
# conflict rules visible and straightforward to test.
_PRESENCE_RULES: tuple[
    tuple[
        str,
        Callable[[str, bool, bool, bool], bool],
    ],
    ...,
] = (
    (PRESENCE_ERROR, _is_error),
    (PRESENCE_LISTENING, _is_listening),
    (PRESENCE_TRANSCRIBING, _is_transcribing),
    (PRESENCE_THINKING, _is_thinking),
    (PRESENCE_SPEAKING, _is_speaking),
)


def resolve_presence(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> str:
    """Resolve existing state to one presence state using fixed priorities.

    Priority is error, listening, transcribing, thinking, speaking, then
    idle.  This function is deterministic and has no Qt dependency.
    """
    for state, matches in _PRESENCE_RULES:
        if matches(voice_state, streaming, speaking, core_ok):
            return state
    return PRESENCE_IDLE


class PresenceOrb(QWidget):
    """A small painted indicator for FRIDAY's current activity."""

    def __init__(
        self,
        tokens: Tokens | None = None,
        parent: QWidget | None = None,
        *,
        diameter: int = ORB_SIZE,
        idle_breathing: bool = False,
        animations: bool = True,
        timer_factory: Callable[[QObject], QTimer] | None = None,
        application_state_provider: Callable[[], Qt.ApplicationState]
        | None = None,
    ) -> None:
        super().__init__(parent)
        self._tokens = tokens if tokens is not None else tokens_for_app()
        self._animations = bool(animations)
        self._diameter = max(ORB_SIZE, int(diameter))
        self._idle_breathing = bool(idle_breathing)
        self._state = PRESENCE_IDLE
        self._phase_ms = 0
        self._target_level = 0.0
        self._smoothed_level = 0.0
        self._watched_window: QWidget | None = None
        self._application_state_override: Qt.ApplicationState | None = None

        self.setFixedSize(self._diameter, self._diameter)
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True,
        )
        self.setAccessibleName(PRESENCE_LABELS[PRESENCE_IDLE])
        self.setToolTip(PRESENCE_LABELS[PRESENCE_IDLE])

        if timer_factory is None:
            self._timer = QTimer(self)
        else:
            self._timer = timer_factory(self)
        self._timer.setInterval(TIMER_INTERVAL_MS)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._on_timeout)

        if application_state_provider is None:
            self._application_state_provider = self._current_application_state
        else:
            self._application_state_provider = application_state_provider

        app = QGuiApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(
                self._on_application_state_changed
            )

    @property
    def state(self) -> str:
        """Return the current resolved presence state."""
        return self._state

    @property
    def diameter(self) -> int:
        """Return the fixed square size of the orb."""
        return self._diameter

    @property
    def idle_breathing(self) -> bool:
        """Return whether idle animates this orb."""
        return self._idle_breathing

    @property
    def animations_enabled(self) -> bool:
        """Return whether time-based animation is enabled."""
        return self._animations

    @property
    def timer_is_running(self) -> bool:
        """Return whether the orb's animation timer is active."""
        return self._timer.isActive()

    def set_tokens(self, tokens: Tokens) -> None:
        """Replace the theme token set and repaint."""
        self._tokens = tokens
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        """Enable or disable all animation without changing the state."""
        self._animations = bool(enabled)
        if not self._animations:
            self._target_level = 0.0
            self._smoothed_level = 0.0
        self._sync_timer()
        self.update()

    def set_mic_level(self, level: float) -> None:
        """Set the target microphone level in the inclusive range 0..1."""
        if not self._animations:
            return
        self._target_level = max(0.0, min(1.0, float(level)))
        if self._state == PRESENCE_LISTENING:
            self.update()

    def set_inputs(
        self,
        voice_state: str,
        streaming: bool,
        speaking: bool,
        core_ok: bool,
        mic_level: float | None = None,
    ) -> None:
        """Read current application state and update the visual presence."""
        if mic_level is not None:
            self.set_mic_level(mic_level)
        state = resolve_presence(
            voice_state,
            bool(streaming),
            bool(speaking),
            bool(core_ok),
        )
        if state != self._state:
            self._state = state
            if state == PRESENCE_LISTENING:
                self._smoothed_level = self._target_level
            label = PRESENCE_LABELS[state]
            self.setAccessibleName(label)
            self.setToolTip(label)
            self.update()
        self._sync_timer()

    def showEvent(self, event) -> None:
        """Start animation only after the containing window is visible."""
        super().showEvent(event)
        self._watch_window()
        self._sync_timer()

    def hideEvent(self, event) -> None:
        """Stop painting work whenever the orb is hidden."""
        self._timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:
        """React to visibility and window-state changes."""
        super().changeEvent(event)
        self._watch_window()
        self._sync_timer()

    def eventFilter(self, watched: QObject, event) -> bool:
        """Stop animation when the containing window is hidden or minimized."""
        if watched is self._watched_window and event.type() in (
            QEvent.Type.Hide,
            QEvent.Type.Show,
            QEvent.Type.WindowStateChange,
            QEvent.Type.Close,
        ):
            self._sync_timer()
        return super().eventFilter(watched, event)

    def paintEvent(self, event) -> None:
        """Paint the current presence using QPainter and antialiasing only."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        width = float(self.width())
        height = float(self.height())
        unit = min(width, height) / float(ORB_SIZE)
        center = QPointF(width / 2.0, height / 2.0)
        large = self._diameter >= LARGE_ORB_SIZE

        if large:
            self._paint_halo(painter, center, unit)

        if self._state == PRESENCE_LISTENING:
            self._paint_listening(painter, center, unit)
        elif self._state == PRESENCE_TRANSCRIBING:
            self._paint_transcribing(painter, center, unit)
        elif self._state == PRESENCE_THINKING:
            self._paint_thinking(painter, center, unit)
        elif self._state == PRESENCE_SPEAKING:
            self._paint_speaking(painter, center, unit)
        elif self._state == PRESENCE_ERROR:
            self._paint_error(painter, center, unit)
        else:
            self._paint_idle(painter, center, unit)

        if large:
            self._paint_ring(painter, center, unit)

        painter.end()

    def _idle_breath(self) -> float:
        """Return a 0..1 breath value that only moves for a breathing idle."""
        if not (self._animations and self._idle_breathing):
            return 0.5
        wave = math.sin(
            2.0 * math.pi * self._phase_ms / float(IDLE_BREATH_PERIOD_MS)
        )
        return (wave + 1.0) / 2.0

    def _paint_halo(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        """Paint light-only concentric rings instead of a blur effect."""
        breath = self._idle_breath()
        scale = 1.0 + 0.05 * (breath - 0.5) * 2.0
        alpha_scale = 0.7 + 0.6 * breath
        for radius_units, alpha in (
            (11.5, 10),
            (10.5, 14),
            (9.5, 20),
            (8.5, 28),
        ):
            radius = radius_units * unit * scale
            painter.setBrush(
                self._token_color(
                    self._tokens.accent, int(alpha * alpha_scale)
                )
            )
            painter.drawEllipse(center, radius, radius)

    def _paint_ring(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        """Paint a thin outer ring made of three arc segments."""
        radius = 13.0 * unit
        rect = QRectF(
            center.x() - radius,
            center.y() - radius,
            radius * 2.0,
            radius * 2.0,
        )
        rotation = 0.0
        if self._animations:
            rotation = (
                self._phase_ms * 360.0 / float(RING_ROTATION_PERIOD_MS)
            ) % 360.0
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                self._token_color(self._tokens.accent, 150),
                1.2,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        for start in (0.0, 120.0, 240.0):
            painter.drawArc(
                rect,
                int((start + rotation) * 16),
                int(64 * 16),
            )

    def _paint_idle(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        radius = 6.0 * unit
        gradient = QRadialGradient(center, radius)
        gradient.setColorAt(0.0, self._token_color(self._tokens.accent, 235))
        gradient.setColorAt(0.55, self._token_color(self._tokens.accent, 135))
        gradient.setColorAt(1.0, self._token_color(self._tokens.accent, 0))
        painter.setBrush(gradient)
        painter.drawEllipse(center, radius, radius)

    def _paint_listening(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        level = self._smoothed_level
        ring_radius = (5.0 + 7.0 * level) * unit
        ring_color = self._token_color(self._tokens.accent_pressed, 185)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                ring_color,
                max(1.0, 1.5 * unit),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawEllipse(center, ring_radius, ring_radius)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._token_color(self._tokens.accent, 245))
        painter.drawEllipse(center, 3.25 * unit, 3.25 * unit)

    def _paint_transcribing(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        angle = (self._phase_ms * 0.36) % 360.0 if self._animations else 0.0
        radius = 9.5 * unit
        gradient = QConicalGradient(center, angle)
        gradient.setColorAt(0.0, self._token_color(self._tokens.warning, 245))
        gradient.setColorAt(0.5, self._token_color(self._tokens.accent, 245))
        gradient.setColorAt(1.0, self._token_color(self._tokens.warning, 245))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                gradient,
                max(1.0, 2.0 * unit),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawArc(
            QRectF(
                center.x() - radius,
                center.y() - radius,
                radius * 2.0,
                radius * 2.0,
            ),
            int(angle * 16),
            int(110 * 16),
        )

    def _paint_thinking(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        if self._animations:
            wave = math.sin(
                2.0 * math.pi * self._phase_ms / float(THINKING_PERIOD_MS)
            )
            breath = (wave + 1.0) / 2.0
        else:
            breath = 0.5
        outer_radius = (4.0 + 3.0 * breath) * unit
        outer_alpha = int(65 + 95 * breath)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                self._token_color(self._tokens.accent_pressed, outer_alpha),
                max(1.0, 1.5 * unit),
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawEllipse(center, outer_radius, outer_radius)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._token_color(self._tokens.accent, 225))
        painter.drawEllipse(center, 3.0 * unit, 3.0 * unit)

    def _paint_speaking(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        for offset in (0, SPEAKING_PERIOD_MS // 2):
            if self._animations:
                progress = (
                    (self._phase_ms + offset) % SPEAKING_PERIOD_MS
                ) / float(SPEAKING_PERIOD_MS)
            else:
                progress = 0.25 if offset == 0 else 0.75
            radius = (4.0 + 8.0 * progress) * unit
            alpha = max(0, int(190 * (1.0 - progress)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(
                QPen(
                    self._token_color(self._tokens.success, alpha),
                    max(1.0, 1.5 * unit),
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
            )
            painter.drawEllipse(center, radius, radius)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._token_color(self._tokens.success, 235))
        painter.drawEllipse(center, 3.0 * unit, 3.0 * unit)

    def _paint_error(
        self, painter: QPainter, center: QPointF, unit: float
    ) -> None:
        painter.setBrush(self._token_color(self._tokens.danger_subtle, 210))
        painter.drawEllipse(center, 7.0 * unit, 7.0 * unit)
        painter.setBrush(self._token_color(self._tokens.danger, 245))
        painter.drawEllipse(center, 4.5 * unit, 4.5 * unit)

    @staticmethod
    def _token_color(value: str, alpha: int = 255) -> QColor:
        color = QColor(value)
        color.setAlpha(max(0, min(255, alpha)))
        return color

    def _on_timeout(self) -> None:
        self._phase_ms = (self._phase_ms + TIMER_INTERVAL_MS) % 60000
        if self._state == PRESENCE_LISTENING:
            self._smoothed_level += (
                self._target_level - self._smoothed_level
            ) * 0.24
        self.update()

    def _current_application_state(self) -> Qt.ApplicationState:
        app = QGuiApplication.instance()
        if app is None:
            return Qt.ApplicationState.ApplicationInactive
        return app.applicationState()

    def _on_application_state_changed(self, state: Qt.ApplicationState) -> None:
        self._application_state_override = state
        self._sync_timer()

    def _watch_window(self) -> None:
        window = self.window()
        if window is self._watched_window:
            return
        if self._watched_window is not None:
            self._watched_window.removeEventFilter(self)
        self._watched_window = window
        self._watched_window.installEventFilter(self)

    def _sync_timer(self) -> None:
        window = self.window()
        visible = self.isVisible() and window.isVisible()
        minimized = bool(
            window.windowState() & Qt.WindowState.WindowMinimized
        )
        application_state = self._application_state_override
        if application_state is None:
            application_state = self._application_state_provider()
        app_active = application_state == Qt.ApplicationState.ApplicationActive
        animates = self._state in ANIMATING_PRESENCE_STATES or (
            self._state == PRESENCE_IDLE and self._idle_breathing
        )
        should_animate = (
            self._animations
            and animates
            and visible
            and not minimized
            and app_active
        )
        if should_animate:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()


__all__ = [
    "ANIMATING_PRESENCE_STATES",
    "IDLE_BREATH_PERIOD_MS",
    "LARGE_ORB_SIZE",
    "ORB_SIZE",
    "PRESENCE_ERROR",
    "PRESENCE_IDLE",
    "PRESENCE_LABELS",
    "PRESENCE_LISTENING",
    "PRESENCE_SPEAKING",
    "PRESENCE_STATES",
    "PRESENCE_THINKING",
    "PRESENCE_TRANSCRIBING",
    "RING_ROTATION_PERIOD_MS",
    "TIMER_INTERVAL_MS",
    "PresenceOrb",
    "resolve_presence",
]
