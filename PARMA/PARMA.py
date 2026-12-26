"""Autodesk Fusion add-in entry point for PARMA.

PARMA (Parametric AI Review and Modelling Assistant) is a local-key,
chatbox-only parametric CAD coworker that runs entirely inside a docked Fusion
HTML palette with zero external pip dependencies.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Any, List, Optional

import adsk.core  # type: ignore
import adsk.fusion  # type: ignore

# Ensure the parent directory containing the PARMA/ package is on sys.path so
# relative and absolute imports work reliably regardless of how Fusion loads the add-in.
_ADDIN_DIR = Path(__file__).resolve().parent
_ADDIN_PARENT = str(_ADDIN_DIR.parent)
if _ADDIN_PARENT not in sys.path:
    sys.path.insert(0, _ADDIN_PARENT)

from PARMA.ui.palette import ParmaPaletteController  # noqa: E402

COMMAND_ID = "PARMA_TogglePaletteCmd"
COMMAND_NAME = "PARMA Assistant"
COMMAND_TOOLTIP = "Open or focus the PARMA (Parametric AI Review and Modelling Assistant) palette."
TARGET_PANEL_ID = "SolidScriptsAddinsPanel"

# Retain all Fusion event handlers at module scope so Python GC never collects them.
_handlers: List[Any] = []
_controller: Optional[ParmaPaletteController] = None


class _CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: adsk.core.CommandCreatedEventArgs) -> None:
        try:
            cmd = args.command
            on_execute = _CommandExecuteHandler()
            cmd.execute.add(on_execute)
            _handlers.append(on_execute)
        except Exception:
            _report_error("Failed to create PARMA command")


class _CommandExecuteHandler(adsk.core.CommandEventHandler):
    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: adsk.core.CommandEventArgs) -> None:
        try:
            if _controller is not None:
                _controller.toggle_palette()
        except Exception:
            _report_error("Failed to toggle PARMA palette")


class _DocumentCleanupHandler(adsk.core.DocumentEventHandler):
    """Guarantees temporary ghost preview graphics are cleared before saving or closing.

    Note: DocumentEventArgs.isSaveCanceled is not implemented in Fusion, so we
    unconditionally clean up preview graphics inside the handler.
    """

    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: adsk.core.DocumentEventArgs) -> None:
        try:
            if _controller is not None:
                _controller.clear_previews_safely()
        except Exception:
            pass


def _report_error(prefix: str) -> None:
    app = adsk.core.Application.get()
    if app and app.userInterface:
        app.userInterface.messageBox(f"{prefix}:\n{traceback.format_exc()}")


def run(context: Any) -> None:
    """Fusion add-in start lifecycle hook."""
    global _controller
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        _controller = ParmaPaletteController(app=app, addin_dir=_ADDIN_DIR)
        _controller.start()

        # Register documentSaving and documentClosing preview cleanup hooks.
        save_handler = _DocumentCleanupHandler()
        app.documentSaving.add(save_handler)
        _handlers.append(save_handler)

        close_handler = _DocumentCleanupHandler()
        app.documentClosing.add(close_handler)
        _handlers.append(close_handler)

        # Register the toolbar button in SOLID / UTILITIES > Add-Ins panel.
        cmd_defs = ui.commandDefinitions
        cmd_def = cmd_defs.itemById(COMMAND_ID)
        if cmd_def is None:
            cmd_def = cmd_defs.addButtonDefinition(COMMAND_ID, COMMAND_NAME, COMMAND_TOOLTIP)

        on_created = _CommandCreatedHandler()
        cmd_def.commandCreated.add(on_created)
        _handlers.append(on_created)

        panel = ui.allToolbarPanels.itemById(TARGET_PANEL_ID)
        if panel is not None and panel.controls.itemById(COMMAND_ID) is None:
            ctrl = panel.controls.addCommand(cmd_def)
            ctrl.isPromoted = True
            ctrl.isPromotedByDefault = True

        # Open the palette when the user launches PARMA manually.
        _controller.toggle_palette()
    except Exception:
        _report_error("PARMA failed to start")


def stop(context: Any) -> None:
    """Fusion add-in stop lifecycle hook."""
    global _controller
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        if _controller is not None:
            _controller.stop()
            _controller = None

        panel = ui.allToolbarPanels.itemById(TARGET_PANEL_ID)
        if panel is not None:
            ctrl = panel.controls.itemById(COMMAND_ID)
            if ctrl is not None:
                ctrl.deleteMe()

        cmd_def = ui.commandDefinitions.itemById(COMMAND_ID)
        if cmd_def is not None:
            cmd_def.deleteMe()

        _handlers.clear()
    except Exception:
        _report_error("PARMA encountered an error while stopping")
