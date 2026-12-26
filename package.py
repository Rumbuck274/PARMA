#!/usr/bin/env python3
"""Pure-stdlib packaging script for PARMA Autodesk Fusion deliverables.

Builds:
  - dist/PARMA-vX.Y.Z.zip         (clean top-level PARMA/ folder for AddIns)
  - dist/PARMA-vX.Y.Z-Bundle.zip  (clean top-level PARMA.bundle/ for ApplicationPlugins)
  - dist/SHA256SUMS.txt           (SHA-256 checksums for all zip deliverables)
  - dist/installer/               (copy of Windows and macOS installer helpers)
"""

from __future__ import annotations

import argparse
import compileall
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

REPO_ROOT = Path(__file__).resolve().parent
ADDIN_DIR = REPO_ROOT / "PARMA"
INSTALLER_DIR = REPO_ROOT / "installer"
DIST_DIR = REPO_ROOT / "dist"

# Explicit allowlist of add-in files/subpackages included in release archives.
INCLUDED_ADDIN_ITEMS = (
    "PARMA.py",
    "PARMA.manifest",
    "core",
    "ui",
    "providers",
    "updater",
)

# Defensive exclusion sets so caches, tests, or local secrets can never leak into zips.
EXCLUDED_DIR_NAMES = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", "tests", ".parma"})
EXCLUDED_FILE_NAMES = frozenset({"config.json", ".DS_Store", "Thumbs.db", "update_cache.json"})
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".env", ".log", ".bak"})


def read_version_from_source(repo_root: Path = REPO_ROOT) -> str:
    """Read VERSION directly from PARMA/core/version.py without importing adsk."""
    version_file = repo_root / "PARMA" / "core" / "version.py"
    text = version_file.read_text(encoding="utf-8")
    match = re.search(r'^VERSION\s*=\s*["\']([^"\']+)["\']', text, flags=re.MULTILINE)
    if not match:
        raise RuntimeError(f"Could not find VERSION in {version_file}")
    return match.group(1).strip()


def read_manifest(repo_root: Path = REPO_ROOT) -> Dict[str, object]:
    """Load PARMA/PARMA.manifest as JSON."""
    manifest_file = repo_root / "PARMA" / "PARMA.manifest"
    return json.loads(manifest_file.read_text(encoding="utf-8"))


def verify_manifest_sync(repo_root: Path = REPO_ROOT, version_override: Optional[str] = None) -> str:
    """Assert PARMA/core/version.py matches PARMA/PARMA.manifest, returning target version."""
    src_version = read_version_from_source(repo_root)
    manifest = read_manifest(repo_root)
    manifest_version = str(manifest.get("version", "")).strip()
    if src_version != manifest_version:
        raise RuntimeError(
            f"Version mismatch: PARMA/core/version.py has '{src_version}', "
            f"but PARMA/PARMA.manifest has '{manifest_version}'."
        )
    if version_override:
        cleaned = version_override.strip().lstrip("vV")
        if not cleaned:
            raise RuntimeError("Provided --version override is empty.")
        return cleaned
    return src_version


def should_include_file(path: Path) -> bool:
    """Return True if a file inside PARMA/ should be included in release zips."""
    if any(part in EXCLUDED_DIR_NAMES for part in path.parts):
        return False
    if path.name in EXCLUDED_FILE_NAMES:
        return False
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    if path.name.endswith(".env") or path.name.startswith(".env"):
        return False
    return True


def collect_addin_files(addin_dir: Path = ADDIN_DIR) -> List[Path]:
    """Collect sorted paths of clean add-in files to package."""
    collected: List[Path] = []
    for item_name in INCLUDED_ADDIN_ITEMS:
        item_path = addin_dir / item_name
        if not item_path.exists():
            raise FileNotFoundError(f"Required add-in path missing: {item_path}")
        if item_path.is_file():
            if should_include_file(item_path):
                collected.append(item_path)
        elif item_path.is_dir():
            for child in sorted(item_path.rglob("*")):
                if child.is_file() and should_include_file(child):
                    collected.append(child)
    return sorted(collected)


def build_package_contents_xml(version: str) -> str:
    """Generate valid Autodesk ApplicationPlugins PackageContents.xml metadata."""
    safe_ver = xml_escape(version, {'"': "&quot;"})
    return f'''<?xml version="1.0" encoding="utf-8"?>
<ApplicationPackage
  SchemaVersion="1.0"
  AutodeskProduct="Fusion"
  ProductType="Application"
  Name="PARMA"
  AppVersion="{safe_ver}"
  Description="PARMA (Parametric AI Review and Modelling Assistant) for Autodesk Fusion."
  Author="Rumbuck274"
  AppNameSpace="appstore.exchange.autodesk.com"
  ProductCode="{{b7c4e1a0-5d92-4f8b-9a3e-6c2d1f0a8e4b}}"
  UpgradeCode="{{e9a1f3c2-4b68-4d19-8f52-3a7c9e0b1d2f}}">
  <CompanyDetails Name="Rumbuck274" Url="https://github.com/Rumbuck274/PARMA" />
  <Components Description="PARMA Fusion Python Add-In">
    <RuntimeRequirements OS="Win64|macOS" Platform="Fusion" />
    <ComponentEntry
      AppName="PARMA"
      Version="{safe_ver}"
      ModuleName="./Contents/PARMA.manifest"
      AppDescription="Parametric AI Review and Modelling Assistant" />
  </Components>
</ApplicationPackage>
'''


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a deliverable file."""
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def run_syntax_checks(repo_root: Path = REPO_ROOT) -> None:
    """Compile all Python files in PARMA/ and tests/ to catch syntax errors before zipping."""
    ok = compileall.compile_dir(str(repo_root / "PARMA"), quiet=1, force=False)
    if not ok:
        raise RuntimeError("Python syntax check failed for PARMA/.")
    tests_dir = repo_root / "tests"
    if tests_dir.exists():
        ok_tests = compileall.compile_dir(str(tests_dir), quiet=1, force=False)
        if not ok_tests:
            raise RuntimeError("Python syntax check failed for tests/.")


def run_unit_tests(repo_root: Path = REPO_ROOT) -> None:
    """Run stdlib unittest discovery against tests/."""
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    proc = subprocess.run(cmd, cwd=str(repo_root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Unit tests failed with exit code {proc.returncode}.")


def build_packages(
    repo_root: Path = REPO_ROOT,
    dist_dir: Optional[Path] = None,
    version_override: Optional[str] = None,
    skip_tests: bool = False,
) -> Dict[str, Path]:
    """Run checks and build standard AddIn zip, ApplicationPlugins Bundle zip, and SHA256SUMS.txt."""
    version = verify_manifest_sync(repo_root, version_override=version_override)
    run_syntax_checks(repo_root)
    if not skip_tests:
        run_unit_tests(repo_root)

    addin_dir = repo_root / "PARMA"
    out_dir = Path(dist_dir) if dist_dir is not None else repo_root / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)

    files = collect_addin_files(addin_dir)

    # Prepare manifest content (syncing version if --version override was supplied for CI test builds).
    manifest_data = read_manifest(repo_root)
    manifest_data["version"] = version
    manifest_bytes = (json.dumps(manifest_data, indent=2) + "\n").encode("utf-8")

    # 1. Build dist/PARMA-vX.Y.Z.zip with top-level PARMA/ for API/AddIns.
    addin_zip = out_dir / f"PARMA-v{version}.zip"
    with zipfile.ZipFile(addin_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in files:
            rel = file_path.relative_to(addin_dir).as_posix()
            arcname = f"PARMA/{rel}"
            if rel == "PARMA.manifest" and version_override:
                zf.writestr(arcname, manifest_bytes)
            else:
                zf.write(file_path, arcname)

    # 2. Build dist/PARMA-vX.Y.Z-Bundle.zip with top-level PARMA.bundle/ for ApplicationPlugins.
    bundle_zip = out_dir / f"PARMA-v{version}-Bundle.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("PARMA.bundle/PackageContents.xml", build_package_contents_xml(version).encode("utf-8"))
        for file_path in files:
            rel = file_path.relative_to(addin_dir).as_posix()
            arcname = f"PARMA.bundle/Contents/{rel}"
            if rel == "PARMA.manifest" and version_override:
                zf.writestr(arcname, manifest_bytes)
            else:
                zf.write(file_path, arcname)

    # 3. Copy installer helpers to dist/installer/.
    src_installer = repo_root / "installer"
    dst_installer = out_dir / "installer"
    if src_installer.exists():
        if dst_installer.exists():
            shutil.rmtree(dst_installer)
        shutil.copytree(src_installer, dst_installer)

    # 4. Generate SHA256SUMS.txt covering both zip deliverables.
    sums_path = out_dir / "SHA256SUMS.txt"
    lines = [
        f"{sha256_file(addin_zip)}  {addin_zip.name}",
        f"{sha256_file(bundle_zip)}  {bundle_zip.name}",
    ]
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "addin_zip": addin_zip,
        "bundle_zip": bundle_zip,
        "sha256sums": sums_path,
        "installer_dir": dst_installer,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build PARMA Autodesk Fusion release packages.")
    parser.add_argument(
        "--version",
        default=None,
        help="Optional version override for CI workflow_dispatch test builds (e.g. 0.1.0-test.1).",
    )
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="Skip running unittest discovery (syntax checks still run).",
    )
    args = parser.parse_args(argv)

    outputs = build_packages(version_override=args.version, skip_tests=args.skip_tests)
    print("PARMA packaging complete:")
    for key, path in outputs.items():
        print(f"  - {key}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
