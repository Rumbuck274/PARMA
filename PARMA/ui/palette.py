"""Docked Autodesk Fusion HTML palette controller for PARMA.

CRITICAL DEADLOCK PREVENTION:
Inside palette.incomingFromHTML.add, we NEVER call palette.sendInfoToHTML
directly. Doing so triggers a circular UI wait that freezes Fusion. Instead:
1. incomingFromHTML replies immediately via eventArgs.returnData with a
   lightweight JSON acknowledgement.
2. Outbound AI HTTP calls and GitHub update checks run on background
   threading.Thread workers via MainThreadBridge.
3. Completed results are posted back onto Fusion's main thread using
   app.registerCustomEvent / app.fireCustomEvent, and only then pushed to the
   HTML UI via palette.sendInfoToHTML.
"""

from __future__ import annotations

import inspect
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore
except ImportError:  # pragma: no cover - unit tests run outside Fusion
    adsk = None

from ..core.bridge import MainThreadBridge
from ..core.builder import (
    ParametricBuilder,
    timeline_step_back,
    timeline_step_forward,
    trigger_native_redo,
    trigger_native_undo,
)
from ..core.config_store import ConfigStore
from ..core.context_reader import (
    capture_viewport_screenshot,
    check_interference,
    estimate_context_size,
    get_physical_properties,
    read_active_selection,
    read_model_summary,
)
from ..core.exporter import (
    export_sketch_dxf,
    export_step,
    export_stl,
    generate_standalone_script,
)
from ..core.mesh_analyzer import (
    analyze_fusion_mesh_body,
    analyze_mesh_file,
    build_mesh_rebuild_prompt,
)
from ..core.notes import list_design_notes, save_design_note
from ..core.plan_schema import PlanValidationError
from ..core.preview import PreviewManager
from ..core.printer_splitter import (
    assess_model_for_printer_split,
    build_split_to_printer_prompt,
    list_printer_and_material_options,
)
from ..core.version import VERSION
from ..providers.base import (
    ALLOWED_IMAGE_MIME_TYPES,
    ALLOWED_VIDEO_MIME_TYPES,
    SYSTEM_PROMPT_TEMPLATE,
    discover_providers,
)
from ..updater.github_updater import GitHubUpdater

PALETTE_ID = "PARMA_ChatPalette"
PALETTE_TITLE = "PARMA Assistant"
# Cap in-memory chat history so long sessions do not grow unboundedly.
MAX_STORED_MESSAGES = 50


class ParmaPaletteController:
    """Coordinates the Fusion HTML palette, bridge, builder, providers, and updater."""

    def __init__(
        self,
        app: Any,
        addin_dir: Path,
        config_store: Optional[ConfigStore] = None,
    ) -> None:
        self.app = app
        self.ui = getattr(app, "userInterface", None)
        self.addin_dir = Path(addin_dir)
        self.config_store = config_store or ConfigStore()
        self.preview_manager = PreviewManager()
        self.builder = ParametricBuilder()
        self.updater = GitHubUpdater(config_store=self.config_store)
        self.bridge = MainThreadBridge(app, self._handle_main_thread_event)

        self.palette: Any = None
        self._handlers: List[Any] = []
        self._providers: Dict[str, Any] = {}
        self._provider_warnings: List[str] = []
        self._messages: List[Dict[str, str]] = []
        self._captured_selection: List[Dict[str, Any]] = []
        self._captured_mesh_analysis: Optional[Dict[str, Any]] = None
        self._last_approved_plan: Optional[Dict[str, Any]] = None
        self._pending_update: Optional[Dict[str, Any]] = None

        self.reload_providers()

    def reload_providers(self) -> None:
        """Discover built-in and ~/.parma/providers/ adapters."""
        self.config_store.ensure_dirs()
        builtin_dir = self.addin_dir / "providers"
        self._providers, self._provider_warnings = discover_providers(
            builtin_dir=builtin_dir,
            user_providers_dir=self.config_store.providers_dir,
        )

    def _active_design(self) -> Any:
        """Return the active Fusion parametric Design, or None if another workspace is open."""
        if self.app is None or adsk is None:
            return None
        return adsk.fusion.Design.cast(self.app.activeProduct)

    def start(self) -> None:
        """Register the main-thread CustomEvent bridge."""
        self.bridge.start()

    def stop(self) -> None:
        """Clean up previews, palette, handlers, and CustomEvent on add-in stop."""
        self.preview_manager.clear_previews(self._active_design())
        self.bridge.stop()
        if self.palette is not None:
            try:
                self.palette.deleteMe()
            except Exception:
                pass
            self.palette = None
        self._handlers.clear()

    def clear_previews_safely(self) -> None:
        """Clear temporary ghost graphics (called on documentSaving/documentClosing)."""
        self.preview_manager.clear_previews(self._active_design())

    def toggle_palette(self) -> None:
        """Create or show/focus the docked PARMA HTML palette."""
        if self.ui is None:
            return

        existing = self.ui.palettes.itemById(PALETTE_ID)
        if existing is not None:
            self.palette = existing
            # Re-attach incomingFromHTML if we reconnected to a palette left from a prior run.
            if not self._handlers:
                self._attach_palette_handlers(existing)
            self.palette.isVisible = not self.palette.isVisible
            return

        html_path = (self.addin_dir / "ui" / "index.html").resolve()
        html_url = html_path.as_uri()

        # Pass useNewWebBrowser=True so Fusion uses QtWebEngine (modern HTML5/JS/CSS)
        # instead of the retired legacy browser control.
        palette = self.ui.palettes.add(
            PALETTE_ID,
            PALETTE_TITLE,
            html_url,
            True,   # isVisible
            True,   # showCloseButton
            True,   # isResizable
            420,    # width
            760,    # height
            True,   # useNewWebBrowser
        )
        if adsk is not None and hasattr(adsk.core, "PaletteDockingStates"):
            palette.dockingState = adsk.core.PaletteDockingStates.PaletteDockStateRight

        self.palette = palette
        self._attach_palette_handlers(palette)

    def _attach_palette_handlers(self, palette: Any) -> None:
        """Attach the Fusion HTMLEventHandler that receives messages from index.html."""
        if adsk is None:
            return

        controller = self

        class _IncomingHandler(adsk.core.HTMLEventHandler):
            def __init__(self) -> None:
                super().__init__()

            def notify(self, args: Any) -> None:
                # NEVER call palette.sendInfoToHTML synchronously here — return via args.returnData!
                try:
                    action = str(getattr(args, "action", "") or "")
                    raw_data = str(getattr(args, "data", "") or "{}")
                    payload = json.loads(raw_data) if raw_data else {}
                    ack = controller.handle_incoming_action(action, payload)
                    args.returnData = json.dumps(ack, ensure_ascii=False)
                except Exception as exc:
                    args.returnData = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

        handler = _IncomingHandler()
        palette.incomingFromHTML.add(handler)
        # Retain handler reference on self so Python GC does not destroy it.
        self._handlers.append(handler)

    def _push_to_ui(self, action: str, payload: Dict[str, Any]) -> None:
        """Push an asynchronous event from Fusion's main thread into the HTML palette."""
        if self.palette is None:
            return
        try:
            self.palette.sendInfoToHTML(action, json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def _handle_main_thread_event(self, envelope: Dict[str, Any]) -> None:
        """Handle CustomEvent payloads safely on Fusion's main thread."""
        event_type = str(envelope.get("type", ""))
        payload = envelope.get("payload", {})
        if not isinstance(payload, dict):
            payload = {"data": payload}

        if event_type == "ai_reply":
            self._on_ai_reply(payload)
        elif event_type == "update_check_result":
            if payload.get("update_available") and payload.get("asset"):
                self._pending_update = payload
            self._push_to_ui("update_status", payload)
        elif event_type == "update_install_result":
            self._push_to_ui("update_status", payload)
        elif event_type == "error":
            self._push_to_ui("error", payload)
        else:
            self._push_to_ui(event_type, payload)

    def _append_message(self, role: str, content: str) -> None:
        """Append a chat turn and trim history to MAX_STORED_MESSAGES."""
        self._messages.append({"role": role, "content": content})
        if len(self._messages) > MAX_STORED_MESSAGES:
            self._messages = self._messages[-MAX_STORED_MESSAGES:]

    def _on_ai_reply(self, payload: Dict[str, Any]) -> None:
        """Validate any AI-proposed plan on the main thread and push the reply to index.html."""
        reply_text = str(payload.get("reply", "")).strip()
        raw_plan = payload.get("plan")
        review_only = bool(payload.get("review_only", False))

        if reply_text:
            self._append_message("assistant", reply_text)

        staged_plan = None
        validation_errors: List[str] = []
        if raw_plan is not None:
            try:
                staged_plan = self.builder.load_plan(raw_plan, review_only=review_only)
            except PlanValidationError as exc:
                validation_errors = exc.errors

        self._push_to_ui(
            "ai_reply",
            {
                "reply": reply_text,
                "plan": staged_plan,
                "validation_errors": validation_errors,
                "review_only": review_only,
                "meta": payload.get("raw_meta", {}),
            },
        )

    def _resolve_active_model_capabilities(
        self,
        provider_id: Optional[str] = None,
        model_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Resolve image/video analysis capabilities and limits for a provider + model pair."""
        cfg = self.config_store.load_config()
        pid = str(provider_id or cfg.get("active_provider") or "openai_compatible").strip()
        provider = self._providers.get(pid)
        if provider is None:
            return {
                "provider_id": pid,
                "model": str(model_id or "").strip(),
                "supports_image": False,
                "supports_video": False,
                "max_images": 0,
                "max_videos": 0,
                "max_image_mb": 0.0,
                "max_video_mb": 0.0,
                "image_limit_note": "",
                "video_limit_note": "",
            }
        pcfg = self.config_store.get_provider_config(pid)
        resolved_model = (
            str(model_id or "").strip()
            or str(pcfg.get("model") or pcfg.get("deployment") or "").strip()
            or provider.default_model_name()
        )
        caps = provider.get_model_capabilities(resolved_model)
        return {"provider_id": pid, "model": resolved_model, **caps}

    def _build_initial_state(self) -> Dict[str, Any]:
        """Build the sanitised bootstrap payload sent to index.html on init."""
        cfg = self.config_store.get_sanitised_config()
        presets = self.config_store.load_presets()
        providers_list = [p.describe() for p in self._providers.values()]
        return {
            "version": VERSION,
            "config": cfg,
            "providers": providers_list,
            "active_model_capabilities": self._resolve_active_model_capabilities(),
            "provider_warnings": self._provider_warnings,
            "presets": presets,
            "printer_options": list_printer_and_material_options(),
            "staged_plan": self.builder.active_plan,
            "selection": self._captured_selection,
        }

    def handle_incoming_action(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Handle an action from index.html and return an immediate JSON ack.

        Any long-running HTTP work is launched in a background thread via
        self.bridge.run_in_background; UI updates arrive via CustomEvent.
        """
        if action == "init":
            self.reload_providers()
            return {"ok": True, "state": self._build_initial_state()}

        if action == "save_settings":
            self.config_store.update_settings(payload)
            self.reload_providers()
            return {
                "ok": True,
                "config": self.config_store.get_sanitised_config(),
                "active_model_capabilities": self._resolve_active_model_capabilities(),
            }

        if action == "get_model_capabilities":
            caps = self._resolve_active_model_capabilities(
                provider_id=payload.get("provider_id"),
                model_id=payload.get("model"),
            )
            return {"ok": True, "capabilities": caps}

        if action == "fetch_models":
            return self._start_fetch_models(payload)

        if action == "estimate_context":
            include_summary = bool(payload.get("include_summary", False))
            prompt_text = str(payload.get("prompt", ""))
            ctx: Dict[str, Any] = {"selection": self._captured_selection}
            if include_summary:
                ctx["model_summary"] = read_model_summary(self._active_design())
            est = estimate_context_size({"prompt": prompt_text, "context": ctx})
            return {"ok": True, "estimate": est}

        if action == "send_selection":
            self._captured_selection = read_active_selection(self.ui)
            return {
                "ok": True,
                "selection": self._captured_selection,
                "message": f"Captured {len(self._captured_selection)} selected item(s).",
            }

        if action == "send_chat":
            return self._start_ai_turn(payload)

        if action == "update_plan_parameters":
            params = payload.get("parameters", [])
            review_only = bool(payload.get("review_only", False))
            try:
                updated = self.builder.update_staged_parameters(params, review_only=review_only)
                return {"ok": True, "plan": updated}
            except (PlanValidationError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}

        if action == "preview_ghost":
            plan = self.builder.active_plan
            if not plan:
                return {"ok": False, "error": "No proposed plan is currently staged."}
            return self.preview_manager.show_plan_preview(self._active_design(), plan)

        if action == "run_next_step":
            self.preview_manager.clear_previews(self._active_design())
            review_only = bool(payload.get("review_only", False))
            try:
                res = self.builder.run_next_step(self._active_design(), review_only=review_only)
                if res.get("done") and res.get("ok") and self.builder.active_plan:
                    self._last_approved_plan = dict(self.builder.active_plan)
                return res
            except PlanValidationError as exc:
                return {"ok": False, "error": str(exc)}

        if action == "apply_all":
            self.preview_manager.clear_previews(self._active_design())
            review_only = bool(payload.get("review_only", False))
            try:
                res = self.builder.apply_all(self._active_design(), review_only=review_only)
                if res.get("done") and res.get("ok") and self.builder.active_plan:
                    self._last_approved_plan = dict(self.builder.active_plan)
                return res
            except PlanValidationError as exc:
                return {"ok": False, "error": str(exc)}

        if action == "cancel_plan":
            self.preview_manager.clear_previews(self._active_design())
            self.builder.cancel_plan()
            return {"ok": True, "message": "Cancelled proposed plan and cleared preview."}

        if action == "undo":
            return trigger_native_undo(self.ui)

        if action == "redo":
            return trigger_native_redo(self.ui)

        if action == "timeline_back":
            prune = bool(payload.get("prune", False))
            return timeline_step_back(self._active_design(), steps=1, prune=prune)

        if action == "timeline_forward":
            return timeline_step_forward(self._active_design(), steps=1)

        if action == "get_presets":
            return {"ok": True, "presets": self.config_store.load_presets()}

        if action == "check_interference":
            tokens = [s["entity_token"] for s in self._captured_selection if s.get("entity_token")]
            return check_interference(self._active_design(), tokens or None)

        if action == "mass_volume":
            tokens = [s["entity_token"] for s in self._captured_selection if s.get("entity_token")]
            return get_physical_properties(self._active_design(), tokens or None)

        if action == "save_design_note":
            try:
                note = save_design_note(
                    self._active_design(),
                    str(payload.get("name", "design_note")),
                    str(payload.get("text", "")),
                )
                return {"ok": True, "note": note, "message": f"Saved design note '{note['name']}' to document."}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        if action == "list_design_notes":
            return {"ok": True, "notes": list_design_notes(self._active_design())}

        if action == "export_file":
            return self._handle_export(payload)

        if action == "save_standalone_script":
            plan = self.builder.active_plan or self._last_approved_plan
            if not plan:
                return {"ok": False, "error": "No staged or recently approved plan is available to save."}
            out_dir = Path(payload.get("output_dir") or (Path.home() / "PARMA_Scripts"))
            return generate_standalone_script(plan, out_dir, payload.get("script_name"))

        if action == "browse_mesh_file":
            return self._browse_mesh_file()

        if action == "analyze_mesh":
            return self._handle_analyze_mesh(payload)

        if action == "clear_mesh":
            self._captured_mesh_analysis = None
            return {"ok": True, "message": "Cleared attached mesh analysis from context."}

        if action == "split_to_printer":
            return self._handle_split_to_printer(payload)

        if action == "dfm_review":
            return self._handle_dfm_review(payload)

        if action == "check_my_model":
            return self._handle_check_my_model(payload)

        if action == "check_updates":
            force = bool(payload.get("force", False))
            self.bridge.run_in_background(
                "check_updates",
                lambda: self.updater.check_for_updates(force=force),
                result_event_type="update_check_result",
            )
            return {"ok": True, "queued": True, "message": "Checking GitHub Releases in the background..."}

        if action == "install_update":
            if not payload.get("confirmed"):
                return {"ok": False, "error": "Explicit confirmation is required before installing an update."}
            if not self._pending_update or not self._pending_update.get("asset"):
                return {"ok": False, "error": "No verified release update is currently staged."}
            asset = self._pending_update["asset"]
            self.bridge.run_in_background(
                "install_update",
                lambda: self.updater.download_and_install_release(
                    download_url=asset["download_url"],
                    expected_digest=asset["digest"],
                    install_dir=self.addin_dir,
                    confirmed=True,
                ),
                result_event_type="update_install_result",
            )
            return {"ok": True, "queued": True, "message": "Downloading and verifying release archive..."}

        return {"ok": False, "error": f"Unknown palette action: '{action}'."}

    def _browse_mesh_file(self) -> Dict[str, Any]:
        """Open Fusion's native OS file picker for external .stl / .obj mesh files."""
        if self.ui is None or not hasattr(self.ui, "createFileDialog"):
            return {"ok": False, "error": "Fusion file dialog is unavailable; paste the .stl or .obj file path manually."}
        dlg = self.ui.createFileDialog()
        dlg.isMultiSelectEnabled = False
        dlg.title = "Select External Mesh File (.stl or .obj) for Mesh-to-Solid Rebuild"
        dlg.filter = "Mesh Files (*.stl;*.obj);;STL Files (*.stl);;OBJ Files (*.obj);;All Files (*.*)"
        dialog_result = dlg.showOpen()
        ok_enum = getattr(getattr(adsk, "core", None), "DialogResults", None)
        is_ok = (dialog_result == ok_enum.DialogOK) if ok_enum is not None else bool(dialog_result == 0)
        if not is_ok or not getattr(dlg, "filename", ""):
            return {"ok": False, "cancelled": True, "message": "File selection cancelled."}
        return {"ok": True, "file_path": str(dlg.filename)}

    def _handle_analyze_mesh(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Analyse an external .stl/.obj file or active Fusion MeshBody and optionally send to AI."""
        source = str(payload.get("source", "file")).lower()
        if source == "active_mesh_body":
            design = self._active_design()
            root = getattr(design, "rootComponent", None) if design is not None else None
            meshes = getattr(root, "meshBodies", None) if root is not None else None
            if meshes is None or getattr(meshes, "count", 0) == 0:
                return {"ok": False, "error": "No MeshBody was found in the active Fusion design."}
            analysis = analyze_fusion_mesh_body(meshes.item(0))
        else:
            file_path = str(payload.get("file_path", "")).strip()
            unit = str(payload.get("unit", "mm")).strip()
            analysis = analyze_mesh_file(file_path, source_unit=unit)

        if not analysis.get("ok"):
            return {"ok": False, "error": analysis.get("message", "Could not analyse mesh.")}

        self._captured_mesh_analysis = analysis
        send_to_ai = bool(payload.get("send_to_ai", False))
        if send_to_ai:
            user_notes = str(payload.get("notes", ""))
            rebuild_prompt = build_mesh_rebuild_prompt(analysis, user_notes=user_notes)
            turn_ack = self._start_ai_turn(
                {
                    "prompt": rebuild_prompt,
                    "provider_id": payload.get("provider_id"),
                    "review_only": bool(payload.get("review_only", False)),
                    "include_summary": bool(payload.get("include_summary", False)),
                    "attach_screenshot": False,
                }
            )
            if not turn_ack.get("ok"):
                return {
                    "ok": False,
                    "analysis": analysis,
                    "error": turn_ack.get("error", "Mesh analysed, but sending to AI failed."),
                }
            return {
                "ok": True,
                "queued": True,
                "analysis": analysis,
                "message": analysis["message"] + " Sent to AI for parametric solid rebuild.",
            }

        return {
            "ok": True,
            "queued": False,
            "analysis": analysis,
            "message": analysis["message"] + " Attached to next AI prompt.",
        }

    def _handle_split_to_printer(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Assess the open model against the user's 3D printer & material and plan a sensible split."""
        printer_id = str(payload.get("printer_id") or "bambu_x1c_p1s_a1")
        material_id = str(payload.get("material_id") or "PLA")
        custom_bed = payload.get("custom_bed_mm") if isinstance(payload.get("custom_bed_mm"), dict) else None
        joinery_style = str(payload.get("joinery_style") or "auto")
        label_faces = bool(payload.get("label_faces", True))
        user_notes = str(payload.get("notes") or "")

        assessment = assess_model_for_printer_split(
            self._active_design(),
            printer_id=printer_id,
            material_id=material_id,
            custom_bed_mm=custom_bed,
            joinery_style=joinery_style,
            label_faces=label_faces,
            mesh_analysis=self._captured_mesh_analysis,
        )
        if not assessment.get("ok"):
            return {"ok": False, "error": assessment.get("message", "Could not assess model for splitting.")}

        prompt = build_split_to_printer_prompt(assessment, user_notes=user_notes)
        turn_ack = self._start_ai_turn(
            {
                "prompt": prompt,
                "provider_id": payload.get("provider_id"),
                "review_only": bool(payload.get("review_only", False)),
                "include_summary": True,
                "attach_screenshot": False,
                "extra_context": {"printer_split_assessment": assessment},
            }
        )
        if not turn_ack.get("ok"):
            return {"ok": False, "assessment": assessment, "error": turn_ack.get("error", "Failed to send split request.")}
        return {
            "ok": True,
            "queued": True,
            "assessment": assessment,
            "message": assessment["message"] + " Planning feature-aligned splits, joinery, and mating labels...",
        }

    def _handle_dfm_review(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Run a one-click read-only DFM & 3D-printability audit of the active Fusion design."""
        prompt = (
            "Perform a practical Design for Manufacturing (DFM) and 3D-printability review of the active Fusion design.\n"
            "Check and report concisely on:\n"
            "1. Thin walls, stress concentrations, and missing fillets/chamfers.\n"
            "2. FDM / Resin 3D-printing overhangs, bridging, bed orientation, and print clearances.\n"
            "3. Metric fastener hole sizes (ISO 273) and parametric cleanliness (unlinked dimensions or timeline warnings).\n"
            "Do NOT modify the model (set plan to null); give actionable engineering advice."
        )
        return self._start_ai_turn(
            {
                "prompt": prompt,
                "provider_id": payload.get("provider_id"),
                "review_only": True,
                "include_summary": True,
                "attach_screenshot": False,
            }
        )

    def _handle_check_my_model(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Guided 'Build It Yourself' Mode: inspect what the user built manually and coach the next step."""
        staged = self.builder.active_plan
        step_idx = int(payload.get("completed_step_count", 0))
        prompt = (
            "GUIDED LEARNING CHECK: I am building this design myself in Fusion using your plan "
            f"(currently around step {step_idx + 1}).\n"
            "Please inspect the current live model_summary (parameters, timeline features, sketches, bodies, "
            "and any feature warnings/errors), verify whether my manual steps match the plan cleanly, "
            "and coach me on the exact next step to perform in Fusion's toolbar. Set plan to null."
        )
        return self._start_ai_turn(
            {
                "prompt": prompt,
                "provider_id": payload.get("provider_id"),
                "review_only": True,
                "include_summary": True,
                "attach_screenshot": False,
                "extra_context": {"guided_target_plan": staged} if staged else None,
            }
        )

    def _validate_attachments(
        self,
        raw_attachments: Any,
        caps: Dict[str, Any],
        provider_id: str,
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Validate user-uploaded reference images/videos against model & API restrictions."""
        if not raw_attachments:
            return [], None
        if not isinstance(raw_attachments, list):
            return [], "Reference media attachments must be provided as a list."

        validated: List[Dict[str, Any]] = []
        image_count = 0
        video_count = 0
        total_bytes = 0

        for idx, item in enumerate(raw_attachments, start=1):
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "image").strip().lower()
            if kind not in ("image", "video"):
                return [], f"Attachment #{idx} has unsupported media type '{kind}'."

            filename = str(item.get("filename") or f"reference_{kind}_{idx}").strip()
            mime_type = str(item.get("mime_type") or "").strip().lower()
            data_b64 = str(item.get("data_base64") or "").strip()
            if "," in data_b64 and data_b64.lower().startswith("data:"):
                data_b64 = data_b64.split(",", 1)[1].strip()
            if not data_b64:
                return [], f"Attachment '{filename}' is empty."

            approx_bytes = (len(data_b64) * 3) // 4
            total_bytes += approx_bytes

            if kind == "image":
                if not caps.get("supports_image"):
                    return [], (
                        f"Selected model '{caps.get('model') or 'current'}' does not support image analysis. "
                        "Choose an [Image]-flagged model in Settings or remove attached images."
                    )
                if mime_type and mime_type not in ALLOWED_IMAGE_MIME_TYPES:
                    return [], f"Image '{filename}' has unsupported MIME type '{mime_type}'."
                image_count += 1
                max_images = int(caps.get("max_images") or 0)
                if max_images and image_count > max_images:
                    return [], (
                        f"Too many reference images ({image_count}). "
                        f"Model/API limit: {caps.get('image_limit_note') or f'up to {max_images} images'}."
                    )
                max_mb = float(caps.get("max_image_mb") or 10.0)
                if approx_bytes > int(max_mb * 1024 * 1024):
                    return [], f"Image '{filename}' exceeds the {max_mb:g} MB per-image API limit."
            else:
                if not caps.get("supports_video"):
                    return [], (
                        f"Selected model '{caps.get('model') or 'current'}' does not support video analysis. "
                        "Choose a [Video]-flagged model in Settings or remove attached videos."
                    )
                if mime_type and mime_type not in ALLOWED_VIDEO_MIME_TYPES:
                    return [], f"Video '{filename}' has unsupported MIME type '{mime_type}'."
                video_count += 1
                max_videos = int(caps.get("max_videos") or 0)
                if max_videos and video_count > max_videos:
                    return [], (
                        f"Too many reference videos ({video_count}). "
                        f"Model/API limit: {caps.get('video_limit_note') or f'up to {max_videos} video'}."
                    )
                max_mb = float(caps.get("max_video_mb") or 15.0)
                if approx_bytes > int(max_mb * 1024 * 1024):
                    return [], f"Video '{filename}' exceeds the {max_mb:g} MB inline video API limit."

            validated.append(
                {
                    "kind": kind,
                    "filename": filename[:120],
                    "mime_type": mime_type or ("image/png" if kind == "image" else "video/mp4"),
                    "data_base64": data_b64,
                    "context": str(item.get("context") or "").strip()[:2000],
                }
            )

        # Enforce total inline payload cap (Gemini enforces 20 MB total inline request size).
        total_cap_mb = 20.0 if provider_id == "google_gemini" else 50.0
        if total_bytes > int(total_cap_mb * 1024 * 1024):
            return [], (
                f"Combined reference media size exceeds the {total_cap_mb:g} MB inline request cap "
                f"for this provider. Remove or compress files before sending."
            )

        return validated, None

    def _start_ai_turn(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Collect optional CAD context on the main thread, then dispatch the HTTP call in a worker."""
        prompt = str(payload.get("prompt", "")).strip()
        if not prompt:
            return {"ok": False, "error": "Enter a message before sending."}

        cfg = self.config_store.load_config()
        provider_id = str(payload.get("provider_id") or cfg.get("active_provider") or "openai_compatible")
        provider = self._providers.get(provider_id)
        if provider is None:
            return {"ok": False, "error": f"AI provider '{provider_id}' is not loaded."}

        review_only = bool(payload.get("review_only", False))
        include_summary = bool(payload.get("include_summary", False))
        attach_screenshot = bool(payload.get("attach_screenshot", False))

        provider_cfg = self.config_store.get_provider_config(provider_id)
        active_model = str(provider_cfg.get("model") or provider_cfg.get("deployment") or provider.default_model_name())
        caps = self._resolve_active_model_capabilities(provider_id=provider_id, model_id=active_model)

        validated_attachments, att_err = self._validate_attachments(
            payload.get("attachments"),
            caps=caps,
            provider_id=provider_id,
        )
        if att_err:
            return {"ok": False, "error": att_err}

        # Read Fusion API state here on the main thread before spawning the worker thread.
        context: Dict[str, Any] = {
            "review_only": review_only,
            "selection": list(self._captured_selection),
        }
        if include_summary:
            context["model_summary"] = read_model_summary(self._active_design())
        if self._captured_mesh_analysis is not None:
            context["mesh_analysis"] = self._captured_mesh_analysis
        if isinstance(payload.get("extra_context"), dict):
            context.update(payload["extra_context"])

        image_path: Optional[str] = None
        if attach_screenshot:
            if not (getattr(provider, "supports_vision", False) and caps.get("supports_image", False)):
                return {
                    "ok": False,
                    "error": f"Selected model '{active_model}' on '{provider.name}' does not support vision screenshots.",
                }
            shot = capture_viewport_screenshot(self.app)
            if not shot.get("ok"):
                return {
                    "ok": False,
                    "error": shot.get("message", "Could not capture Fusion viewport screenshot."),
                }
            image_path = shot["path"]

        self._append_message("user", prompt)
        # Send only the most recent 12 turns to keep token usage predictable.
        messages_snapshot = list(self._messages[-12:])

        system_prompt = SYSTEM_PROMPT_TEMPLATE
        if review_only:
            system_prompt += (
                "\nREVIEW ONLY MODE IS ACTIVE: Inspect and explain the design only. "
                "Do NOT propose parameter edits or mutating CAD steps (set plan to null)."
            )

        # Keep backward compatibility with custom ~/.parma/providers/ adapters that
        # only define send_turn(..., image_path=None) without an attachments kwarg.
        send_sig = inspect.signature(provider.send_turn)
        accepts_attachments = (
            "attachments" in send_sig.parameters
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in send_sig.parameters.values())
        )

        def _worker() -> Dict[str, Any]:
            try:
                kwargs: Dict[str, Any] = {
                    "messages": messages_snapshot,
                    "context": context,
                    "system_prompt": system_prompt,
                    "config": provider_cfg,
                    "image_path": image_path,
                }
                if accepts_attachments:
                    kwargs["attachments"] = validated_attachments or None
                res = provider.send_turn(**kwargs)
                res["review_only"] = review_only
                return res
            finally:
                # Always remove temporary viewport screenshots after the AI request completes.
                if image_path and os.path.exists(image_path):
                    try:
                        os.remove(image_path)
                    except OSError:
                        pass

        self.bridge.run_in_background("ai_turn", _worker, result_event_type="ai_reply")
        return {"ok": True, "queued": True, "message": "Sent request to AI provider..."}

    def _start_fetch_models(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch CAD-suitable models for the selected provider in a background thread."""
        cfg = self.config_store.load_config()
        provider_id = str(payload.get("provider_id") or cfg.get("active_provider") or "openai_compatible")
        provider = self._providers.get(provider_id)
        if provider is None:
            return {"ok": False, "error": f"AI provider '{provider_id}' is not loaded."}

        # Merge unsaved Settings dialog edits (skipping masked '****' placeholders)
        # so users can fetch available models immediately after pasting a new key.
        merged_cfg = self.config_store.get_provider_config(provider_id)
        draft = payload.get("draft_config") or {}
        if isinstance(draft, dict):
            for key, val in draft.items():
                if isinstance(val, str):
                    cleaned = val.strip()
                    if not cleaned or cleaned.startswith("****"):
                        continue
                    merged_cfg[key] = cleaned
                elif val is not None:
                    merged_cfg[key] = val

        def _worker() -> Dict[str, Any]:
            result = provider.list_models(merged_cfg)
            result["provider_id"] = provider_id
            return result

        self.bridge.run_in_background("fetch_models", _worker, result_event_type="models_loaded")
        return {"ok": True, "queued": True, "message": f"Fetching CAD-suitable models for {provider.name}..."}

    def _handle_export(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch STL, STEP, or runtime-guarded DXF exports into ~/PARMA_Exports."""
        fmt = str(payload.get("format", "stl")).lower()
        design = self._active_design()
        default_dir = Path.home() / "PARMA_Exports"
        out_path = str(payload.get("output_path") or (default_dir / f"parma_export.{fmt}"))

        if fmt == "stl":
            return export_stl(design, out_path)
        if fmt == "step":
            return export_step(design, out_path)
        if fmt == "dxf":
            sketch_name = str(payload.get("sketch", ""))
            sketch = None
            if design is not None and getattr(design, "rootComponent", None) is not None:
                sketches = design.rootComponent.sketches
                if sketch_name:
                    sketch = sketches.itemByName(sketch_name)
                elif sketches.count > 0:
                    sketch = sketches.item(sketches.count - 1)
            return export_sketch_dxf(design, sketch, out_path)
        return {"ok": False, "error": f"Unsupported export format: '{fmt}'."}
