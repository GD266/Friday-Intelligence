"""Manual UI snapshot renderer (never run by pytest).

Builds the real main window offscreen against a fake core, fills the
transcript with representative content, and writes PNGs of both themes at
two window sizes into %LOCALAPPDATA%\\Friday\\tmp\\ui_snapshots.

Usage: python scripts/ui_snapshot.py
"""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from friday.core.service import CoreService  # noqa: E402
from friday.ui.main_window import MainWindow, create_application  # noqa: E402
from friday.ui.theme import apply_theme  # noqa: E402


def _snapshot_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local)
    else:  # Windows only; keep the manual script usable elsewhere.
        base = Path.home() / "AppData" / "Local"
    path = base / "Friday" / "tmp" / "ui_snapshots"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fill_transcript(window: MainWindow) -> None:
    """Add one of each transcript line type through the real helpers."""
    window._append_user("Help me plan a quiet Saturday.")
    window._begin_assistant()
    window._append_token("Here is a simple plan:\n")
    window._append_token("1. Walk by the river.\n")
    window._append_token("2. Read for an hour.\n")
    window._append_token("3. Cook something new.")
    window._assistant_open = False
    window._assistant_has_tokens = False
    window._append_tool_started("open_app", "notepad")
    window._finish_tool_line("open_app", "ok", "notepad opened")
    window._append_error("ProviderError", "Connection reset. Try again.")
    window._append_notice("Saved 1 fact: prefers tea over coffee.")
    window._append_notice(
        "Speech skipped while the microphone was open.", kind="speech"
    )


def main() -> None:
    app = create_application()
    output = _snapshot_dir()
    sizes = ((1100, 720), (900, 600))
    paths: list[Path] = []

    for mode in ("dark", "light"):
        apply_theme(app, mode)
        window = MainWindow(CoreService())
        try:
            _fill_transcript(window)
            for width, height in sizes:
                window.resize(width, height)
                window.show()
                QApplication.processEvents()
                path = output / f"friday_{mode}_{width}x{height}.png"
                window.grab().save(str(path), "PNG")
                paths.append(path)
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

    for path in paths:
        print(path)


if __name__ == "__main__":
    main()
