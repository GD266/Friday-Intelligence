"""Manual presence-orb preview.

Run this file directly on Windows to inspect the orb without FRIDAY:

    python scripts/orb_preview.py

This is a manual tool only.  It is intentionally outside pytest's test paths.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from friday.ui.presence import PresenceOrb
from friday.ui.theme import apply_theme

PREVIEW_SIZE = 96
STATE_INPUTS = {
    "Idle": ("idle", False, False, True),
    "Listening": ("recording", False, False, True),
    "Transcribing": ("processing", False, False, True),
    "Thinking": ("idle", True, False, True),
    "Speaking": ("idle", False, True, True),
    "Error": ("idle", False, False, False),
}


def main() -> int:
    """Open the manual preview window."""
    app = QApplication.instance() or QApplication(sys.argv)
    tokens = apply_theme(app, "dark")

    window = QWidget()
    window.setWindowTitle("FRIDAY Presence Orb Preview")
    layout = QVBoxLayout(window)

    orb = PresenceOrb(tokens)
    orb.setFixedSize(PREVIEW_SIZE, PREVIEW_SIZE)
    layout.addWidget(orb, alignment=Qt.AlignmentFlag.AlignCenter)

    state_label = QLabel("Idle")
    state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(state_label)

    state_grid = QGridLayout()
    for index, state in enumerate(STATE_INPUTS):
        button = QPushButton(state)
        button.clicked.connect(
            lambda checked=False, selected=state: _select_state(
                orb, state_label, selected
            )
        )
        state_grid.addWidget(button, index // 3, index % 3)
    layout.addLayout(state_grid)

    level_row = QHBoxLayout()
    level_row.addWidget(QLabel("Mic level"))
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(0, 100)
    slider.setValue(35)
    slider.valueChanged.connect(
        lambda value: orb.set_mic_level(value / 100.0)
    )
    level_row.addWidget(slider)
    layout.addLayout(level_row)

    options_row = QHBoxLayout()
    dark_button = QPushButton("Dark")
    light_button = QPushButton("Light")
    animations = QCheckBox("Animations")
    animations.setChecked(True)
    animations.toggled.connect(orb.set_animations_enabled)
    options_row.addWidget(dark_button)
    options_row.addWidget(light_button)
    options_row.addWidget(animations)
    layout.addLayout(options_row)

    def set_theme(mode: str) -> None:
        selected_tokens = apply_theme(app, mode)
        orb.set_tokens(selected_tokens)

    dark_button.clicked.connect(lambda: set_theme("dark"))
    light_button.clicked.connect(lambda: set_theme("light"))

    _select_state(orb, state_label, "Idle")
    window.show()
    return app.exec()


def _select_state(
    orb: PresenceOrb, state_label: QLabel, state: str
) -> None:
    """Apply one preview state without touching the main application."""
    voice_state, streaming, speaking, core_ok = STATE_INPUTS[state]
    orb.set_inputs(voice_state, streaming, speaking, core_ok)
    state_label.setText(state)


if __name__ == "__main__":
    raise SystemExit(main())
