# PARMA (Parametric AI Review and Modelling Assistant)

PARMA is an open-source, zero-dependency Autodesk Fusion add-in that acts as a practical parametric CAD coworker directly inside a docked Fusion HTML palette.

It is designed around four core principles:

1. **Chatbox-only, local-key architecture:** No MCP server, no background HTTP daemon, and no cloud relay. Your requests go straight from Fusion to your chosen AI API (cloud or local Ollama/LM Studio) using credentials stored strictly on your PC in `~/.parma/config.json`.
2. **Coworker workflow, never a black-box solver:** PARMA never calls `exec()` or `eval()` on AI-generated Python. The AI returns a plain-English explanation plus a strict, schema-validated JSON plan containing named User Parameters and ordered CAD steps. You can inspect every step, edit parameter expressions inline, render a ghost preview, apply one step at a time, apply all steps, or cancel.
3. **Full native Fusion timeline and Undo/Redo:** Every approved step runs through Autodesk Fusion's standard parametric API. Dimensions and extrude distances stay linked to named User Parameters in **Change Parameters**, features are grouped cleanly on the native timeline, and Fusion's native Undo/Redo stack works as expected.
4. **Zero external pip dependencies:** Uses only Python's standard library (`urllib.request`, `json`, `threading`, `importlib`, `zipfile`, `hashlib`, `pathlib`, `unittest`, etc.), avoiding native/compiled package failures on Fusion's embedded Python 3.14 runtime.

---

## Features

- **Docked HTML Palette:** Toggle from **UTILITIES > Add-Ins > PARMA Assistant** (docked to the right side of Fusion). Uses Fusion's `CustomEvent` bridge (`app.registerCustomEvent` / `app.fireCustomEvent`) and background worker threads so outbound AI HTTP calls never freeze Fusion.
- **Proposed Plan Review Card:**
  - Editable table of User Parameters (`name`, `expression`, `unit`, `comment`) before anything touches your model.
  - Numbered list of allowlisted parametric CAD steps (`upsert_parameter`, `create_sketch`, `sketch_rectangle_centred`, `sketch_circle`, `sketch_line_loop`, `add_distance_dimension`, `extrude_profile`, `fillet_edges`, `chamfer_edges`, plus read-only/export helpers).
  - **Preview Ghost:** Renders translucent preview geometry with `TemporaryBRepManager` and `customGraphicsGroups`, and automatically cleans up previews on Apply, Cancel, Add-in stop, Document Save, and Document Close so temporary graphics are never saved into your `.f3d` file.
  - **Run Next Step / Apply All / Cancel:** Inspects `feature.healthState` (`Healthy`, `Warning`, `Error`) and `errorOrWarningMessage` after every step, surfacing warnings inline and pausing **Apply All** on any error.
- **Opt-In Per-Turn Context Controls:**
  - **Send Selection:** Captures `ui.activeSelections` (names, types, and `entityToken` values) for follow-up edits.
  - **Include Model Summary (off by default):** Displays an approximate character/token estimate before sending.
  - **Attach Screenshot (off by default):** Captures the active viewport to a temporary PNG and sends it only when the active provider has `supports_vision = True`.
  - **Review Only Mode:** Instructs the AI to inspect and explain your timeline and parameters while strictly blocking any mutating plan steps in code.
- **Metric CAD Tools & Presets:**
  - Editable metric clearance presets seeded in `~/.parma/presets.json` (machined slip fit, press fit, FDM 3D-printing clearances, ISO 273 metric bolt clearance holes for M3 to M8).
  - **Check Interference** (`analyzeInterference`) and **Mass & Volume** (`physicalProperties`, reporting kg, cm^3, mm^3, and centre of mass in mm).
  - **Save Design Note:** Stores non-sensitive engineering notes directly in the `.f3d` file via `attributes.add`, with a strict guard blocking secret-like keys or API tokens.
  - **Export STL / STEP / DXF:** Uses `ExportManager` (with a runtime `hasattr` check for `createDXFSketchExportOptions`).
  - **Save Approved Plan as Standalone Script:** Exports a ready-to-run local Fusion Python script folder so you can rebuild repeatable parametric parts with zero AI calls.
- **Safe Manual GitHub Releases Updater:** Triggered only when you click **Check for Updates**. Caches release checks for 24 hours, honours GitHub rate-limit headers, refuses mutable branch downloads, verifies SHA-256 digests against the GitHub Releases API, backs up your previous `PARMA/` folder, and never touches `~/.parma/`.

---

## Installation

Download the latest release assets from the GitHub **Releases** page:
- `PARMA-vX.Y.Z.zip` (standard Add-In mode)
- `PARMA-vX.Y.Z-Bundle.zip` (ApplicationPlugins Bundle mode)
- `install.bat` and `Install.ps1` (Windows) or `install.sh` (macOS)

### Windows

Place the downloaded zip and installer files (`install.bat` and `Install.ps1`) in the same folder, then:

- **Standard Add-In mode (default):** Double-click `install.bat`, or run in PowerShell:
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -Mode AddIn
  ```
- **ApplicationPlugins Bundle mode:**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1 -Mode Bundle
  ```

`Install.ps1` automatically calls `Unblock-File` on the downloaded zip and extracted files so Windows SmartScreen `Zone.Identifier` flags do not stop Fusion from keeping the add-in enabled. It backs up any existing `PARMA` folder with a timestamp and never touches `%USERPROFILE%\.parma\`.

After installing:
1. Restart Autodesk Fusion.
2. In Add-In mode, open **Utilities > Add-Ins > Scripts and Add-Ins** (`Shift+S`), switch to the **Add-Ins** tab, select **PARMA**, and click **Run**.

### macOS

Place the downloaded zip and `install.sh` in the same folder, make the script executable, and run it:

- **Standard Add-In mode (default):**
  ```bash
  chmod +x install.sh
  ./install.sh --mode addin
  ```
- **ApplicationPlugins Bundle mode:**
  ```bash
  chmod +x install.sh
  ./install.sh --mode bundle
  ```

After installing:
1. Restart Autodesk Fusion.
2. In Add-In mode, open **Utilities > Add-Ins > Scripts and Add-Ins** (`Shift+S`), select **PARMA**, and click **Run**.

> **macOS Gatekeeper Note:** If you downloaded the archive through a web browser and macOS blocks the script or extracted files from running, open **System Settings > Privacy & Security** and click **Open Anyway** (or run `xattr -dr com.apple.quarantine PARMA-v*.zip install.sh` in Terminal).

---

## Local-Only API Key Safety

PARMA keeps all user data completely outside the add-in folder and git repository:

- `~/.parma/config.json`: Local provider endpoints, model names, and API keys (created with `0o600` permissions on macOS/Linux).
- `~/.parma/presets.json`: Editable metric tolerance and fastener clearance presets.
- `~/.parma/update_cache.json`: 24-hour GitHub Releases check cache.
- `~/.parma/providers/`: Your custom AI provider adapter scripts.

API keys are entered through masked password inputs in the **Settings** dialog, are never echoed back in full to chat transcripts or logs, are never written to Fusion document attributes, and are excluded from git and release zips.

### Built-In AI & LLM Providers

PARMA ships with **21 pure-stdlib adapters** covering all major publicly available cloud and local LLM APIs (zero pip packages required):

| Provider | Adapter ID | Wire Protocol | Vision Screenshots | Default Model |
| :--- | :--- | :--- | :---: | :--- |
| **OpenAI** | `openai` | OpenAI `/v1/chat/completions` | Yes | `gpt-4.1` |
| **Anthropic Claude** | `anthropic` | Native `/v1/messages` (`x-api-key`) | Yes | `claude-sonnet-4-20250514` |
| **Google Gemini** | `google_gemini` | Native `:generateContent` (`x-goog-api-key`) | Yes | `gemini-2.5-pro` |
| **xAI (Grok)** | `xai` | OpenAI-compatible | Yes | `grok-3` |
| **Mistral AI** | `mistral` | OpenAI-compatible | Yes | `mistral-large-latest` |
| **DeepSeek** | `deepseek` | OpenAI-compatible | No | `deepseek-chat` |
| **Cohere** | `cohere` | Native `/v2/chat` | No | `command-a-03-2025` |
| **Azure OpenAI Service** | `azure_openai` | Native deployment URL (`api-key`) | Yes | `gpt-4o` (deployment) |
| **Groq Cloud** | `groq` | OpenAI-compatible | Yes | `llama-3.3-70b-versatile` |
| **OpenRouter** | `openrouter` | OpenAI-compatible (200+ models) | Yes | `anthropic/claude-sonnet-4` |
| **Perplexity** | `perplexity` | OpenAI-compatible | No | `sonar-pro` |
| **Together AI** | `together` | OpenAI-compatible | Yes | `meta-llama/Llama-3.3-70B-Instruct-Turbo` |
| **Fireworks AI** | `fireworks` | OpenAI-compatible | Yes | `accounts/fireworks/models/llama-v3p3-70b-instruct` |
| **Cerebras Inference** | `cerebras` | OpenAI-compatible | No | `llama-3.3-70b` |
| **SambaNova Cloud** | `sambanova` | OpenAI-compatible | No | `Meta-Llama-3.3-70B-Instruct` |
| **Alibaba Qwen (DashScope)** | `qwen_dashscope` | OpenAI-compatible | Yes | `qwen-max` |
| **NVIDIA NIM** | `nvidia_nim` | OpenAI-compatible | No | `meta/llama-3.3-70b-instruct` |
| **Hugging Face Router** | `huggingface` | OpenAI-compatible | No | `Qwen/Qwen2.5-Coder-32B-Instruct` |
| **GitHub Models** | `github_models` | OpenAI-compatible | Yes | `gpt-4o` |
| **Ollama Local (Native)** | `ollama_native` | Native local `/api/chat` (no key needed) | Yes | `qwen2.5-coder:7b` |
| **Custom OpenAI-Compatible** | `openai_compatible` | Any local/self-hosted server (LM Studio, vLLM, llama.cpp, LocalAI) | Yes | `qwen2.5-coder:7b` |

### Quick Setup Examples

- **Local Ollama (free, completely offline):**
  - Provider: `Ollama Local (Native /api/chat)`
  - Endpoint URL: `http://127.0.0.1:11434/api/chat`
  - Model Name: `qwen2.5-coder:7b` (or any model you have pulled in Ollama)
- **Local LM Studio / vLLM / llama.cpp:**
  - Provider: `OpenAI-Compatible / Custom Local (LM Studio, vLLM, llama.cpp)`
  - Endpoint URL: `http://127.0.0.1:1234/v1/chat/completions`
  - API Key: *(leave blank)*
- **Any Cloud API (OpenAI, Anthropic, Google Gemini, xAI, Mistral, DeepSeek, Groq, OpenRouter, etc.):**
  - Pick the provider from the dropdown, open **Settings**, and paste your personal API key (saved strictly locally in `~/.parma/config.json`).
  - PARMA automatically queries your provider's `/models` endpoint in the background (or click **Fetch Suitable Models**) and filters out non-modelling models (image generators like NanoBanana, Imagen, DALL-E, and Flux; video/audio/TTS/transcription models like Veo, Whisper, and Lyria; embeddings; rerankers; and moderation models) so only text/multimodal chat LLMs suitable for parametric CAD appear in the model picker.
  - Click **Save Locally**.

---

## Using Review Only Mode

Tick **Review Only** in the chat composer when you want PARMA to act as a read-only design reviewer:

1. Optionally tick **Include Model Summary** (check the estimated character/token size readout before sending) or click **Send Selection** on faces/bodies of interest.
2. Ask PARMA to review your timeline health, parameter naming, or metric clearances (for example: *"Review my timeline and check whether my mounting holes match ISO 273 M5 clearance"*).
3. Even if an AI model mistakenly includes mutating steps in its JSON output, `PARMA/core/plan_schema.py` blocks all parameter edits and mutating CAD actions whenever Review Only mode is enabled.

---

## Writing Your Own Custom AI Adapter

Anyone can extend PARMA to talk to Gemini, Anthropic Claude, Azure OpenAI, or a custom internal endpoint without modifying PARMA's installed files:

1. Copy [`PARMA/providers/template_provider.py`](PARMA/providers/template_provider.py) into `~/.parma/providers/my_provider.py`.
2. Change `id` (unique lowercase slug) and `name` (label shown in the dropdown).
3. Implement `send_turn(self, messages, context, system_prompt, config, image_path=None)` using only Python's standard library (`urllib.request` and `json`).
4. Return `{"reply": str, "plan": dict | None, "raw_meta": dict}` (use `extract_plan_from_response` from `PARMA.core.plan_schema` to parse the shared JSON plan format).
5. Reopen PARMA or click **Settings**; your adapter appears automatically in the provider dropdown and survives future PARMA updates.

---

## Repository Structure

```text
PARMA/
  PARMA.py                  # Fusion add-in run/stop lifecycle and toolbar command
  PARMA.manifest            # Fusion add-in manifest (version synced with core/version.py)
  core/
    version.py              # Single source of truth for VERSION and REPO_SLUG
    config_store.py         # Local ~/.parma/ config, metric presets, and update cache
    plan_schema.py          # Strict JSON plan validator, action allowlist, safe expression checks
    builder.py              # Parametric CAD actions, parameter linking, health checks, timeline grouping, undo/redo
    context_reader.py       # Model summary, active selection/entityToken, screenshots, interference, mass/volume
    preview.py              # TemporaryBRepManager ghost preview with guaranteed cleanup
    exporter.py             # STL/STEP export, runtime-guarded DXF export, standalone script generator
    notes.py                # Non-sensitive .f3d document notes with secret guard
    bridge.py               # Thread-safe background worker to main-thread CustomEvent bridge
  ui/
    palette.py              # Docked Fusion HTML palette controller (deadlock-safe)
    index.html              # Single-page chatbox, Plan Review Card, parameter table, settings dialog
  providers/
    base.py                 # BaseProvider contract, shared system prompt, built-in + user loader
    openai_compatible.py    # Pure-stdlib OpenAI-compatible / Ollama / LM Studio adapter
    template_provider.py    # Commented contributor stub (<100 lines)
  updater/
    github_updater.py       # Manual GitHub Releases checker, SHA-256 verifier, staged installer
installer/
  install.bat               # Windows launcher (ExecutionPolicy Bypass)
  Install.ps1               # Windows installer (AddIn & Bundle modes + Unblock-File)
  install.sh                # macOS installer (AddIn & Bundle modes)
tests/
  test_plan_schema.py
  test_builder_mocks.py
  test_providers.py
  test_updater.py
  test_package.py
package.py                  # Pure-stdlib zip & SHA256SUMS.txt builder
.github/workflows/
  build-and-release.yml     # Manual workflow_dispatch build + tagged GitHub Releases publisher
```

---

## Development, Testing, and Releases

Run the full unit test suite (requires only Python 3.12+ standard library):

```bash
python3 -m unittest discover -s tests -v
```

Build downloadable zip deliverables locally:

```bash
python3 package.py
```

This verifies `PARMA/core/version.py` matches `PARMA/PARMA.manifest`, runs syntax and unit tests, and outputs:
- `dist/PARMA-v0.1.0.zip`
- `dist/PARMA-v0.1.0-Bundle.zip`
- `dist/SHA256SUMS.txt`
- `dist/installer/`

### GitHub Actions Builds and Releases

- **Manual test build:** In GitHub, go to **Actions > Build and Release PARMA > Run workflow**, optionally supply a test version string (for example `0.1.0-test.1`), and download the ready-to-install zip artifacts.
- **Official tagged release:** Update `VERSION` in `PARMA/core/version.py` and `version` in `PARMA/PARMA.manifest`, commit, and push a matching semver tag:
  ```bash
  git tag v0.1.0
  git push origin v0.1.0
  ```
  GitHub Actions will run all tests, build both zips and `SHA256SUMS.txt`, and publish a GitHub Release automatically.

---

## Licence

MIT License. See [LICENSE](LICENSE).