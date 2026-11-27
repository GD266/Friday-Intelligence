"""Inline SVG icons render, colour, and cache for both token sets."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QIcon

from friday.ui.icons import ICON_NAMES, icon
from friday.ui.theme import DARK, LIGHT

EXPECTED_NAMES = {
    "send",
    "stop",
    "plus",
    "mic",
    "mic-active",
    "speaker",
    "speaker-off",
    "brain",
    "wrench",
    "search",
    "trash",
    "edit",
    "sidebar",
}


def _has_visible_pixel(pixmap) -> bool:
    image = pixmap.toImage()
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha() > 0:
                return True
    return False


def test_icon_names_cover_the_design_set() -> None:
    assert set(ICON_NAMES) == EXPECTED_NAMES


@pytest.mark.parametrize("name", ICON_NAMES)
@pytest.mark.parametrize("tokens", [DARK, LIGHT], ids=["dark", "light"])
@pytest.mark.parametrize("size", [16, 20, 24])
def test_icon_renders_at_every_size(
    qt_app, name: str, tokens, size: int
) -> None:
    canvas = icon(name, tokens.text_secondary, size)
    assert isinstance(canvas, QIcon)
    assert not canvas.isNull()
    pixmap = canvas.pixmap(size, size)
    assert not pixmap.isNull()
    assert _has_visible_pixel(pixmap)


def test_primary_icon_uses_on_accent_colour(qt_app) -> None:
    canvas = icon("send", DARK.on_accent, 20)
    assert not canvas.isNull()
    assert _has_visible_pixel(canvas.pixmap(20, 20))
    assert icon("send", DARK.on_accent, 20) is canvas


def test_icon_cache_returns_the_same_object(qt_app) -> None:
    first = icon("send", DARK.text_secondary, 20)
    second = icon("send", DARK.text_secondary, 20)
    assert first is second


def test_icon_cache_separates_colour_and_size(qt_app) -> None:
    dark_small = icon("mic", DARK.text_secondary, 16)
    dark_large = icon("mic", DARK.text_secondary, 24)
    light_small = icon("mic", LIGHT.text_secondary, 16)
    assert dark_small is not dark_large
    assert dark_small is not light_small


def test_unknown_icon_raises_a_clear_error(qt_app) -> None:
    with pytest.raises(ValueError, match="Unknown icon"):
        icon("rocket", DARK.text_secondary, 20)
