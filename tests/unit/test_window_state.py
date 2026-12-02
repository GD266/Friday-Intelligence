"""Offscreen tests for the UI-5 remembered window geometry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from friday.config.settings import Settings, UISettings
from friday.core.service import CoreService
from friday.ui import window_state as window_state_module
from friday.ui.main_window import STATE_SAVE_DELAY_MS, MainWindow
from friday.ui.theme import apply_theme
from friday.ui.window_state import WindowState, WindowStateStore

SCREEN = QRect(0, 0, 1920, 1040)


def _store(
    path: Path, screens: list[QRect] | None = None
) -> WindowStateStore:
    rects = screens if screens is not None else [SCREEN]
    return WindowStateStore(path, screens=lambda: rects)


def _window(
    store: WindowStateStore | None = None,
    settings: Settings | None = None,
) -> MainWindow:
    return MainWindow(
        CoreService(settings=settings),
        window_state_store=store,
    )


def _shown(window: MainWindow, width: int = 1000, height: int = 700):
    window.resize(width, height)
    window.show()
    for _ in range(4):
        QApplication.processEvents()
    return window


def _close(window: MainWindow) -> None:
    window.close()
    window.deleteLater()
    QApplication.processEvents()


def _write(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture(autouse=True)
def _theme(qt_app: QApplication):
    tokens = apply_theme(qt_app, "dark")
    yield tokens


def test_round_trip_preserves_every_field(tmp_path: Path) -> None:
    store = _store(tmp_path / "ui_state.json")
    state = WindowState(
        x=120,
        y=80,
        width=1024,
        height=640,
        maximized=False,
        sidebar_visible=False,
        sidebar_width=230,
    )

    assert store.save(state) is True
    assert store.load() == state


def test_missing_file_returns_none(tmp_path: Path) -> None:
    assert _store(tmp_path / "absent.json").load() is None


@pytest.mark.parametrize(
    "raw",
    ["{", "not json", "[]", '"text"', "null"],
    ids=["truncated", "text", "list", "string", "null"],
)
def test_corrupt_file_is_ignored(tmp_path: Path, raw: str) -> None:
    path = tmp_path / "ui_state.json"
    path.write_text(raw, encoding="utf-8")

    assert _store(path).load() is None


def test_wrong_version_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 2,
            "window": {
                "x": 10,
                "y": 10,
                "width": 1000,
                "height": 700,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    assert _store(path).load() is None


@pytest.mark.parametrize(
    "window_fields",
    [
        {"x": "10"},
        {"y": True},
        {"width": "1000"},
        {"height": 700.5},
        {"maximized": 1},
        {"x": None},
    ],
    ids=["x-string", "y-bool", "width-string", "height-float", "max-int", "x-none"],
)
def test_wrongly_typed_file_is_ignored(
    tmp_path: Path, window_fields: dict
) -> None:
    path = tmp_path / "ui_state.json"
    window = {
        "x": 10,
        "y": 10,
        "width": 1000,
        "height": 700,
        "maximized": False,
    }
    window.update(window_fields)
    _write(
        path,
        {
            "version": 1,
            "window": window,
            "sidebar": {"visible": True, "width": 260},
        },
    )

    assert _store(path).load() is None


def test_missing_sidebar_object_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    _write(path, {"version": 1, "window": {}})

    assert _store(path).load() is None


def test_atomic_write_failure_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "ui_state.json"
    store = _store(path)
    first = WindowState(
        x=10, y=10, width=1000, height=700, sidebar_width=260
    )
    assert store.save(first) is True
    before = path.read_text(encoding="utf-8")

    def _fail(source, destination) -> None:
        raise OSError("disk is full")

    monkeypatch.setattr(window_state_module.os, "replace", _fail)
    second = WindowState(
        x=300, y=300, width=1200, height=800, sidebar_width=280
    )

    assert store.save(second) is False
    assert path.read_text(encoding="utf-8") == before
    monkeypatch.undo()
    assert store.load() == first
    assert not list(tmp_path.glob(".ui_state-*.tmp"))


def test_saved_file_contains_only_the_schema(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    _store(path).save(
        WindowState(
            x=10,
            y=20,
            width=1000,
            height=700,
            maximized=True,
            sidebar_visible=False,
            sidebar_width=240,
        )
    )

    payload = json.loads(path.read_text(encoding="utf-8"))

    assert set(payload) == {"version", "window", "sidebar"}
    assert set(payload["window"]) == {
        "x",
        "y",
        "width",
        "height",
        "maximized",
    }
    assert set(payload["sidebar"]) == {"visible", "width"}
    assert "message" not in json.dumps(payload).lower()


def test_off_screen_position_is_centered_on_the_primary(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 1,
            "window": {
                "x": 5000,
                "y": 5000,
                "width": 1000,
                "height": 700,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    state = _store(path).load()

    assert state is not None
    assert state.x == (SCREEN.width() - 1000) // 2
    assert state.y == (SCREEN.height() - 700) // 2


@pytest.mark.parametrize(
    ("x", "y"),
    [(1870, 990), (1800, 1000), (-960, -980)],
    ids=["50x50", "120x40", "fully-left"],
)
def test_small_intersection_is_recentered(
    tmp_path: Path, x: int, y: int
) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 1,
            "window": {
                "x": x,
                "y": y,
                "width": 1000,
                "height": 700,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    state = _store(path).load()

    assert state is not None
    assert (state.x, state.y) == (460, 170)


def test_visible_intersection_keeps_the_saved_position(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 1,
            "window": {
                "x": -400,
                "y": 100,
                "width": 1000,
                "height": 700,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    state = _store(path).load()

    assert state is not None
    assert (state.x, state.y) == (-400, 100)


def test_size_is_clamped_to_the_window_minimum(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 1,
            "window": {
                "x": 100,
                "y": 100,
                "width": 500,
                "height": 400,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    state = _store(path).load()

    assert state is not None
    assert (state.width, state.height) == (900, 600)


def test_size_is_clamped_to_the_screen(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    _write(
        path,
        {
            "version": 1,
            "window": {
                "x": 100,
                "y": 100,
                "width": 4000,
                "height": 3000,
                "maximized": False,
            },
            "sidebar": {"visible": True, "width": 260},
        },
    )

    state = _store(path).load()

    assert state is not None
    assert (state.width, state.height) == (
        SCREEN.width(),
        SCREEN.height(),
    )


def test_maximized_state_is_restored_with_its_normal_geometry(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ui_state.json"
    _store(path).save(
        WindowState(
            x=140,
            y=90,
            width=1000,
            height=700,
            maximized=True,
        )
    )
    window = _window(_store(path))
    try:
        _shown(window)

        assert window.isMaximized() is True
        assert (window.normalGeometry().x(), window.normalGeometry().y()) == (
            140,
            90,
        )
        assert (
            window.normalGeometry().width(),
            window.normalGeometry().height(),
        ) == (1000, 700)
    finally:
        _close(window)


def test_sidebar_visibility_and_width_are_restored(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ui_state.json"
    _store(path).save(
        WindowState(
            x=100,
            y=100,
            width=1000,
            height=700,
            sidebar_visible=False,
            sidebar_width=230,
        )
    )
    window = _window(_store(path))
    try:
        _shown(window)

        assert window._sidebar.isHidden() is True
        assert window._sidebar_width == 230
    finally:
        _close(window)


def test_state_is_saved_on_close(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    window = _window(_store(path))
    try:
        _shown(window, 1024, 640)
        window.move(140, 90)
        for _ in range(3):
            QApplication.processEvents()
        expected = (
            window.geometry().x(),
            window.geometry().y(),
            window.geometry().width(),
            window.geometry().height(),
        )
    finally:
        window.close()
        window.deleteLater()
        QApplication.processEvents()

    state = _store(path).load()

    assert state is not None
    assert (state.width, state.height) == (1024, 640)
    assert (state.x, state.y) == expected[:2]


def test_first_run_uses_the_configured_size(tmp_path: Path) -> None:
    settings = Settings(
        ui=UISettings(window_width=1000, window_height=650)
    )
    window = _window(_store(tmp_path / "absent.json"), settings)
    try:
        assert (window.width(), window.height()) == (1000, 650)
    finally:
        _close(window)


def test_sidebar_toggle_saves_after_the_debounce(tmp_path: Path) -> None:
    path = tmp_path / "ui_state.json"
    window = _window(_store(path))
    try:
        _shown(window)
        assert window._sidebar.isVisible() is True

        window._toggle_sidebar()

        assert window._sidebar.isVisible() is False
        assert window._state_save_timer.isActive() is True
        QTest.qWait(STATE_SAVE_DELAY_MS + 100)
        assert path.exists() is True
    finally:
        _close(window)

    state = _store(path).load()

    assert state is not None
    assert state.sidebar_visible is False
