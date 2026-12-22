"""art_cache keeps what a port's art hook makes from the installed game and gives it back when the game is gone."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import art_cache

ICON, SPLASH, COMMITTED = "drawable-nodpi/ic_game.png", "drawable-nodpi/game_splash.jpg", "drawable/shape.xml"


class ArtCacheTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / ".gitignore").write_text("/build/\n")
        (self.root / "tools").mkdir()
        (self.root / "tools/launcher_art.py").write_text("one\n")
        self.app = self.root / "android/app/res"
        (self.app / "drawable").mkdir(parents=True)
        (self.app / COMMITTED).write_text("<shape/>")
        self.runs = 0

    def stage(self):
        """A copy of android/app/res, as each build makes one."""
        self.runs += 1
        res = self.root / f"build/stage{self.runs}"
        for path in self.app.rglob("*"):
            if path.is_file():
                target = res / path.relative_to(self.app)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
        return res

    @staticmethod
    def write(res, name, data):
        (res / name).parent.mkdir(parents=True, exist_ok=True)
        (res / name).write_bytes(data)

    def game(self, res):
        self.write(res, ICON, b"icon")
        self.write(res, SPLASH, b"splash")

    def no_game(self, res):
        raise SystemExit("game not found")

    def build(self, hook):
        res, out = self.stage(), io.StringIO()
        with contextlib.redirect_stdout(out):
            source = art_cache.resources(self.root, res, hook)
        return source, {p.relative_to(res).as_posix(): p.read_bytes() for p in res.rglob("*") if p.is_file()}, out.getvalue()

    def test_same_resources_with_and_without_the_game(self):
        source, with_game, _ = self.build(self.game)
        self.assertEqual(source, "game")
        source, without, out = self.build(self.no_game)
        self.assertEqual((source, without), ("cache", with_game))
        self.assertIn("game not found", out)   # the build says why it used the copy
        self.assertNotIn("changed", out)

    def test_only_the_hooks_output_is_kept(self):
        self.build(self.game)
        kept = {p.relative_to(self.root / "build/art-cache/res").as_posix()
                for p in (self.root / "build/art-cache/res").rglob("*") if p.is_file()}
        self.assertEqual(kept, {ICON, SPLASH})

    def test_a_replaced_committed_image(self):
        self.write(self.app, SPLASH, b"committed")
        self.build(self.game)
        self.assertEqual(self.build(self.no_game)[1][SPLASH], b"splash")

    def test_a_hook_that_stops_half_way(self):
        self.write(self.app, SPLASH, b"committed")
        def original(res):
            self.write(res, ICON, b"icon")
        self.build(original)
        def half(res):
            self.write(res, SPLASH, b"half")
            self.write(res, "drawable-nodpi/other.png", b"half")
            open(Path(tempfile.gettempdir()) / "no-such-game/file.upk", "rb")
        source, files, _ = self.build(half)
        self.assertEqual(source, "cache")
        self.assertEqual(files, {ICON: b"icon", SPLASH: b"committed", COMMITTED: b"<shape/>"})

    def test_no_game_and_no_copy(self):
        with self.assertRaisesRegex(SystemExit, "(?s)game not found.*import"):
            self.build(self.no_game)

    def test_a_broken_hook_is_not_hidden(self):
        self.build(self.game)
        def broken(res):
            raise ValueError("a bug")
        with self.assertRaises(ValueError):
            self.build(broken)
        for fault in (lambda res: (res / "missing-folder/x.png").write_bytes(b""),          # a folder it did not make
                      lambda res: (self.root / "tools/input.png").read_bytes(),             # the port's own file
                      lambda res: subprocess.run(["no-such-program-here"], check=True)):    # a helper program
            with self.assertRaises(FileNotFoundError):
                self.build(fault)
        with self.assertRaises(SystemExit):
            self.build(lambda res: sys.exit(1))

    def test_changed_scripts_warn(self):
        self.build(self.game)
        (self.root / "tools/launcher_art.py").write_text("two\n")
        source, _, out = self.build(self.no_game)
        self.assertEqual(source, "cache")
        self.assertIn("scripts changed", out)

    def test_a_new_build_with_the_game_renews_the_copy(self):
        self.build(self.game)
        self.build(lambda res: self.write(res, ICON, b"new"))
        files = self.build(self.no_game)[1]
        self.assertEqual(files[ICON], b"new")
        self.assertNotIn(SPLASH, files)

    def test_a_damaged_copy_stops_the_build(self):
        self.build(self.game)
        (self.root / "build/art-cache/res" / ICON).write_bytes(b"other")
        with self.assertRaisesRegex(SystemExit, "missing or changed"):
            self.build(self.no_game)

    def test_never_where_git_would_track_it(self):
        (self.root / ".gitignore").write_text("")
        source, files, out = self.build(self.game)
        self.assertEqual((source, files[ICON]), ("game", b"icon"))   # the build itself goes on
        self.assertIn("does not ignore", out)
        self.assertFalse((self.root / "build/art-cache").exists())
        with self.assertRaisesRegex(SystemExit, "does not ignore"):
            art_cache.import_apk(self.root, self.apk({"res/drawable-nodpi-v4/ic_game.png": b"icon"}))

    def apk(self, entries):
        path = self.root / "old.apk"
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return path

    def test_a_changed_committed_image_warns(self):
        self.write(self.app, SPLASH, b"committed")
        self.build(self.game)
        self.assertNotIn("android/app/res", self.build(self.no_game)[2])
        self.write(self.app, SPLASH, b"redrawn")
        self.assertIn(SPLASH, self.build(self.no_game)[2])

    def test_a_copy_that_cannot_be_written_does_not_stop_the_build(self):
        self.build(self.game)
        real = Path.rename
        def locked(path, target):
            if path.name == "art-cache.new":
                raise PermissionError("in use")
            return real(path, target)
        with unittest.mock.patch.object(Path, "rename", locked):
            source, files, out = self.build(lambda res: self.write(res, ICON, b"new"))
        self.assertEqual((source, files[ICON]), ("game", b"new"))
        self.assertIn("in use", out)
        self.assertEqual(self.build(self.no_game)[1][ICON], b"icon")   # the previous copy is still whole

    def test_an_interrupted_replacement_is_recovered(self):
        self.build(self.game)
        (self.root / "build/art-cache").rename(self.root / "build/art-cache.old")
        self.assertEqual(self.build(self.no_game)[1][ICON], b"icon")

    def test_the_temporary_folder_must_be_ignored_too(self):
        (self.root / ".gitignore").write_text("/build/art-cache/\n")
        self.assertIn("does not ignore", self.build(self.game)[2])
        self.assertFalse(list((self.root / "build").glob("art-cache*")))

    def test_an_unreadable_repository_is_not_trusted(self):
        (self.root / ".git/HEAD").write_text("damaged")
        self.assertIn("does not ignore", self.build(self.game)[2])
        self.assertFalse((self.root / "build/art-cache").exists())

    def test_import_from_an_apk(self):
        self.write(self.app, "drawable-nodpi/drawn.png", b"drawn")
        self.write(self.app, SPLASH, b"committed")
        apk = self.apk({"res/drawable-nodpi-v4/ic_game.png": b"icon", "res/drawable-nodpi-v4/game_splash.jpg": b"splash",
                        "res/drawable-nodpi-v4/drawn.png": b"crunched", "res/layout/main.xml": b"x", "classes.dex": b"x"})
        self.assertEqual(art_cache.import_apk(self.root, apk), ([ICON], ["game_splash.jpg"]))
        self.assertEqual(art_cache.import_apk(self.root, apk, ["game_splash.jpg"]), ([SPLASH, ICON], []))
        _, files, out = self.build(self.no_game)
        self.assertEqual((files[ICON], files[SPLASH], files["drawable-nodpi/drawn.png"]), (b"icon", b"splash", b"drawn"))
        self.assertIn("old.apk", out)
        with self.assertRaisesRegex(SystemExit, "Not in"):
            art_cache.import_apk(self.root, apk, ["absent.png"])

    def test_the_command_works_on_the_game_repository(self):
        (self.root / "android/game").mkdir()
        (self.root / "android/game/build.json").write_text('{"library": "game"}')
        (self.root / "android/app/AndroidManifest.xml").write_text('<manifest package="com.example.game"/>')
        entries = {"res/drawable-nodpi-v4/ic_game.png": b"icon"}
        apk = self.apk(dict(entries, **{"AndroidManifest.xml": "com.example.game".encode("utf-16-le")}))
        tool = [sys.executable, Path(art_cache.__file__)]
        env = dict(os.environ, PORT_GAME_ROOT=str(self.root))
        subprocess.run([*tool, "import", apk], check=True, capture_output=True, env=env)
        self.assertEqual((self.root / "build/art-cache/res" / ICON).read_bytes(), b"icon")
        shown = subprocess.run([*tool, "list"], check=True, capture_output=True, text=True, env=env).stdout
        self.assertEqual(shown.split("\n")[:2], ["from old.apk", ICON])
        other = self.apk(dict(entries, **{"AndroidManifest.xml": "com.example.other".encode("utf-16-le")}))
        refused = subprocess.run([*tool, "import", other], capture_output=True, text=True, env=env)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not an APK of", refused.stderr)


if __name__ == "__main__":
    unittest.main()
