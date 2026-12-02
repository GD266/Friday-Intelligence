"""Persisted window geometry for FRIDAY 2.0.

The state file only stores window geometry and the sidebar preference.  It
never contains conversation text or any other application data.  Reads are
deliberately forgiving: a missing, corrupt, unknown-version, or wrongly typed
file is ignored and never blocks startup.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication

from friday.core.logging import get_logger

logger = get_logger(__name__)

STATE_VERSION = 1
MIN_WINDOW_WIDTH = 900
MIN_WINDOW_HEIGHT = 600
MIN_VISIBLE_WIDTH = 100
MIN_VISIBLE_HEIGHT = 100


@dataclass(frozen=True, slots=True)
class WindowState:
    """One saved window rectangle plus sidebar preference."""

    x: int
    y: int
    width: int
    height: int
    maximized: bool = False
    sidebar_visible: bool = True
    sidebar_width: int = 260


def default_state_path() -> Path:
    """Return %LOCALAPPDATA%\\Friday\\ui_state.json (Windows convention)."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local)
    else:  # Windows only; keep a sane fallback for tests.
        base = Path.home() / "AppData" / "Local"
    return base / "Friday" / "ui_state.json"


def current_screen_rects() -> list[QRect]:
    """Return available geometries with the primary screen first."""
    primary = QGuiApplication.primaryScreen()
    screens = list(QGuiApplication.screens())
    if primary is not None:
        screens.sort(key=lambda screen: screen is not primary)
    return [screen.availableGeometry() for screen in screens]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class WindowStateStore:
    """Load and atomically save the window state at a given path."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        screens: Callable[[], Sequence[QRect]] | None = None,
    ) -> None:
        self._path = Path(path) if path is not None else default_state_path()
        self._screens = screens if screens is not None else current_screen_rects

    @property
    def path(self) -> Path:
        """Return the state file path used by this store."""
        return self._path

    def load(self) -> WindowState | None:
        """Return the saved state, or None when it is unusable."""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            logger.debug("No saved window state at %s", self._path)
            return None
        except OSError as exc:
            logger.info(
                "Ignoring unreadable window state (%s)", type(exc).__name__
            )
            return None

        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as exc:
            logger.info(
                "Ignoring invalid window state JSON (%s)", type(exc).__name__
            )
            return None

        state = self._parse(data)
        if state is None:
            return None
        return self._clamp(state)

    def save(self, state: WindowState) -> bool:
        """Write the state atomically; a failure keeps the old file."""
        payload = {
            "version": STATE_VERSION,
            "window": {
                "x": int(state.x),
                "y": int(state.y),
                "width": int(state.width),
                "height": int(state.height),
                "maximized": bool(state.maximized),
            },
            "sidebar": {
                "visible": bool(state.sidebar_visible),
                "width": int(state.sidebar_width),
            },
        }
        temp_path: Path | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            handle_fd, temp_name = tempfile.mkstemp(
                prefix=".ui_state-",
                suffix=".tmp",
                dir=self._path.parent,
            )
            temp_path = Path(temp_name)
            with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self._path)
            return True
        except OSError as exc:
            logger.info(
                "Window state write failed (%s)", type(exc).__name__
            )
            self._discard(temp_path)
            return False
        except (TypeError, ValueError) as exc:
            logger.info(
                "Window state serialization failed (%s)",
                type(exc).__name__,
            )
            self._discard(temp_path)
            return False

    def _discard(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def _parse(self, data: object) -> WindowState | None:
        if not isinstance(data, dict):
            logger.info("Ignoring window state: top level is not an object")
            return None
        if data.get("version") != STATE_VERSION:
            logger.info("Ignoring window state: unsupported version")
            return None
        window = data.get("window")
        sidebar = data.get("sidebar")
        if not isinstance(window, dict) or not isinstance(sidebar, dict):
            logger.info("Ignoring window state: missing window/sidebar")
            return None

        x = window.get("x")
        y = window.get("y")
        width = window.get("width")
        height = window.get("height")
        maximized = window.get("maximized")
        visible = sidebar.get("visible")
        sidebar_width = sidebar.get("width")
        if not all(_is_int(value) for value in (x, y, width, height)):
            logger.info("Ignoring window state: window values are not ints")
            return None
        if not _is_int(sidebar_width):
            logger.info("Ignoring window state: sidebar width is not an int")
            return None
        if not isinstance(maximized, bool):
            logger.info("Ignoring window state: maximized is not a bool")
            return None
        if not isinstance(visible, bool):
            logger.info("Ignoring window state: sidebar visible is not a bool")
            return None
        if width <= 0 or height <= 0 or sidebar_width <= 0:
            logger.info("Ignoring window state: non-positive size")
            return None

        return WindowState(
            x=x,
            y=y,
            width=width,
            height=height,
            maximized=maximized,
            sidebar_visible=visible,
            sidebar_width=sidebar_width,
        )

    def _clamp(self, state: WindowState) -> WindowState:
        rects = [rect for rect in self._screens() if not rect.isEmpty()]
        if not rects:
            return WindowState(
                x=state.x,
                y=state.y,
                width=max(state.width, MIN_WINDOW_WIDTH),
                height=max(state.height, MIN_WINDOW_HEIGHT),
                maximized=state.maximized,
                sidebar_visible=state.sidebar_visible,
                sidebar_width=state.sidebar_width,
            )

        rect = QRect(state.x, state.y, state.width, state.height)
        target: QRect | None = None
        best_area = 0
        for available in rects:
            overlap = available.intersected(rect)
            if (
                overlap.width() >= MIN_VISIBLE_WIDTH
                and overlap.height() >= MIN_VISIBLE_HEIGHT
            ):
                area = overlap.width() * overlap.height()
                if target is None or area > best_area:
                    target = available
                    best_area = area

        if target is None:
            primary = rects[0]
            width, height = self._fit(state, primary)
            x = primary.x() + max(0, (primary.width() - width) // 2)
            y = primary.y() + max(0, (primary.height() - height) // 2)
            return WindowState(
                x=x,
                y=y,
                width=width,
                height=height,
                maximized=state.maximized,
                sidebar_visible=state.sidebar_visible,
                sidebar_width=state.sidebar_width,
            )

        width, height = self._fit(state, target)
        return WindowState(
            x=state.x,
            y=state.y,
            width=width,
            height=height,
            maximized=state.maximized,
            sidebar_visible=state.sidebar_visible,
            sidebar_width=state.sidebar_width,
        )

    @staticmethod
    def _fit(state: WindowState, screen: QRect) -> tuple[int, int]:
        width = max(state.width, MIN_WINDOW_WIDTH)
        height = max(state.height, MIN_WINDOW_HEIGHT)
        width = min(width, screen.width())
        height = min(height, screen.height())
        return width, height
