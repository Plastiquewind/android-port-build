"""java_libraries keeps only downloads with the pinned hash and names every license."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import java_libraries


class JavaLibraries(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.body = b"a jar"
        manifest = {"schema": 1, "repository": "https://repo.example/maven/", "keep": "keep.pro", "licenses": "licenses",
                    "artifacts": [{"artifact": "org.example:thing:1.2", "size": len(self.body),
                                   "sha256": hashlib.sha256(self.body).hexdigest(), "license": "Thing.txt"}]}
        (self.root / "libraries.json").write_text(json.dumps(manifest))
        self.data = java_libraries.load(self.root / "libraries.json")
        self.cache = self.root / "cache"

    def test_fetches_once(self):
        asked = []
        def download(url):
            asked.append(url)
            return self.body
        for _ in range(2):
            jars = java_libraries.fetch(self.data, self.cache, download)
        self.assertEqual(asked, ["https://repo.example/maven/org/example/thing/1.2/thing-1.2.jar"])
        self.assertEqual([jar.read_bytes() for jar in jars], [self.body])

    def test_refuses_other_bytes(self):
        with self.assertRaises(ValueError):
            java_libraries.fetch(self.data, self.cache, lambda url: b"b jar")
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_replaces_a_damaged_copy(self):
        self.cache.mkdir()
        (self.cache / "thing-1.2.jar").write_bytes(b"cut")
        jars = java_libraries.fetch(self.data, self.cache, lambda url: self.body)
        self.assertEqual(jars[0].read_bytes(), self.body)

    def test_a_missing_license_stops_the_build(self):
        with self.assertRaises(ValueError):
            java_libraries.licenses(self.data)
        (self.root / "licenses").mkdir()
        (self.root / "licenses/Thing.txt").write_text("terms")
        self.assertEqual([path.name for path in java_libraries.licenses(self.data)], ["Thing.txt"])


if __name__ == "__main__":
    unittest.main()
