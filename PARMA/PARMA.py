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

# Fusion may launch an add-in without its parent directory on sys.path.
# Adding the parent of PARMA/ ensures absolute imports (`from PARMA...`) always resolve.
_ADDIN_DIR = Path(__file__).resolve().parent
_ADDIN_PARENT = str(_ADDIN_DIR.parent)
if _ADDIN_PARENT not in sys.path:
    sys.path.insert(0, _ADDIN_PARENT)

from PARMA.ui.palette import ParmaPaletteController  # noqa: E402

# Unique Fusion UI identifiers for the ribbon button and target toolbar panel.
COMMAND_ID = "PARMA_TogglePaletteCmd"
COMMAND_NAME = "PARMA Assistant"
COMMAND_TOOLTIP = "Open or focus the PARMA (Parametric AI Review and Modelling Assistant) palette."
TARGET_PANEL_ID = "SolidScriptsAddinsPanel"

# Fusion's C++ event system holds only weak references to Python event handlers.
# Retaining every active handler at module scope prevents Python's garbage collector
# from destroying them while the add-in is running.
_handlers: List[Any] = []
_controller: Optional[ParmaPaletteController] = None
_execute_handler: Optional["_CommandExecuteHandler"] = None
_save_handler: Optional["_DocumentCleanupHandler"] = None
_close_handler: Optional["_DocumentCleanupHandler"] = None


class _CommandCreatedHandler(adsk.core.CommandCreatedEventHandler):
    """Wires the execute callback whenever the user clicks the PARMA toolbar button."""

    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: adsk.core.CommandCreatedEventArgs) -> None:
        global _execute_handler
        try:
            cmd = args.command
            # Reuse a single execute handler instance rather than appending a new one
            # to _handlers on every click (avoids unbounded handler growth over long sessions).
            if _execute_handler is None:
                _execute_handler = _CommandExecuteHandler()
                _handlers.append(_execute_handler)
            cmd.execute.add(_execute_handler)
        except Exception:
            _report_error("Failed to create PARMA command")


class _CommandExecuteHandler(adsk.core.CommandEventHandler):
    """Toggles the docked PARMA HTML palette when the toolbar command executes."""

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
    unconditionally remove preview graphics inside the handler to ensure temporary
    customGraphicsGroups are never persisted into a user's .f3d document.
    """

    def __init__(self) -> None:
        super().__init__()

    def notify(self, args: adsk.core.DocumentEventArgs) -> None:
        try:
            if _controller is not None:
                _controller.clear_previews_safely()
        except Exception:
            # Never block Fusion from saving or closing a document if cleanup fails.
            pass


def _report_error(prefix: str) -> None:
    """Display an unhandled add-in error in Fusion's modal message box."""
    app = adsk.core.Application.get()
    if app and app.userInterface:
        app.userInterface.messageBox(f"{prefix}:\n{traceback.format_exc()}")


def run(context: Any) -> None:
    """Fusion add-in start lifecycle hook called when the user enables PARMA."""
    global _controller, _save_handler, _close_handler
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        # Initialise the palette controller and register the main-thread CustomEvent bridge.
        _controller = ParmaPaletteController(app=app, addin_dir=_ADDIN_DIR)
        _controller.start()

        # Register documentSaving and documentClosing hooks so ghost previews are
        # always cleaned up before Fusion writes or closes a document.
        _save_handler = _DocumentCleanupHandler()
        app.documentSaving.add(_save_handler)
        _handlers.append(_save_handler)

        _close_handler = _DocumentCleanupHandler()
        app.documentClosing.add(_close_handler)
        _handlers.append(_close_handler)

        # Register (or reuse) the toolbar button in SOLID / UTILITIES > Add-Ins panel.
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
            # Promote the button so it appears directly on the toolbar ribbon.
            ctrl.isPromoted = True
            ctrl.isPromotedByDefault = True

        # Open the docked palette immediately when the user launches PARMA.
        _controller.toggle_palette()
    except Exception:
        _report_error("PARMA failed to start")


def stop(context: Any) -> None:
    """Fusion add-in stop lifecycle hook called when the user stops or reloads PARMA."""
    global _controller, _execute_handler, _save_handler, _close_handler
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface

        # Unhook application-level document events before dropping Python references.
        if _save_handler is not None:
            try:
                app.documentSaving.remove(_save_handler)
            except Exception:
                pass
            _save_handler = None

        if _close_handler is not None:
            try:
                app.documentClosing.remove(_close_handler)
            except Exception:
                pass
            _close_handler = None

        # Shut down the palette, CustomEvent bridge, and any lingering preview graphics.
        if _controller is not None:
            _controller.stop()
            _controller = None

        # Remove the toolbar control and command definition so Fusion stays clean on stop.
        panel = ui.allToolbarPanels.itemById(TARGET_PANEL_ID)
        if panel is not None:
            ctrl = panel.controls.itemById(COMMAND_ID)
            if ctrl is not None:
                ctrl.deleteMe()

        cmd_def = ui.commandDefinitions.itemById(COMMAND_ID)
        if cmd_def is not None:
            cmd_def.deleteMe()

        _execute_handler = None
        _handlers.clear()
    except Exception:
        _report_error("PARMA encountered an error while stopping")
