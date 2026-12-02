"""Offscreen palette tests for the main window transcript."""

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from friday.core.service import CoreService
from friday.ui.main_window import MainWindow
from friday.ui.theme import apply_theme


def _channel_luminance(value: int) -> float:
    srgb = value / 255.0
    if srgb <= 0.04045:
        return srgb / 12.92
    return ((srgb + 0.055) / 1.055) ** 2.4


def _relative_luminance(color: QColor) -> float:
    return (
        0.2126 * _channel_luminance(color.red())
        + 0.7152 * _channel_luminance(color.green())
        + 0.0722 * _channel_luminance(color.blue())
    )


def _contrast_ratio(first: QColor, second: QColor) -> float:
    first_luminance = _relative_luminance(first)
    second_luminance = _relative_luminance(second)
    lighter = max(first_luminance, second_luminance)
    darker = min(first_luminance, second_luminance)
    return (lighter + 0.05) / (darker + 0.05)


def _mapped_rect(widget: QWidget, viewport: QWidget) -> QRect:
    """Return a widget rectangle in the viewport's coordinate space."""
    top_left = widget.mapTo(viewport, widget.rect().topLeft())
    bottom_right = widget.mapTo(viewport, widget.rect().bottomRight())
    return QRect(top_left, bottom_right)


def _dominant_color(image: QImage, rect: QRect) -> QColor:
    """Return the most common rendered pixel color inside a rectangle."""
    counts: dict[str, int] = {}
    left = max(0, rect.left())
    top = max(0, rect.top())
    right = min(image.width() - 1, rect.right())
    bottom = min(image.height() - 1, rect.bottom())
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            name = image.pixelColor(x, y).name()
            counts[name] = counts.get(name, 0) + 1
    name = max(counts, key=counts.get)
    return QColor(name)


def _foreground_color(image: QImage, rect: QRect, background: QColor) -> QColor:
    """Return the pixel with the strongest contrast to the background."""
    best = background
    best_ratio = 1.0
    left = max(0, rect.left())
    top = max(0, rect.top())
    right = min(image.width() - 1, rect.right())
    bottom = min(image.height() - 1, rect.bottom())
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            color = image.pixelColor(x, y)
            ratio = _contrast_ratio(color, background)
            if ratio > best_ratio:
                best = color
                best_ratio = ratio
    return best


def _light_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#f3f3f3"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#1a1a1a"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#f7f7f7"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#1a1a1a"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#f3f3f3"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#1a1a1a"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#0078d7"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor("#0066cc"))
    return palette


def _dark_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#252526"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#2d2d30"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#f0f0f0"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#2d2d30"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f0f0f0"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#0078d7"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor("#4da6ff"))
    return palette


@pytest.mark.parametrize(
    "palette_factory",
    [_light_palette, _dark_palette],
    ids=["light", "dark"],
)
def test_transcript_contrast_in_both_themes(
    qt_app: QApplication, palette_factory
) -> None:
    """Render offscreen and check transcript text against its background."""
    original_palette = qt_app.palette()
    window = None
    try:
        qt_app.setPalette(palette_factory())
        window = MainWindow(CoreService())
        window.show()
        qt_app.processEvents()
        window.grab()

        palette = window._transcript.palette()
        text = palette.color(QPalette.ColorRole.Text)

        # Sample the transcript's rendered viewport instead of the palette so
        # a hardcoded background would be caught here.  Keep the point in the
        # top-left corner away from the centred empty-state hero, which covers
        # the centre of the viewport while the transcript has no messages.
        viewport = window._transcript.viewport()
        image = viewport.grab().toImage()
        sample = QPoint(8, 8)
        assert viewport.rect().contains(sample)
        background = image.pixelColor(sample.x(), sample.y())

        assert _contrast_ratio(text, background) >= 4.5

        error = window._error_color()
        assert _contrast_ratio(error, background) >= 4.5
        assert error.red() > error.green()
        assert error.red() > error.blue()

        # Fail loudly if the hero ever grows to cover the sample point.
        for child in window._empty_state.findChildren(QWidget):
            child_rect = _mapped_rect(child, viewport)
            assert not child_rect.contains(sample), (
                f"sample point {sample.toTuple()} is covered by the hero "
                f"{child.__class__.__name__} at {child_rect.getRect()}"
            )
    finally:
        if window is not None:
            window.close()
            window.deleteLater()
        qt_app.setPalette(original_palette)
        qt_app.processEvents()


@pytest.mark.parametrize("theme_mode", ["light", "dark"])
def test_hero_text_contrast_in_both_themes(
    qt_app: QApplication, theme_mode: str
) -> None:
    """Check hero label tokens against the real pixels of their theme."""
    original_palette = qt_app.palette()
    original_stylesheet = qt_app.styleSheet()
    original_style_name = qt_app.style().objectName()
    original_mode = qt_app.property("fridayThemeMode")
    window = None
    try:
        tokens = apply_theme(qt_app, theme_mode)
        window = MainWindow(CoreService())
        window.show()
        qt_app.processEvents()
        window.grab()

        viewport = window._transcript.viewport()
        image = viewport.grab().toImage()
        labels = (
            (window._hero_greeting, tokens.text, "hero greeting"),
            (window._hero_hint, tokens.text_secondary, "hero hint"),
        )
        for label, token_color, name in labels:
            text = QColor(token_color)
            label_rect = _mapped_rect(label, viewport)
            # The transparent label's dominant pixel is the real background
            # behind it; glyphs cover only a minority of the label rectangle.
            background = _dominant_color(image, label_rect)
            assert background.name().lower() == tokens.surface.lower(), (
                f"{name} background {background.name()} does not match the "
                f"{theme_mode} transcript token {tokens.surface}"
            )
            rendered = _foreground_color(image, label_rect, background)
            ratio = _contrast_ratio(rendered, background)
            assert ratio >= 4.5, (
                f"{name} contrast {ratio:.3f} is below 4.5: "
                f"text {rendered.name()} on background {background.name()}"
            )
            assert rendered.name().lower() == text.name().lower(), (
                f"{name} rendered text {rendered.name()} does not match the "
                f"{theme_mode} token {text.name()}"
            )
    finally:
        if window is not None:
            window.close()
            window.deleteLater()
        if original_style_name:
            qt_app.setStyle(original_style_name)
        qt_app.setPalette(original_palette)
        qt_app.setStyleSheet(original_stylesheet)
        qt_app.setProperty("fridayThemeMode", original_mode)
        qt_app.processEvents()
