"""The optional PanVK driver of an APK: only for a port that names it, and only the pinned file."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_apk


class PanvkDriverTest(unittest.TestCase):
    def test_only_named_and_pinned(self):
        with tempfile.TemporaryDirectory() as folder:
            native = Path(folder)
            pin = {"packaged_as": "libport_panvk.so", "library_sha256": hashlib.sha256(b"driver").hexdigest(),
                   "license_file": "reference/panvk/PanVK-LICENSE.txt"}

            def spec(**mode):
                return {"renderers": {"modes": [{"id": "x", "kind": "panvk", **mode}]}}
            self.assertEqual(build_apk.panvk_driver({}, native), ({}, []))
            self.assertEqual(build_apk.panvk_driver(spec(), native), ({}, []))
            self.assertEqual(build_apk.panvk_driver(spec(kind="turnip", driver="libport_turnip.so"), native), ({}, []))
            (native / "dependencies-panvk.json").write_text(json.dumps(pin), encoding="utf-8")
            named = spec(driver="libport_panvk.so")
            with self.assertRaises(ValueError):
                build_apk.panvk_driver(named, native)            # not downloaded
            path = native / "build/panvk-runtime/libport_panvk.so"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"other")
            with self.assertRaises(ValueError):
                build_apk.panvk_driver(named, native)            # not the pinned one
            path.write_bytes(b"driver")
            self.assertEqual(build_apk.panvk_driver(named, native),
                             ({"libport_panvk.so": path}, [native / pin["license_file"]]))
            with self.assertRaises(ValueError):
                build_apk.panvk_driver(spec(driver="libother.so"), native)


if __name__ == "__main__":
    unittest.main()
