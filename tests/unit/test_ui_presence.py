"""Tests for the read-only FRIDAY presence orb."""

# PySide6 must load after pydantic is fully initialised: shiboken's import
# hook breaks pydantic's lazy imports on this interpreter.
# ruff: noqa: I001

from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from friday.config.settings import (
    Settings,
    UISettings,
    ensure_config_exists,
    load_settings,
)
from friday.core.service import CoreService
from friday.ui.main_window import MainWindow
from friday.ui.presence import (
    PRESENCE_ERROR,
    PRESENCE_IDLE,
    PRESENCE_LABELS,
    PRESENCE_LISTENING,
    PRESENCE_SPEAKING,
    PRESENCE_STATES,
    PRESENCE_THINKING,
    PRESENCE_TRANSCRIBING,
    PresenceOrb,
    resolve_presence,
)
from friday.ui.theme import DARK, LIGHT, Tokens
from friday.ui.voice_input import (
    VOICE_COMPLETED,
    VOICE_ERROR,
    VOICE_IDLE,
    VOICE_PROCESSING,
    VOICE_RECORDING,
)

VOICE_TABLE = (
    VOICE_IDLE,
    VOICE_RECORDING,
    VOICE_PROCESSING,
    VOICE_COMPLETED,
    VOICE_ERROR,
)


def _expected_presence(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> str:
    if not core_ok or voice_state == VOICE_ERROR:
        return PRESENCE_ERROR
    if voice_state == VOICE_RECORDING:
        return PRESENCE_LISTENING
    if voice_state == VOICE_PROCESSING:
        return PRESENCE_TRANSCRIBING
    if streaming:
        return PRESENCE_THINKING
    if speaking:
        return PRESENCE_SPEAKING
    return PRESENCE_IDLE


class _FakeTimer(QObject):
    """Deterministic timer used to test lifecycle without event-loop waits."""

    timeout = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.active = False
        self.interval: int | None = None
        self.timer_type: Qt.TimerType | None = None
        self.start_count = 0
        self.stop_count = 0

    def setInterval(self, interval: int) -> None:
        self.interval = interval

    def setTimerType(self, timer_type: Qt.TimerType) -> None:
        self.timer_type = timer_type

    def start(self, interval: int | None = None) -> None:
        if interval is not None:
            self.interval = interval
        self.active = True
        self.start_count += 1

    def stop(self) -> None:
        self.active = False
        self.stop_count += 1

    def isActive(self) -> bool:
        return self.active


def _state_inputs(state: str) -> tuple[str, bool, bool, bool]:
    if state == PRESENCE_LISTENING:
        return VOICE_RECORDING, False, False, True
    if state == PRESENCE_TRANSCRIBING:
        return VOICE_PROCESSING, False, False, True
    if state == PRESENCE_THINKING:
        return VOICE_IDLE, True, False, True
    if state == PRESENCE_SPEAKING:
        return VOICE_IDLE, False, True, True
    if state == PRESENCE_ERROR:
        return VOICE_IDLE, False, False, False
    return VOICE_IDLE, False, False, True


def _make_orb(
    tokens: Tokens = DARK,
    *,
    animations: bool = True,
    application_state: Qt.ApplicationState = Qt.ApplicationState.ApplicationActive,
) -> tuple[PresenceOrb, _FakeTimer]:
    timer = _FakeTimer()
    orb = PresenceOrb(
        tokens,
        animations=animations,
        timer_factory=lambda _parent: timer,
        application_state_provider=lambda: application_state,
    )
    return orb, timer


def _close_orb(orb: PresenceOrb) -> None:
    orb.close()
    orb.deleteLater()
    QApplication.processEvents()


def _close_window(window: MainWindow) -> None:
    window.close()
    window.deleteLater()
    QApplication.processEvents()


def _image_signature(image: QImage) -> tuple[tuple[int, int, int, int], ...]:
    return tuple(
        image.pixelColor(x, y).getRgb()
        for y in range(image.height())
        for x in range(image.width())
    )


@pytest.mark.parametrize(
    ("voice_state", "streaming", "speaking", "core_ok"),
    tuple(
        itertools.product(
            VOICE_TABLE,
            (False, True),
            (False, True),
            (False, True),
        )
    ),
)
def test_resolve_presence_full_table(
    voice_state: str,
    streaming: bool,
    speaking: bool,
    core_ok: bool,
) -> None:
    """Every input combination follows the fixed priority table."""
    expected = _expected_presence(voice_state, streaming, speaking, core_ok)

    assert (
        resolve_presence(voice_state, streaming, speaking, core_ok)
        == expected
    )


def test_resolve_presence_priority_conflicts_are_explicit() -> None:
    """Representative conflicts prove every priority boundary."""
    rows = (
        (VOICE_ERROR, True, True, True, PRESENCE_ERROR),
        (VOICE_IDLE, True, True, False, PRESENCE_ERROR),
        (VOICE_RECORDING, True, True, True, PRESENCE_LISTENING),
        (VOICE_PROCESSING, True, True, True, PRESENCE_TRANSCRIBING),
        (VOICE_COMPLETED, True, True, True, PRESENCE_THINKING),
        (VOICE_COMPLETED, False, True, True, PRESENCE_SPEAKING),
        (VOICE_COMPLETED, False, False, True, PRESENCE_IDLE),
    )

    for voice_state, streaming, speaking, core_ok, expected in rows:
        assert (
            resolve_presence(voice_state, streaming, speaking, core_ok)
            == expected
        )


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
@pytest.mark.parametrize("state", PRESENCE_STATES)
def test_orb_paints_visible_pixels_in_every_state_and_theme(
    tokens: Tokens,
    state: str,
) -> None:
    """Every state has visible, non-transparent pixels in both themes."""
    orb = PresenceOrb(tokens)
    try:
        orb.set_inputs(*_state_inputs(state))
        image = orb.grab().toImage()

        assert image.hasAlphaChannel() is True
        assert any(
            image.pixelColor(x, y).alpha() > 0
            for y in range(image.height())
            for x in range(image.width())
        )
    finally:
        _close_orb(orb)


def test_orb_default_size_is_28_pixels() -> None:
    """The production orb keeps its compact header footprint."""
    orb = PresenceOrb(DARK)
    try:
        assert orb.size().width() == 28
        assert orb.size().height() == 28
    finally:
        _close_orb(orb)


@pytest.mark.parametrize("state", PRESENCE_STATES)
def test_orb_tooltip_and_accessible_name_follow_state(state: str) -> None:
    """The visible state is exposed through both accessibility APIs."""
    orb = PresenceOrb(DARK)
    try:
        orb.set_inputs(*_state_inputs(state))

        assert orb.toolTip() == PRESENCE_LABELS[state]
        assert orb.accessibleName() == PRESENCE_LABELS[state]
    finally:
        _close_orb(orb)


@pytest.mark.parametrize(
    ("state", "expected_running"),
    (
        (PRESENCE_IDLE, False),
        (PRESENCE_LISTENING, True),
        (PRESENCE_TRANSCRIBING, True),
        (PRESENCE_THINKING, True),
        (PRESENCE_SPEAKING, True),
        (PRESENCE_ERROR, False),
    ),
)
def test_orb_timer_runs_only_in_animating_states(
    state: str,
    expected_running: bool,
) -> None:
    """The fake timer follows exactly the four animated states."""
    orb, timer = _make_orb()
    try:
        orb.show()
        QApplication.processEvents()
        orb.set_inputs(*_state_inputs(state))

        assert timer.active is expected_running
    finally:
        _close_orb(orb)


def test_orb_timer_uses_33_millisecond_precise_timer() -> None:
    """The animation cadence and timer type match the UI-4 contract."""
    orb, timer = _make_orb()
    try:
        assert timer.interval == 33
        assert timer.timer_type == Qt.TimerType.PreciseTimer
    finally:
        _close_orb(orb)


def test_orb_timer_does_not_start_before_the_window_is_visible() -> None:
    """An animated state remains timer-free while its window is hidden."""
    orb, timer = _make_orb()
    try:
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))

        assert timer.active is False
    finally:
        _close_orb(orb)


def test_orb_timer_stops_when_window_is_hidden() -> None:
    """Hiding the containing window stops its animation timer."""
    window = QWidget()
    timer = _FakeTimer()
    orb = PresenceOrb(
        DARK,
        parent=window,
        timer_factory=lambda _parent: timer,
        application_state_provider=lambda: Qt.ApplicationState.ApplicationActive,
    )
    window.show()
    orb.show()
    QApplication.processEvents()
    try:
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))
        assert timer.active is True

        window.hide()
        QApplication.processEvents()

        assert timer.active is False
    finally:
        window.close()
        window.deleteLater()
        QApplication.processEvents()


def test_orb_timer_stops_when_minimized() -> None:
    """Minimizing the containing window stops its animation timer."""
    window = QWidget()
    timer = _FakeTimer()
    orb = PresenceOrb(
        DARK,
        parent=window,
        timer_factory=lambda _parent: timer,
        application_state_provider=lambda: Qt.ApplicationState.ApplicationActive,
    )
    window.show()
    orb.show()
    QApplication.processEvents()
    try:
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))
        assert timer.active is True

        window.setWindowState(Qt.WindowState.WindowMinimized)
        QApplication.processEvents()

        assert timer.active is False
    finally:
        window.close()
        window.deleteLater()
        QApplication.processEvents()


def test_orb_timer_stops_when_application_is_inactive() -> None:
    """An inactive application stops the orb's animation timer."""
    application_state = [Qt.ApplicationState.ApplicationActive]
    timer = _FakeTimer()
    orb = PresenceOrb(
        DARK,
        timer_factory=lambda _parent: timer,
        application_state_provider=lambda: application_state[0],
    )
    try:
        orb.show()
        QApplication.processEvents()
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))
        assert timer.active is True

        application_state[0] = Qt.ApplicationState.ApplicationInactive
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))

        assert timer.active is False
    finally:
        _close_orb(orb)


def test_orb_application_state_signal_stops_timer(
    qt_app: QApplication,
) -> None:
    """The real application-state signal stops animation immediately."""
    orb, timer = _make_orb()
    try:
        orb.show()
        QApplication.processEvents()
        orb.set_inputs(*_state_inputs(PRESENCE_THINKING))
        assert timer.active is True

        qt_app.applicationStateChanged.emit(
            Qt.ApplicationState.ApplicationInactive
        )

        assert timer.active is False
    finally:
        _close_orb(orb)


@pytest.mark.parametrize("state", PRESENCE_STATES)
def test_animations_disabled_never_starts_timer(state: str) -> None:
    """Disabling animations leaves every state completely static."""
    orb, timer = _make_orb(animations=False)
    try:
        orb.show()
        QApplication.processEvents()
        orb.set_inputs(*_state_inputs(state))

        assert timer.start_count == 0
        assert timer.active is False
    finally:
        _close_orb(orb)


@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
def test_animations_disabled_renders_distinct_static_states(
    tokens: Tokens,
) -> None:
    """Static mode still gives every state a distinct visual treatment."""
    orb = PresenceOrb(tokens, animations=False)
    try:
        signatures = []
        for state in PRESENCE_STATES:
            orb.set_inputs(*_state_inputs(state))
            signatures.append(_image_signature(orb.grab().toImage()))

        assert len(set(signatures)) == len(PRESENCE_STATES)
    finally:
        _close_orb(orb)


def test_animations_disabled_ignores_live_microphone_levels() -> None:
    """A static listening orb does not change when level input changes."""
    orb = PresenceOrb(DARK, animations=False)
    try:
        orb.set_inputs(*_state_inputs(PRESENCE_LISTENING))
        before = _image_signature(orb.grab().toImage())

        orb.set_mic_level(1.0)
        after = _image_signature(orb.grab().toImage())

        assert after == before
    finally:
        _close_orb(orb)


def test_header_places_presence_orb_immediately_before_wordmark(
    qt_app: QApplication,
) -> None:
    """The orb is the header widget directly to the wordmark's left."""
    window = MainWindow(CoreService())
    try:
        layout = window._header.layout()
        orb_index = layout.indexOf(window._presence_orb)
        wordmark_index = layout.indexOf(window._wordmark_label)

        assert orb_index >= 0
        assert wordmark_index == orb_index + 1
        assert window._presence_orb.parent() is window._header
    finally:
        _close_window(window)


def test_main_window_orb_follows_voice_recording_and_processing(
    qt_app: QApplication,
) -> None:
    """Existing voice-state signals drive listening and transcribing."""
    window = MainWindow(CoreService())
    try:
        window._voice_input._set_state(VOICE_RECORDING)
        assert window._presence_orb.state == PRESENCE_LISTENING

        window._voice_input._set_state(VOICE_PROCESSING)
        assert window._presence_orb.state == PRESENCE_TRANSCRIBING

        window._voice_input._set_state(VOICE_COMPLETED)
        assert window._presence_orb.state == PRESENCE_IDLE
    finally:
        _close_window(window)


def test_main_window_orb_follows_streaming_start_and_finish(
    qt_app: QApplication,
) -> None:
    """The existing token and completion signals drive thinking."""
    window = MainWindow(CoreService())
    window._core.chat_send = lambda _text: None
    try:
        window._core.signals.token.emit("A streamed answer")
        assert window._presence_orb.state == PRESENCE_THINKING

        window._core.signals.message_done.emit("A streamed answer")
        assert window._presence_orb.state == PRESENCE_IDLE

        window._input.setPlainText("Another question")
        window._send_button.click()
        assert window._presence_orb.state == PRESENCE_THINKING

        window._core.signals.message_done.emit("Another answer")
        assert window._presence_orb.state == PRESENCE_IDLE
    finally:
        _close_window(window)


def test_main_window_orb_stops_thinking_when_core_stops(
    qt_app: QApplication,
) -> None:
    """The existing core-stopped signal clears active presence work."""
    window = MainWindow(CoreService())
    try:
        window._core.signals.token.emit("A streamed answer")
        assert window._presence_orb.state == PRESENCE_THINKING

        window._core.signals.stopped.emit()

        assert window._presence_orb.state == PRESENCE_IDLE
    finally:
        _close_window(window)


def test_main_window_orb_recovers_from_transient_errors(
    qt_app: QApplication,
) -> None:
    """Successful later activity clears transient speech and chat errors."""
    window = MainWindow(CoreService())
    window._core.chat_send = lambda _text: None
    try:
        window._core.signals.speech_error.emit("PlaybackError", "No audio")
        assert window._presence_orb.state == PRESENCE_ERROR

        window._core.signals.speech_started.emit()
        window._core.signals.token.emit("A streamed answer")
        assert window._presence_orb.state == PRESENCE_THINKING

        window._core.signals.chat_error.emit("ProviderError", "No reply")
        assert window._presence_orb.state == PRESENCE_ERROR

        window._input.setPlainText("Retry")
        window._send_button.click()
        assert window._presence_orb.state == PRESENCE_THINKING
    finally:
        _close_window(window)


def test_main_window_orb_shows_synchronous_send_failure(
    qt_app: QApplication,
) -> None:
    """A synchronous existing send failure is reflected as error."""
    window = MainWindow(CoreService())

    def fail_send(_text: str) -> None:
        raise RuntimeError("send failed")

    window._core.chat_send = fail_send
    try:
        window._input.setPlainText("hello")
        window._send_button.click()

        assert window._presence_orb.state == PRESENCE_ERROR
        assert "send failed" in window._transcript.toPlainText()
    finally:
        _close_window(window)


def test_main_window_orb_follows_speech_started_finished_and_error(
    qt_app: QApplication,
) -> None:
    """The existing speech signals drive speaking and error states."""
    window = MainWindow(CoreService())
    try:
        window._core.signals.speech_started.emit()
        assert window._presence_orb.state == PRESENCE_SPEAKING

        window._core.signals.speech_finished.emit()
        assert window._presence_orb.state == PRESENCE_IDLE

        window._core.signals.speech_error.emit("PlaybackError", "No audio")
        assert window._presence_orb.state == PRESENCE_ERROR
    finally:
        _close_window(window)


def test_main_window_orb_follows_core_failure(
    qt_app: QApplication,
) -> None:
    """The existing core-failure signal drives the error state."""
    window = MainWindow(CoreService())
    try:
        window._core.signals.error_occurred.emit("Core loop failed")

        assert window._presence_orb.state == PRESENCE_ERROR
    finally:
        _close_window(window)


def test_existing_voice_handler_still_fires(
    qt_app: QApplication,
) -> None:
    """Adding presence wiring does not suppress the voice feedback."""
    window = MainWindow(CoreService())
    try:
        window._voice_input._set_state(VOICE_RECORDING)

        assert window._voice_status_label.text() == "Voice: listening..."
        assert window._voice_button.text() == "Stop & transcribe"
    finally:
        _close_window(window)


def test_existing_speech_handler_still_fires(
    qt_app: QApplication,
) -> None:
    """Adding presence wiring does not suppress speech controls."""
    window = MainWindow(CoreService())
    try:
        window._core.signals.speech_started.emit()

        assert window._stop_speaking_button.isEnabled() is True
        assert window._status_label.text() == "Core: running | Speaking…"
    finally:
        _close_window(window)


def test_existing_send_handler_still_fires(
    qt_app: QApplication,
) -> None:
    """Adding presence wiring does not change the existing send path."""
    window = MainWindow(CoreService())
    sent: list[str] = []
    window._core.chat_send = lambda text: sent.append(text)
    try:
        window._input.setPlainText("hello")
        window._send_button.click()

        assert sent == ["hello"]
        assert window._presence_orb.state == PRESENCE_THINKING
    finally:
        _close_window(window)


def test_presence_does_not_change_footer_voice_text(
    qt_app: QApplication,
) -> None:
    """The orb leaves the existing footer voice label untouched."""
    window = MainWindow(CoreService())
    try:
        window._voice_input._set_state(VOICE_RECORDING)

        assert window._voice_status_label.text() == "Voice: listening..."
    finally:
        _close_window(window)


def test_main_window_uses_configured_ui_animations_setting(
    qt_app: QApplication,
) -> None:
    """The ui.animations setting is passed read-only to the orb."""
    settings = Settings(ui=UISettings(animations=False))
    window = MainWindow(CoreService(settings=settings))
    try:
        assert window._presence_orb.animations_enabled is False
    finally:
        _close_window(window)


def test_ui_animations_defaults_to_true() -> None:
    """New settings enable animations by default."""
    assert UISettings().animations is True


def test_ui_animations_environment_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """FRIDAY_UI__ANIMATIONS overrides the config value."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("FRIDAY_UI__ANIMATIONS", "false")

    assert load_settings().ui.animations is False


def test_ui_animations_toml_false_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A TOML ui.animations value is honored directly."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    config_path = tmp_path / "Friday" / "config.toml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        '[ui]\nanimations = false\n',
        encoding="utf-8",
    )

    assert load_settings().ui.animations is False


def test_ui_animations_environment_override_rejects_invalid_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An invalid animation environment value fails clearly."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("FRIDAY_UI__ANIMATIONS", "sometimes")

    with pytest.raises(
        ValueError,
        match="FRIDAY_UI__ANIMATIONS must be true or false",
    ):
        load_settings()


def test_new_default_config_includes_ui_animations(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Only newly created config files receive the animations default."""
    monkeypatch.setenv("APPDATA", str(tmp_path))

    content = ensure_config_exists().read_text(encoding="utf-8")

    assert "[ui]" in content
    assert "animations = true" in content


def test_existing_config_file_is_not_rewritten(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Loading settings never adds the new key to an existing config file."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    config_path = tmp_path / "Friday" / "config.toml"
    config_path.parent.mkdir(parents=True)
    original = '[ui]\ntheme = "dark"\n'
    config_path.write_text(original, encoding="utf-8")

    settings = load_settings()

    assert settings.ui.animations is True
    assert config_path.read_text(encoding="utf-8") == original
