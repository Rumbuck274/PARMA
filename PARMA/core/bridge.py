"""Thread-safe background-task to Fusion main-thread event bridge.

Fusion UI calls such as palette.sendInfoToHTML must run on the main thread,
and must NEVER be called synchronously inside incomingFromHTML (doing so causes
a circular wait deadlock that freezes Fusion). This module dispatches work on a
daemon thread and posts results back to the main thread via CustomEvent.
"""

from __future__ import annotations

import json
import threading
import traceback
from typing import Any, Callable, Dict, List, Optional

try:
    import adsk.core  # type: ignore
except ImportError:  # pragma: no cover - unit tests run outside Fusion
    adsk = None

# Unique identifier registered with Fusion's CustomEvent dispatcher.
CUSTOM_EVENT_ID = "PARMA_MainThreadBridgeEvent"


class MainThreadBridge:
    """Dispatches background worker results safely onto Fusion's main thread."""

    def __init__(
        self,
        app: Any,
        on_main_thread_event: Callable[[Dict[str, Any]], None],
        event_id: str = CUSTOM_EVENT_ID,
    ) -> None:
        self._app = app
        self._on_main_thread_event = on_main_thread_event
        self._event_id = event_id
        self._custom_event: Any = None
        self._handlers: List[Any] = []
        self._active_threads: List[threading.Thread] = []
        self._lock = threading.Lock()
        # Tracks whether the bridge is currently registered so late background
        # threads finishing after add-in stop() do not fire a dead CustomEvent.
        self._running = False

    def start(self) -> None:
        """Register the Fusion CustomEvent and retain its handler."""
        self._running = True
        if self._app is None:
            return
        # Unregister any stale event left over from an abnormal previous shutdown.
        try:
            self._app.unregisterCustomEvent(self._event_id)
        except Exception:
            pass

        self._custom_event = self._app.registerCustomEvent(self._event_id)
        handler = self._build_handler()
        if handler is not None and self._custom_event is not None:
            self._custom_event.add(handler)
            # Keep a strong Python reference so Fusion's weak C++ pointer stays valid.
            self._handlers.append(handler)

    def stop(self) -> None:
        """Unregister the CustomEvent cleanly on add-in shutdown."""
        self._running = False
        if self._custom_event is not None:
            for handler in self._handlers:
                try:
                    self._custom_event.remove(handler)
                except Exception:
                    pass
        if self._app is not None:
            try:
                self._app.unregisterCustomEvent(self._event_id)
            except Exception:
                pass
        self._custom_event = None
        self._handlers.clear()

    def post_to_main_thread(self, event_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        """Queue a JSON payload to be delivered on Fusion's main thread."""
        envelope = {
            "type": event_type,
            "payload": payload if payload is not None else {},
        }
        serialised = json.dumps(envelope, ensure_ascii=False)
        if self._app is not None and hasattr(self._app, "fireCustomEvent"):
            # Skip firing if stop() has already unregistered the CustomEvent.
            if not self._running:
                return
            try:
                self._app.fireCustomEvent(self._event_id, serialised)
            except Exception:
                # Fusion may be shutting down while a daemon thread finishes.
                pass
        else:
            # Direct synchronous fallback for non-Fusion unit test harnesses.
            self._on_main_thread_event(envelope)

    def run_in_background(
        self,
        task_name: str,
        worker_fn: Callable[[], Dict[str, Any]],
        result_event_type: str,
        error_event_type: str = "error",
    ) -> threading.Thread:
        """Run a blocking task (such as an AI HTTP call) on a daemon thread."""

        def _runner() -> None:
            try:
                result = worker_fn()
                self.post_to_main_thread(result_event_type, result)
            except Exception as exc:
                # Funnel any background failure back to the UI as a structured error event.
                self.post_to_main_thread(
                    error_event_type,
                    {
                        "task": task_name,
                        "message": str(exc),
                        "detail": traceback.format_exc(limit=3),
                    },
                )

        # Daemon threads never block Fusion from exiting if a request is still in flight.
        thread = threading.Thread(target=_runner, name=f"PARMA-{task_name}", daemon=True)
        with self._lock:
            # Prune finished threads so the tracking list stays compact.
            self._active_threads = [t for t in self._active_threads if t.is_alive()]
            self._active_threads.append(thread)
        thread.start()
        return thread

    def _build_handler(self) -> Any:
        """Build the Fusion CustomEventHandler that deserialises envelopes on the main thread."""
        callback = self._on_main_thread_event
        app = self._app
        if adsk is None:
            return None

        class _BridgeEventHandler(adsk.core.CustomEventHandler):
            def __init__(self) -> None:
                super().__init__()

            def notify(self, args: Any) -> None:
                try:
                    raw = getattr(args, "additionalInfo", "") or "{}"
                    envelope = json.loads(raw)
                    if isinstance(envelope, dict):
                        callback(envelope)
                except Exception:
                    # Log to Fusion's Text Commands log if available instead of failing silently.
                    if app is not None and hasattr(app, "log"):
                        try:
                            app.log(f"PARMA MainThreadBridge error:\n{traceback.format_exc()}")
                        except Exception:
                            pass

        return _BridgeEventHandler()
