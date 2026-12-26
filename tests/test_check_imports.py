"""The import check: which imports count as implemented, what a port's list must say, and the ELF reader."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_imports
import port


class MissingTest(unittest.TestCase):
    FOUND = {("kernel32.dll", "CreateFileW"), ("dsound.dll", 11), ("d3dx9_25.dll", "D3DXCompileShader"),
             ("d3dx9_25.dll", "D3DXMatrixInverse"), ("d3dx9_35.dll", "D3DXCreateBuffer")}

    def absent(self, *imports, others=(), alias=None):
        return set(check_imports.missing([("game.exe", list(imports), set(), False), *others], self.FOUND, alias or {}))

    def test_host_functions_by_name_and_ordinal(self):
        self.assertEqual(self.absent(("kernel32.dll", "CreateFileW"), ("dsound.dll", 11)), set())
        self.assertEqual(self.absent(("kernel32.dll", "MoveFileExW"), ("dsound.dll", 12), ("user32.dll", "CreateFileW")),
                         {"kernel32.dll!MoveFileExW", "dsound.dll!#12", "user32.dll!CreateFileW"})

    def test_names_are_case_sensitive(self):
        self.assertEqual(self.absent(("kernel32.dll", "createfilew")), {"kernel32.dll!createfilew"})

    def test_lifted_exports_and_aliases(self):
        crt = ("crt80.dll", [], {"malloc", 5}, False)
        self.assertEqual(self.absent(("crt80.dll", "malloc"), ("crt80", 5), others=[crt]), set())
        self.assertEqual(self.absent(("crt80.dll", "free"), others=[crt]), {"crt80.dll!free"})
        self.assertEqual(self.absent(("crt.dll", "malloc"), others=[crt], alias={"crt.dll": "crt80.dll"}), set())

    def test_an_optional_module_needs_the_host_too(self):
        module = ("kernel32.dll", [], {"CreateFileW", "Other"}, True)
        self.assertEqual(self.absent(("kernel32.dll", "CreateFileW"), others=[module]), set())
        self.assertEqual(self.absent(("kernel32.dll", "Other"), others=[module]), {"kernel32.dll!Other"})

    def test_a_lifted_module_without_exports(self):
        self.assertEqual(self.absent(("empty.dll", "Name"), others=[("empty.dll", [], set(), False)]), {"empty.dll!Name"})

    def test_d3dx_versions_follow_the_host(self):
        self.assertEqual(self.absent(("d3dx9_35.dll", "D3DXCompileShader"), ("d3dx9_43.dll", "D3DXCompileShader"),
                                     ("d3dx9_43.dll", "D3DXCreateBuffer"), ("d3dx10_35.dll", "D3DXMatrixInverse")), set())
        self.assertEqual(self.absent(("d3dx9_39.dll", "D3DXCompileShader")), {"d3dx9_39.dll!D3DXCompileShader"})


class ReasonsTest(unittest.TestCase):
    def read(self, value):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "missing_imports.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            return check_imports.reasons(path)

    def test_a_list(self):
        self.assertEqual(self.read({"groups": [{"reason": "why", "functions": ["A.dll!Name", "a.dll!#7"]}]}),
                         {"a.dll!Name": "why", "a.dll!#7": "why"})

    def test_refused_lists(self):
        for groups in ([{"reason": " ", "functions": ["a.dll!b"]}], [{"functions": ["a.dll!b"]}],
                       [{"reason": "why", "functions": ["a.dll!*"]}], [{"reason": "why", "functions": ["b"]}],
                       [{"reason": "why", "functions": ["a.dll!b", "A.DLL!b"]}]):
            with self.assertRaises(SystemExit):
                self.read({"groups": groups})
        with self.assertRaises(SystemExit):
            self.read([])


class CheckTest(unittest.TestCase):
    def test_without_a_list_nothing_is_read(self):
        text, unlisted = check_imports.check("no library", "no folder", Path("no list.json"))
        self.assertEqual((text, unlisted), ("imports: not checked (no no list.json)", {}))


class LibraryTest(unittest.TestCase):
    """A real library linked as build_android.py links one."""

    def setUp(self):
        self.clang = port.llvm_bin() / "clang.exe"
        if not self.clang.is_file():
            self.skipTest("no NDK")
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        source, self.library = Path(self.folder.name) / "a.c", Path(self.folder.name) / "a.so"
        source.write_text("""
typedef struct { const char *dll, *name; unsigned ordinal; void (*fn)(void); } shim;
typedef struct { const char *from, *to; } port_dll_alias;
#define SHIM(id, dll, name, ordinal) static void id(void) {} \\
    static const shim id##_shim __attribute__((used, section("void_shims"), aligned(8))) = { dll, name, ordinal, id };
SHIM(a, "KERNEL32.dll", "CreateFileW", 0)
SHIM(b, "dsound.dll", 0, 11)
__attribute__((used)) const port_dll_alias port_game_dll_aliases[] = { {"Old.dll", "new.dll"} };
__attribute__((used)) const unsigned long port_game_dll_alias_count = 1;
""")
        subprocess.run([str(self.clang), "--target=aarch64-linux-android29", "-shared", "-fPIC", "-O2", "-fvisibility=hidden",
                        str(source), "-o", str(self.library)], check=True)

    def test_functions_and_aliases(self):
        library = check_imports.Library(self.library)
        self.assertEqual(check_imports.shims(library), {("kernel32.dll", "CreateFileW"), ("dsound.dll", 11)})
        self.assertEqual(check_imports.aliases(library), {"old.dll": "new.dll"})

    def test_a_stripped_library_is_refused(self):
        subprocess.run([str(port.llvm_bin() / "llvm-strip.exe"), str(self.library)], check=True)
        with self.assertRaises(ValueError):
            check_imports.Library(self.library)


if __name__ == "__main__":
    unittest.main()
