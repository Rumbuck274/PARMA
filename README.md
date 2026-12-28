<p align="center">
  <img src="PARMA_Logo.png" alt="PARMA — Parametric AI Review and Modelling Assistant" width="220" />
</p>

# PARMA (Parametric AI Review and Modelling Assistant)

PARMA is an open-source, zero-dependency Autodesk Fusion add-in that acts as a practical parametric CAD coworker directly inside a docked Fusion HTML palette.

> **Start Here — Illustrated How-To Guide**
>
> For visual examples, renders, feature-by-feature explanations, and a complete step-by-step **dual cupholder walkthrough**, read **[`PARMA_How_To_Guide.pdf`](PARMA_How_To_Guide.pdf)** (16 pages, included in this repository). This README gives you a full technical and feature overview; the PDF shows you how everything looks and fits together in practice.

---

## Core Principles

PARMA is designed around four core principles:

1. **Chatbox-only, local-key architecture:** No MCP server, no background HTTP daemon, and no cloud relay. Your requests go straight from Fusion to your chosen AI API (cloud or local Ollama / LM Studio) using credentials stored strictly on your PC in `~/.parma/config.json`.
2. **Coworker workflow, never a black-box solver:** PARMA never calls `exec()` or `eval()` on AI-generated Python. The AI returns a plain-English explanation plus a strict, schema-validated JSON plan containing named User Parameters and ordered CAD steps. You can inspect every step, edit parameter expressions inline, render a ghost preview, apply one step at a time, apply all steps, follow along manually in **Guided Mode**, or cancel.
3. **Full native Fusion timeline and Undo/Redo:** Every approved step runs through Autodesk Fusion's standard parametric API. Dimensions and extrude distances stay linked to named User Parameters in **Change Parameters**, features are grouped cleanly on the native timeline, and Fusion's native Undo/Redo stack works as expected.
4. **Zero external pip dependencies:** Uses only Python's standard library (`urllib.request`, `json`, `threading`, `importlib`, `zipfile`, `hashlib`, `struct`, `pathlib`, `unittest`, etc.), avoiding native/compiled package failures on Fusion's embedded Python 3.14 runtime.

---

## Feature Overview

PARMA packs a comprehensive parametric CAD, learning, reverse-engineering, and 3D-printing workflow into a single docked palette (**UTILITIES > Add-Ins > PARMA Assistant**):

- **Docked HTML Palette & Non-Blocking Bridge:** Uses Fusion's `CustomEvent` bridge (`app.registerCustomEvent` / `app.fireCustomEvent`) and background worker threads so outbound AI HTTP calls, model lookups, and update checks never freeze Fusion.
- **Proposed Plan Review Card:** Inspect the plan summary, edit User Parameter expressions inline (`name`, `expression`, `unit`, `comment`), view step teaching notes and Fusion menu hints, **Preview Ghost** geometry, **Run Next Step**, **Apply All**, **Check My Model**, or **Cancel**.
- **42 Allowlisted Parametric CAD Actions:** Full support for User Parameters, Sub-Components, all **8 Autodesk Fusion construction planes**, rich **2D & 3D sketching** (`rectangle`, `circle`, `2D/3D open & closed line loop`, `2D/3D fit-point spline`, `2D/3D point`, `slot`, `polygon`, `arc`, `text`, `project geometry`, `include 3D geometry`, `distance dimension`), 3D solid modelling (`extrude`, `revolve`, `shell`, full `loft` with guide rails, centrelines, end conditions, point lofts & closed/surface lofts, `sweep`, `hole`, `mirror`, `circular/rectangular patterns`, `split body`, `fillet`, `chamfer`), plus read-only inspection and export helpers.
- **Guided "Build It Yourself" Mode & Check My Model:** Displays the exact Fusion toolbar path and plain-English teaching note under every step so you can build the model yourself and click **Check My Model** for live timeline feedback and coaching.
- **Split to 3D Printer (Feature-Aligned):** Assesses your active model (or analysed mesh) against **10 curated 3D printer profiles + Custom Bed** and **6 filament/resin material profiles**, recommending sensible feature-aligned splits, material-tuned click-together joinery, and automatic mating face labels (`A1 ↔ A1`, `A2 ↔ A2`, etc.).
- **Mesh to Solid (STL / OBJ Reverse-Engineering):** Pure-stdlib Binary STL, ASCII STL, and Wavefront OBJ analyser (also supports an imported Fusion `MeshBody`). Extracts metric bounding box, volume, surface area, watertightness, dominant planar levels, cylindrical holes/bosses, and Z cross-section slices so the AI can rebuild meshes into native parametric solids.
- **Reference Images & Video Analysis (Multimodal Models):** Automatically flags image-capable (`[Image]`) and video-capable (`[Video]`) models when fetching models in Settings. When an image- or video-capable model is selected, optionally attach reference photos, sketches, technical drawings, or a short video clip—each with its own **Context** box so you can tell the AI why the file is there, what it shows, and how it is relevant (with automatic API count/size enforcement and a clear high-token-usage warning for video).
- **One-Click DFM / 3D-Printability Check:** Read-only engineering audit checking thin walls, stress concentrations, missing fillets/chamfers, overhangs/bridging/orientation/clearances, ISO 273 fastener sizes, unlinked dimensions, and timeline health.
- **Opt-In Per-Turn Context Controls:** **Send Selection** (`entityToken`), **Include Model Summary** (off by default, with live char/token estimate), **Attach Screenshot** (off by default, vision-capable models only), and **Review Only Mode** (strictly blocks mutating steps in code).
- **Metric CAD Tools, Presets & Exports:** Editable metric clearance presets (`~/.parma/presets.json`), **Check Interference**, **Mass & Volume**, **Save Design Note** (with secret guard), **Export STL / STEP / DXF**, **Save Standalone Script**, and **Undo / Redo**.
- **21 Built-In AI & LLM Providers + Auto Model Filtering:** Pure-stdlib adapters for major cloud and local APIs, with automatic `/models` discovery that flags `[Image]` and `[Video]` models while filtering out image/video/audio generators, embeddings, rerankers, and moderation models.
- **Safe Manual GitHub Releases Updater:** Manual-only update checks with 24-hour caching, rate-limit handling, SHA-256 verification against the GitHub Releases API, automatic backup of the previous `PARMA/` folder, and zero changes to `~/.parma/`.

> Read **[`PARMA_How_To_Guide.pdf`](PARMA_How_To_Guide.pdf)** for illustrated walkthroughs and renders showing these features in action.

---

## Detailed Feature Breakdown

### 1. Proposed Plan Review Card & Ghost Preview

Whenever the AI proposes CAD changes, nothing touches your model until you approve it:

- **Editable User Parameters Table:** Modify `name`, `expression`, `unit`, or `comment` directly in the table before applying. Edits are re-validated immediately by `PARMA/core/plan_schema.py` against safe identifier and expression rules.
- **Ordered Parametric Steps:** Each step displays its action name, plain-English **teaching note** (`explanation`), and—when **Guided Mode** is enabled—the exact Autodesk Fusion menu/toolbar path (`fusion_menu`).
- **Preview Ghost:** Renders translucent preview geometry with `TemporaryBRepManager` and `customGraphicsGroups`, and automatically cleans up previews on Apply, Cancel, Add-in stop, Document Save, and Document Close so temporary graphics are never saved into your `.f3d` file.
- **Run Next Step / Apply All / Cancel:** Inspects `feature.healthState` (`Healthy`, `Warning`, `Error`) and `errorOrWarningMessage` after every step, surfacing warnings inline and pausing **Apply All** on any error.
- **Timeline Grouping & Native History:** Completed features are grouped cleanly on the Fusion timeline, and `Capture Design History` is checked safely without ever flipping `design.designType` programmatically.

### 2. Guided "Build It Yourself" Mode & Check My Model

Ideal for learning Autodesk Fusion while working alongside AI:

1. Tick **Guided Mode** in the chat composer.
2. Every proposed step now shows its exact Fusion toolbar path (for example, `Solid → Create → Extrude (E)` or `Sketch → Create → Slot → Center to Center Slot`) alongside its teaching explanation.
3. Build the step manually inside Fusion yourself.
4. Click **Check My Model** on the Plan Review Card. PARMA inspects your live Fusion `model_summary` (parameters, timeline features, sketches, bodies, and feature warnings/errors) in strict read-only mode, verifies whether your manual work matches the staged plan, and coaches you on the exact next step.

### 3. Complete Allowlisted Parametric CAD Actions (42 Actions)

PARMA enforces a strict JSON schema allowlist in [`PARMA/core/plan_schema.py`](PARMA/core/plan_schema.py) — **35 mutating CAD actions** (blocked in Review Only mode) and **7 non-mutating inspection/export helpers** (always permitted):

#### Parameters & Components
| Action | Guided Mode Fusion Menu Path | Description |
| :--- | :--- | :--- |
| `upsert_parameter` | `Modify → Change Parameters (fx)` | Create or update a named User Parameter with safe expression checks. |
| `create_component` | `Assemble → New Component` | Create a new sub-component to keep multi-part assemblies organised. |

#### All 8 Fusion Construction Planes
| Action | Guided Mode Fusion Menu Path | Description |
| :--- | :--- | :--- |
| `create_offset_plane` | `Construct → Offset Plane` | Plane offset parametrically from an origin plane, face, or construction plane. |
| `create_plane_at_angle` | `Construct → Plane at Angle` | Plane rotated by an angle around a linear edge or axis. |
| `create_tangent_plane` | `Construct → Tangent Plane` | Plane tangent to a cylindrical/curved face at a specified angle. |
| `create_midplane` | `Construct → Midplane` | Plane centred between two planar faces or planes. |
| `create_plane_through_two_edges` | `Construct → Plane Through Two Edges` | Plane defined by two coplanar/intersecting linear edges. |
| `create_plane_through_three_points` | `Construct → Plane Through Three Points` | Plane passing through three vertex/point entities. |
| `create_tangent_plane_at_point` | `Construct → Tangent Plane at Point` | Plane tangent to a face at a specific vertex/point. |
| `create_plane_along_path` | `Construct → Plane Along Path` | Plane positioned parametrically along a sketch curve or edge path. |

#### 2D & 3D Sketching & Projection
| Action | Guided Mode Fusion Menu Path | Description |
| :--- | :--- | :--- |
| `create_sketch` | `Create → Create Sketch` | Create a named 2D or 3D sketch (`is_3d: true`) on an origin plane, face, or construction plane. |
| `sketch_rectangle_centred` | `Sketch → Create → Rectangle → Center Rectangle` | Draw a parametric centred rectangle. |
| `sketch_circle` | `Sketch → Create → Circle → Center Diameter Circle (C)` | Draw a parametric centre-diameter circle. |
| `sketch_line_loop` | `Sketch → Create → Line (L)` | Draw a closed or open (`closed: false`) 2D `[x, y]` or 3D `[x, y, z]` multi-point polyline. |
| `sketch_spline` | `Sketch → Create → Spline → Fit Point Spline` | Draw a smooth open or closed 2D `[x, y]` or 3D `[x, y, z]` fit-point spline for loft guide rails, centrelines, and organic curves. |
| `sketch_point` | `Sketch → Create → Point` | Add a 2D or 3D `SketchPoint` (`x_mm`, `y_mm`, optional `z_mm`) for point-loft apexes and 3D references. |
| `sketch_slot` | `Sketch → Create → Slot → Center to Center Slot` | Draw a parametric centre-to-centre slot. |
| `sketch_polygon` | `Sketch → Create → Polygon → Circumscribed Polygon` | Draw a regular polygon with configurable side count and diameter. |
| `sketch_arc` | `Sketch → Create → Arc → Center Point Arc` | Draw a centre-point arc by start point and sweep angle. |
| `sketch_text` | `Sketch → Create → Text` | Add sketch text (used for labels, part markings, and A1/A2 split labels). |
| `project_geometry` | `Sketch → Create → Project / Include → Project (P)` | Project existing edges/faces onto the sketch plane using `entityToken` references. |
| `include_3d_geometry` | `Sketch → Create → Project / Include → Include 3D Geometry` | Include 3D edges, vertices, or sketch curves directly into a 3D sketch without flattening. |
| `add_distance_dimension` | `Sketch → Create → Sketch Dimension (D)` | Apply a parameter-linked sketch dimension. |

#### 3D Solid Modelling, Patterns & Modification
| Action | Guided Mode Fusion Menu Path | Description |
| :--- | :--- | :--- |
| `extrude_profile` | `Solid → Create → Extrude (E)` | Extrude (join, cut, intersect, new body, symmetric) linked to parameters. |
| `revolve_profile` | `Solid → Create → Revolve` | Revolve a sketch profile around an axis by a parametric angle. |
| `shell_body` | `Solid → Modify → Shell` | Hollow out a solid body with parametric wall thickness. |
| `loft_profiles` | `Solid → Create → Loft` | Full parametric loft across profiles or 2D/3D apex points with **guide rails** (`guide_rails`) or **centreline** (`centreline`/`centerline`), **start/end continuity conditions** (`free`, `direction`, `tangent`, `curvature`, `sharp`, `point_tangent` with parametric weights & angles), closed loops (`is_closed`), surface lofts (`is_solid: false`), and tangent edge merging (`is_tangent_edges_merged`). |
| `sweep_profile` | `Solid → Create → Sweep` | Sweep a profile sketch along a guide path sketch. |
| `create_hole` | `Solid → Create → Hole (H)` | Create parametric holes with diameter and depth linked to parameters. |
| `mirror_features` | `Solid → Create → Mirror` | Mirror features or bodies across a plane. |
| `pattern_circular` | `Solid → Create → Pattern → Circular Pattern` | Repeat features around an axis by parametric quantity. |
| `pattern_rectangular` | `Solid → Create → Pattern → Rectangular Pattern` | Repeat features along one or two directions with parametric spacing. |
| `split_body` | `Solid → Modify → Split Body` | Split a solid body using a construction plane or planar face. |
| `fillet_edges` | `Solid → Modify → Fillet (F)` | Apply parametric edge fillets. |
| `chamfer_edges` | `Solid → Modify → Chamfer` | Apply parametric edge chamfers. |

#### Read-Only Inspection & Export Helpers (Always Allowed)
| Action | Guided Mode Fusion Menu Path | Description |
| :--- | :--- | :--- |
| `read_model_summary` | `Inspect → Browser & Timeline` | Inspect parameters, timeline features, sketches, and bodies. |
| `check_interference` | `Inspect → Interference` | Detect colliding solid bodies and report overlap volume (`mm^3`). |
| `get_physical_properties` | `Browser → Right-click Body → Properties` | Report mass (`kg`), volume (`cm^3` / `mm^3`), and centre of mass (`mm`). |
| `analyze_mesh_file` | `Mesh → Insert Mesh / Inspect` | Analyse an external `.stl` or `.obj` mesh file in metric units. |
| `export_stl` | `File → Export → STL / Save As Mesh` | Export solid bodies to STL. |
| `export_step` | `File → Export → STEP` | Export solid bodies to STEP. |
| `export_sketch_dxf` | `Browser → Right-click Sketch → Save As DXF` | Export a sketch to DXF (runtime-guarded with `hasattr` check). |

### 4. Split to 3D Printer (Feature-Aligned)

Click **Split to Printer** in the toolbar to split oversized parts sensibly along feature lines—not blind bounding-box cuts. PARMA measures every solid `BRepBody` in your active design (converting Fusion's internal centimetres to millimetres) or falls back to an analysed external mesh, checks 90° XY rotations before recommending splits, and builds a detailed engineering prompt for the AI.

**Curated 3D Printer Profiles:**

| Printer Profile | Build Volume (X × Y × Z mm) | Type |
| :--- | :---: | :---: |
| **Bambu Lab A1 Mini** | 180 × 180 × 180 | FDM |
| **Bambu Lab X1C / P1S / A1** *(default)* | 256 × 256 × 256 | FDM |
| **Prusa MK4 / MK4S** | 250 × 210 × 220 | FDM |
| **Prusa MINI+** | 180 × 180 × 180 | FDM |
| **Prusa XL** | 360 × 360 × 360 | FDM |
| **Creality Ender-3 / K1** | 220 × 220 × 250 | FDM |
| **Voron 2.4 (300 mm)** | 300 × 300 × 280 | FDM |
| **Voron 2.4 (350 mm)** | 350 × 350 × 330 | FDM |
| **Elegoo Neptune 4 Plus** | 320 × 320 × 385 | FDM |
| **Resin MSLA (e.g. Saturn 4 / M5s)** | 218 × 122 × 220 | Resin |
| **Custom Printer Bed** | Configurable (X × Y × Z mm) | FDM |

**Filament & Resin Material Profiles (auto-tunes clearances and joinery guidance):**

| Material | Joint Clearance | Min Tab Thickness | Min Wall | Shrinkage | Recommended Joinery |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **PLA** | `0.20 mm` | `2.4 mm` | `1.6 mm` | `0.2%` | Interlocking slots & tabs, dovetails, or alignment pins + CA superglue |
| **PETG** | `0.25 mm` | `2.4 mm` | `1.6 mm` | `0.3%` | Snap-fit tabs & slots, stepped lap joints, or alignment pins + epoxy |
| **ABS / ASA** | `0.25 mm` | `2.6 mm` | `2.0 mm` | `0.6%` | Stepped lap joints, dovetails, or alignment pins (supports acetone/slurry welding) |
| **TPU (Flexible)** | `0.35 mm` | `3.5 mm` | `2.4 mm` | `0.3%` | Wide interlocking dovetails or bolted flanges (avoid rigid snap tabs) |
| **Nylon / PA-CF** | `0.25 mm` | `2.8 mm` | `2.0 mm` | `0.8%` | Bolted flanges (ISO M3/M4/M5), heat-set inserts, or thick stepped lap joints |
| **Resin (SLA / MSLA)** | `0.15 mm` | `2.5 mm` | `2.0 mm` | `0.4%` | Precision alignment pins/sockets + keyed stepped seams |

**Joinery Style Options:**
- `Auto` (AI chooses the best option per seam & material)
- `Tabs & Slots` (click-together)
- `Interlocking Dovetail`
- `Alignment Pins & Sockets`
- `Stepped Lap Seam` (high glue area)
- `Bolted Flange` (ISO M3 / M4 / M5)

**Mating Face Labels:** Enabled by default. Where geometry allows (preferring interior/hidden mating faces near the seam), PARMA asks the AI to use `sketch_text` + a shallow `0.4 mm` cut extrude to engrave matching labels (`A1 ↔ A1`, `A2 ↔ A2`, ...) so assembly is unmistakable.

### 5. Mesh to Solid (STL / OBJ Reverse-Engineering)

Click **Mesh to Solid** in the toolbar to analyse an external `.stl` (Binary or ASCII) or Wavefront `.obj` file—or an imported `MeshBody` already open in your Fusion design—using PARMA's pure-stdlib [`mesh_analyzer.py`](PARMA/core/mesh_analyzer.py) module:

- **Unit Selection:** Choose `mm`, `cm`, `in`, or `m` (since STL files do not store units).
- **Safety Cap:** Parses up to `250,000` triangles so extremely dense sculpts do not stall Fusion.
- **Extracted Engineering Data:** Metric bounding box, volume, surface area, watertightness / manifold edge check, dominant planar levels, cylindrical holes and bosses, and Z cross-section slices.
- **Three Workflow Modes:**
  - **Use Active Fusion Mesh:** Analyses the first `MeshBody` in the open Fusion design and sends it to the AI for rebuilding.
  - **Analyse Only:** Attaches the geometric summary to your next AI prompt without triggering a rebuild immediately.
  - **Analyse & Rebuild as Solid:** Analyses the mesh and immediately asks the AI for a clean, native parametric rebuild plan (with optional custom instructions, e.g., *"Clean up mounting holes to ISO M5 clearance (5.5 mm) and add 2 mm corner fillets"*).

### 6. One-Click DFM / 3D-Printability Check

Click **DFM / Print Check** in the toolbar for a quick, strictly read-only engineering review covering:
1. Thin walls, stress concentrations, and missing fillets/chamfers.
2. FDM / Resin overhangs, bridging, bed orientation, and print clearances.
3. Metric fastener hole sizes (ISO 273) and parametric cleanliness (unlinked dimensions or timeline warnings).

### 7. Opt-In Per-Turn Context Controls, Reference Images & Video Analysis, and Review Only Mode

Nothing in your Fusion document is sent to an AI provider unless you opt in:

- **Send Selection:** Captures `ui.activeSelections` (names, types, and `entityToken` values) for targeted follow-up edits.
- **Include Model Summary (off by default):** Displays an approximate character/token estimate before sending.
- **Attach Screenshot (off by default):** Captures the active viewport to a temporary PNG, sends it only when the selected model supports image analysis, and deletes the temp file immediately after the request completes.
- **Reference Images & Video Analysis (Optional):**
  - **Automatic Model Flagging:** When you click **Fetch Suitable Models** in **Settings** (or open Settings with a saved key), PARMA tags multimodal CAD models with **`[Image]`** or **`[Image, Video]`** and displays the exact model/API limits below the model picker.
  - **Optional Reference Image Uploads:** Whenever your selected model supports image analysis, a **+ Reference Images** button appears in the chat composer. You do not have to upload anything, or you can attach photos of physical parts, caliper measurements, hand-drawn sketches, or engineering drawings (PNG, JPEG, WebP, GIF).
  - **Per-Item Context Box:** Every uploaded image (and video) displays a dedicated **Context** text box right next to its thumbnail so you can explain to the AI *why it is there, what it shows, and how it is relevant* (for example: *"Side profile of existing bracket — match the 25 mm flange offset and M5 holes"*). PARMA pairs each context note directly with its corresponding image/video in the API request.
  - **Optional Reference Video Uploads & High Token Warning:** When a video-capable model is selected (such as Google Gemini 2.5 Pro/Flash, Qwen VL/Omni, or video-capable OpenRouter models), a **+ Reference Video** button also appears alongside a prominent **High Token Usage Warning**.
    > **Warning — Video Token Usage:** Video analysis consumes a **massive amount of tokens** (often 10,000–100,000+ tokens depending on clip length and resolution). Keep clips short (5–20 seconds), trim to the relevant mechanism/clearance, and prefer still reference images wherever possible.
  - **Provider & API Upload Limits (enforced automatically):**
    - **Google Gemini:** Up to 10 images (<=10 MB each) and 1 short video (<=15 MB inline; 20 MB combined inline request cap).
    - **Anthropic Claude:** Up to 20 images (<=5 MB each; image-only).
    - **OpenAI / Azure OpenAI / GitHub Models:** Up to 10 images (<=20 MB each; image-only).
    - **xAI Grok / Alibaba Qwen VL / OpenRouter:** Up to 10 images (<=10 MB each; Qwen VL/Omni and Gemini via OpenRouter also support 1 short video <=15 MB).
    - **Mistral AI:** Up to 8 images (<=10 MB each; image-only).
    - **Groq Cloud (Llama 4 / Llama 3.2 Vision):** Up to 5 images (<=4 MB each; image-only).
    - **Ollama Local / Custom OpenAI-Compatible / Together / Fireworks:** Up to 5 images (<=10 MB each) when a vision model (e.g. `qwen2.5vl`, `llama3.2-vision`, `llava`, `gemma3`) is selected.
- **Review Only Mode:** Instructs the AI to inspect and explain your timeline and parameters while `PARMA/core/plan_schema.py` strictly blocks all parameter edits and mutating CAD actions in code.

### 8. Metric CAD Tools, Tolerance Presets, Design Notes & Exports

- **Editable Metric Clearance Presets (`~/.parma/presets.json`):** Seeded with practical engineering defaults:
  - `slip_fit_clearance` (`0.15 mm`) — standard machined slip-fit radial clearance
  - `press_fit_interference` (`-0.03 mm`) — light press-fit interference allowance
  - `fdm_moving_clearance` (`0.30 mm`) — typical FDM clearance for sliding/rotating parts
  - `fdm_snug_fit_clearance` (`0.15 mm`) — snug friction-fit clearance for calibrated FDM printers
  - ISO 273 medium bolt clearance holes: `m3_clearance_hole` (`3.4 mm`), `m4_clearance_hole` (`4.5 mm`), `m5_clearance_hole` (`5.5 mm`), `m6_clearance_hole` (`6.6 mm`), `m8_clearance_hole` (`9.0 mm`)
- **Check Interference:** Runs `analyzeInterference` and reports overlapping body pairs and volumes (`mm^3`).
- **Mass & Volume:** Reads `physicalProperties`, reporting mass (`kg`), volume (`cm^3` and `mm^3`), and centre of mass (`mm`).
- **Save Design Note:** Stores non-sensitive engineering notes directly inside the `.f3d` file via `attributes.add`, with a strict guard blocking secret-like keys or API tokens.
- **Export STL / STEP / DXF:** Uses Fusion's `ExportManager` (writing to `~/PARMA_Exports` by default, with a runtime `hasattr` guard for `createDXFSketchExportOptions`).
- **Save Standalone Script:** Exports your staged or most recently approved plan as a ready-to-run local Fusion Python script folder (`~/PARMA_Scripts`) so you can rebuild repeatable parametric parts with zero AI calls.
- **Undo / Redo:** Toolbar shortcuts wired to native Fusion Undo/Redo.

### 9. Safe Manual GitHub Releases Updater

Triggered only when you click **Check for Updates**:
- Caches release checks for 24 hours in `~/.parma/update_cache.json`.
- Honours GitHub API rate-limit headers.
- Refuses mutable branch downloads.
- Verifies SHA-256 digests against the GitHub Releases API before installing.
- Backs up your previous `PARMA/` folder and never touches `~/.parma/`.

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

API keys are entered through masked password inputs in the **Settings** dialog, are never echoed back in full to chat transcripts or logs (only the last 4 characters are shown as `****abcd`), are never written to Fusion document attributes, and are excluded from git and release zips.

### Built-In AI & LLM Providers

PARMA ships with **21 pure-stdlib adapters** covering major publicly available cloud and local LLM APIs (zero pip packages required):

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

## Writing Your Own Custom AI Adapter

Anyone can extend PARMA to talk to a custom internal endpoint or new LLM provider without modifying PARMA's installed files:

1. Copy [`PARMA/providers/template_provider.py`](PARMA/providers/template_provider.py) into `~/.parma/providers/my_provider.py`.
2. Change `id` (unique lowercase slug) and `name` (label shown in the dropdown).
3. Implement `send_turn(self, messages, context, system_prompt, config, image_path=None)` using only Python's standard library (`urllib.request` and `json`).
4. Return `{"reply": str, "plan": dict | None, "raw_meta": dict}` (use `extract_plan_from_response` from `PARMA.core.plan_schema` to parse the shared JSON plan format).
5. Reopen PARMA or click **Settings**; your adapter appears automatically in the provider dropdown and survives future PARMA updates.

---

## Repository Structure

```text
PARMA_How_To_Guide.pdf      # Illustrated 16-page how-to guide with renders & dual cupholder walkthrough
PARMA_Logo.png              # Project logo
PARMA/
  PARMA.py                  # Fusion add-in run/stop lifecycle and toolbar command
  PARMA.manifest            # Fusion add-in manifest (version synced with core/version.py)
  core/
    version.py              # Single source of truth for VERSION and REPO_SLUG
    config_store.py         # Local ~/.parma/ config, metric presets, and update cache
    plan_schema.py          # Strict JSON plan validator, 42-action allowlist, menu hints, safe expression checks
    builder.py              # Parametric CAD actions, 2D/3D sketching, all 8 planes, full loft, patterns, holes, health checks
    context_reader.py       # Model summary, active selection/entityToken, screenshots, interference, mass/volume
    mesh_analyzer.py        # Pure-stdlib Binary/ASCII STL & Wavefront OBJ analyser for Mesh-to-Solid rebuilds
    printer_splitter.py     # Printer bed & material profiles, feature-aligned split brief, joinery & A1/A2 labels
    preview.py              # TemporaryBRepManager ghost preview with guaranteed cleanup
    exporter.py             # STL/STEP export, runtime-guarded DXF export, standalone script generator
    notes.py                # Non-sensitive .f3d document notes with secret guard
    bridge.py               # Thread-safe background worker to main-thread CustomEvent bridge
  ui/
    palette.py              # Docked Fusion HTML palette controller (deadlock-safe)
    index.html              # Single-page chatbox, welcome guide, Plan Review Card, Mesh/Split/Settings dialogs
  providers/
    base.py                 # BaseProvider contract, shared system prompt, model filtering, built-in + user loader
    openai_compatible.py    # Pure-stdlib OpenAI-compatible / LM Studio / vLLM adapter
    anthropic_provider.py   # Native Anthropic Claude /v1/messages adapter
    azure_openai_provider.py# Native Azure OpenAI deployment adapter
    gemini_provider.py      # Native Google Gemini :generateContent adapter
    cohere_provider.py      # Native Cohere /v2/chat adapter
    ollama_provider.py      # Native Ollama local /api/chat adapter
    cloud_providers.py      # Pre-configured OpenAI-compatible cloud provider adapters
    template_provider.py    # Commented contributor stub
  updater/
    github_updater.py       # Manual GitHub Releases checker, SHA-256 verifier, staged installer
installer/
  install.bat               # Windows launcher (ExecutionPolicy Bypass)
  Install.ps1               # Windows installer (AddIn & Bundle modes + Unblock-File)
  install.sh                # macOS installer (AddIn & Bundle modes)
tests/
  test_plan_schema.py
  test_builder_mocks.py
  test_mesh_and_planes.py
  test_advanced_cad_and_printer_split.py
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

## Documentation

- **Full Illustrated Guide:** [`PARMA_How_To_Guide.pdf`](PARMA_How_To_Guide.pdf) — detailed walkthroughs, renders, feature guides, and a step-by-step dual cupholder example.

---

## Licence

MIT License. See [LICENSE](LICENSE).