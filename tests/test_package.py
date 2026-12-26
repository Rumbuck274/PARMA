"""Unit tests for package.py zip deliverables, manifest sync, and secret exclusion."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import package


class TestPackaging(unittest.TestCase):
    def test_manifest_version_matches_source(self) -> None:
        version = package.verify_manifest_sync()
        self.assertEqual(version, package.read_version_from_source())
        manifest = package.read_manifest()
        self.assertEqual(manifest["autodeskProduct"], "Fusion")
        self.assertEqual(manifest["type"], "addin")
        self.assertEqual(manifest["supportedOS"], "windows|mac")
        self.assertFalse(manifest["runOnStartup"])
        self.assertTrue(manifest["editEnabled"])

    def test_build_packages_produces_clean_zips_without_secrets_or_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "dist"
            outputs = package.build_packages(dist_dir=dist_dir, skip_tests=True)

            addin_zip = outputs["addin_zip"]
            bundle_zip = outputs["bundle_zip"]
            sums_file = outputs["sha256sums"]

            self.assertTrue(addin_zip.is_file())
            self.assertTrue(bundle_zip.is_file())
            self.assertTrue(sums_file.is_file())

            with zipfile.ZipFile(addin_zip, "r") as zf:
                names = zf.namelist()
                self.assertIn("PARMA/PARMA.py", names)
                self.assertIn("PARMA/PARMA.manifest", names)
                self.assertIn("PARMA/ui/index.html", names)
                self.assertIn("PARMA/providers/openai_compatible.py", names)
                self.assertTrue(all(n.startswith("PARMA/") for n in names))
                for forbidden in ("config.json", "__pycache__", ".pyc", ".env", "tests/"):
                    self.assertFalse(
                        any(forbidden in n for n in names),
                        f"Forbidden entry '{forbidden}' leaked into {addin_zip.name}",
                    )

            with zipfile.ZipFile(bundle_zip, "r") as zf:
                names = zf.namelist()
                self.assertIn("PARMA.bundle/PackageContents.xml", names)
                self.assertIn("PARMA.bundle/Contents/PARMA.py", names)
                self.assertIn("PARMA.bundle/Contents/PARMA.manifest", names)
                self.assertTrue(all(n.startswith("PARMA.bundle/") for n in names))

                xml_text = zf.read("PARMA.bundle/PackageContents.xml").decode("utf-8")
                self.assertIn('AutodeskProduct="Fusion"', xml_text)
                self.assertIn("./Contents/PARMA.manifest", xml_text)

            sums_text = sums_file.read_text(encoding="utf-8")
            self.assertIn(addin_zip.name, sums_text)
            self.assertIn(bundle_zip.name, sums_text)

    def test_version_override_syncs_packaged_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "dist"
            outputs = package.build_packages(
                dist_dir=dist_dir,
                version_override="0.1.0-test.1",
                skip_tests=True,
            )
            with zipfile.ZipFile(outputs["addin_zip"], "r") as zf:
                manifest = json.loads(zf.read("PARMA/PARMA.manifest").decode("utf-8"))
                self.assertEqual(manifest["version"], "0.1.0-test.1")


if __name__ == "__main__":
    unittest.main()
