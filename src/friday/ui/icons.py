"""Inline stroke icons rendered through QtSvg and cached by colour and size.

The SVGs are bundled as strings so no asset files or extra dependencies are
needed.  Icons are drawn at the requested pixel size and at 2x so Qt can pick
a crisp pixmap on high-DPI screens.
"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# A 24x24 viewBox with a consistent 1.8px round stroke.
_PATHS: dict[str, str] = {
    "send": (
        '<path d="M21 3 3 10.5l7 2.5 2.5 7L21 3z"/>'
        '<path d="M10 13 21 3"/>'
    ),
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "mic": (
        '<rect x="9" y="3" width="6" height="11" rx="3"/>'
        '<path d="M5 11a7 7 0 0 0 14 0"/>'
        '<path d="M12 18v3"/>'
    ),
    "mic-active": (
        '<rect x="9" y="3" width="6" height="11" rx="3"/>'
        '<path d="M5 11a7 7 0 0 0 14 0"/>'
        '<path d="M12 18v3"/>'
        '<circle cx="12" cy="8" r="1.6"/>'
    ),
    "speaker": (
        '<path d="M4 9v6h4l5 4V5L8 9H4z"/>'
        '<path d="M16 8a6 6 0 0 1 0 8"/>'
        '<path d="M18.5 5.5a9 9 0 0 1 0 13"/>'
    ),
    "speaker-off": (
        '<path d="M4 9v6h4l5 4V5L8 9H4z"/>'
        '<path d="M17 9l5 6M22 9l-5 6"/>'
    ),
    "brain": (
        '<path d="M12 5a3 3 0 0 0-6 0 3 3 0 0 0-2 5 3 3 0 0 0 2 5h2v4h4z"/>'
        '<path d="M12 5a3 3 0 0 1 6 0 3 3 0 0 1 2 5 3 3 0 0 1-2 5h-2v4h-4"/>'
    ),
    "wrench": (
        '<path d="M14.5 6.5a4 4 0 0 0-5 5L4 17l3 3 5.5-5.5a4 4 0 0 0 '
        '5-5l-2.5 2.5-3-3 2.5-2.5z"/>'
    ),
    "search": '<circle cx="11" cy="11" r="6"/><path d="M16 16l4 4"/>',
    "trash": (
        '<path d="M4 7h16"/>'
        '<path d="M9 7V5h6v2"/>'
        '<path d="M6 7l1 13h10l1-13"/>'
        '<path d="M10 11v6M14 11v6"/>'
    ),
    "edit": (
        '<path d="M4 20h4l10-10-4-4L4 16v4z"/>'
        '<path d="M13 6l4 4"/>'
    ),
    "sidebar": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<path d="M9 4v16"/>'
    ),
}

ICON_NAMES = tuple(_PATHS)


@lru_cache(maxsize=None)
def _svg(name: str, color: str) -> str:
    try:
        body = _PATHS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown icon: {name!r}") from exc
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</svg>"
    )


@lru_cache(maxsize=None)
def _pixmap(name: str, color: str, size: int, scale: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(_svg(name, color).encode("utf-8")))
    side = max(1, round(size * scale))
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        renderer.render(painter, QRectF(0, 0, side, side))
    finally:
        painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def _scales() -> tuple[int, ...]:
    scales = {1, 2}
    app = QGuiApplication.instance()
    if app is not None:
        screen = app.primaryScreen()
        if screen is not None:
            scales.add(max(1, round(screen.devicePixelRatio())))
    return tuple(sorted(scales))


@lru_cache(maxsize=None)
def icon(name: str, color: str, size: int = 20) -> QIcon:
    """Return a cached QIcon for a name, token colour, and pixel size."""
    canvas = QIcon()
    for scale in _scales():
        canvas.addPixmap(
            _pixmap(name, color, size, scale), QIcon.Mode.Normal
        )
    return canvas


__all__ = ["ICON_NAMES", "icon"]
