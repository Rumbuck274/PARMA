#!/usr/bin/env bash
set -euo pipefail

# PARMA Installer for Autodesk Fusion (macOS)
# Supports:
#   --mode addin   (default) Installs PARMA/ into Fusion's API/AddIns directory.
#   --mode bundle            Installs PARMA.bundle/ into Autodesk/ApplicationPlugins.
#   --zip <path>             Optional explicit path to a PARMA release zip.

MODE="addin"
ZIP_PATH=""
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Parse CLI flags cleanly and guard against missing option values.
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode)
      if [[ $# -lt 2 ]]; then
        echo "Option --mode requires a value ('addin' or 'bundle')." >&2
        exit 1
      fi
      MODE="$(echo "$2" | tr '[:upper:]' '[:lower:]')"
      shift 2
      ;;
    --zip)
      if [[ $# -lt 2 ]]; then
        echo "Option --zip requires a file path." >&2
        exit 1
      fi
      ZIP_PATH="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: ./install.sh [--mode addin|bundle] [--zip path/to/PARMA-vX.Y.Z.zip]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "$MODE" != "addin" && "$MODE" != "bundle" ]]; then
  echo "Invalid --mode '$MODE'. Expected 'addin' or 'bundle'." >&2
  exit 1
fi

find_zip() {
  if [[ -n "$ZIP_PATH" && -f "$ZIP_PATH" ]]; then
    echo "$ZIP_PATH"
    return 0
  fi

  local parent_dir
  parent_dir="$(dirname "$SCRIPT_DIR")"
  local search_dirs=("$SCRIPT_DIR" "$parent_dir" "$parent_dir/dist")

  for dir in "${search_dirs[@]}"; do
    [[ -d "$dir" ]] || continue
    if [[ "$MODE" == "bundle" ]]; then
      for candidate in "$dir"/PARMA-v*-Bundle.zip; do
        if [[ -f "$candidate" ]]; then
          echo "$candidate"
          return 0
        fi
      done
    else
      for candidate in "$dir"/PARMA-v*.zip; do
        if [[ -f "$candidate" && "$candidate" != *-Bundle.zip ]]; then
          echo "$candidate"
          return 0
        fi
      done
    fi
  done

  return 1
}

RESOLVED_ZIP="$(find_zip)" || {
  echo "Could not find a PARMA zip archive for mode '$MODE'. Pass --zip <path>." >&2
  exit 1
}

echo "PARMA Installer for Autodesk Fusion (macOS) - Mode: $MODE"
echo "Note: Your local settings in ~/.parma will never be modified."
echo "Using archive: $RESOLVED_ZIP"

# Extract into a private temporary staging folder and clean it up automatically on exit.
STAGING_DIR="$(mktemp -d "${TMPDIR:-/tmp}/parma_install.XXXXXX")"
cleanup() {
  rm -rf "$STAGING_DIR"
}
trap cleanup EXIT

unzip -q "$RESOLVED_ZIP" -d "$STAGING_DIR"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
APP_SUPPORT="$HOME/Library/Application Support/Autodesk"

if [[ "$MODE" == "bundle" ]]; then
  SRC_FOLDER="$STAGING_DIR/PARMA.bundle"
  if [[ ! -f "$SRC_FOLDER/PackageContents.xml" ]]; then
    echo "Archive does not contain a valid PARMA.bundle/PackageContents.xml." >&2
    exit 1
  fi
  DEST_BASE="$APP_SUPPORT/ApplicationPlugins"
  mkdir -p "$DEST_BASE"
  DEST_TARGET="$DEST_BASE/PARMA.bundle"
else
  SRC_FOLDER="$STAGING_DIR/PARMA"
  if [[ ! -f "$SRC_FOLDER/PARMA.py" ]]; then
    echo "Archive does not contain a valid PARMA/PARMA.py entry point." >&2
    exit 1
  fi
  # Prefer the modern "Autodesk Fusion" directory; fall back to legacy "Autodesk Fusion 360".
  MODERN_DIR="$APP_SUPPORT/Autodesk Fusion/API/AddIns"
  LEGACY_DIR="$APP_SUPPORT/Autodesk Fusion 360/API/AddIns"
  if [[ -d "$MODERN_DIR" ]]; then
    DEST_BASE="$MODERN_DIR"
  elif [[ -d "$LEGACY_DIR" ]]; then
    DEST_BASE="$LEGACY_DIR"
  else
    DEST_BASE="$MODERN_DIR"
    mkdir -p "$DEST_BASE"
  fi
  DEST_TARGET="$DEST_BASE/PARMA"
fi

# Back up any existing installation before swapping in the new version.
BACKUP_TARGET=""
if [[ -e "$DEST_TARGET" ]]; then
  BACKUP_TARGET="${DEST_TARGET}.backup_${TIMESTAMP}"
  echo "Backing up existing installation to: $BACKUP_TARGET"
  mv "$DEST_TARGET" "$BACKUP_TARGET"
fi

# Copy staged files and roll back the backup if copying fails.
if ! cp -R "$SRC_FOLDER" "$DEST_TARGET"; then
  rm -rf "$DEST_TARGET"
  if [[ -n "$BACKUP_TARGET" && -e "$BACKUP_TARGET" ]]; then
    mv "$BACKUP_TARGET" "$DEST_TARGET"
  fi
  echo "Failed to copy PARMA files; restored previous installation." >&2
  exit 1
fi

# Clear macOS Gatekeeper quarantine attributes on extracted files if xattr is available.
if command -v xattr >/dev/null 2>&1; then
  xattr -dr com.apple.quarantine "$DEST_TARGET" 2>/dev/null || true
fi

echo "Installed PARMA to: $DEST_TARGET"
echo ""
echo "Next steps:"
echo "  1. Restart Autodesk Fusion."
if [[ "$MODE" == "addin" ]]; then
  echo "  2. Open Utilities > Add-Ins > Scripts and Add-Ins (Shift+S), select PARMA, and click Run."
else
  echo "  2. Fusion loads ApplicationPlugins bundles automatically on startup."
fi
echo "  3. macOS Gatekeeper note: If macOS still prompts about downloaded files,"
echo "     open System Settings > Privacy & Security and click 'Open Anyway'."
echo "  4. Configure your local AI endpoint and API key in PARMA Settings (~/.parma/config.json)."
