import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PAD = Path(__file__).resolve().parents[1] / "tools" / "pad.sh"
OLD = "keyevent [--longpress|--doubletap] <key code number or name> ..."
NEW = "keyevent [--longpress|--duration <duration to hold key down in ms>] <key code number or name> ..."

# An adb that writes its commands down and answers a bare `input` with the usage text of an Android version.
ADB = """#!/bin/sh
echo "$*" >> "$PAD_TEST/calls"
[ "$2" = "input 2>&1" ] && cat "$PAD_TEST/usage"
exit 0
"""


@unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell")
class PadTest(unittest.TestCase):
    def run_pad(self, usage, **env):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "usage").write_text(usage + "\n", newline="\n")
            adb = root / "adb.sh"
            adb.write_text(ADB, newline="\n")
            adb.chmod(0o755)
            done = subprocess.run(
                ["sh", PAD.as_posix(), "BUTTON_A", "DPAD_DOWN"], capture_output=True, text=True,
                env={**os.environ, "ADB": adb.as_posix(), "PAD_TEST": root.as_posix(),
                     "PORT_GAME_ROOT": root.as_posix(), "PAD_GAP": "0", "PAD_WAIT": "0", **env})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue((root / "build" / "pad.png").exists())
            calls = (root / "calls").read_text().splitlines()
            return [c for c in calls if "gamepad" in c], done.stderr

    def test_holds_where_input_can(self):
        presses, said = self.run_pad(NEW, PAD_HOLD="200")
        self.assertEqual(presses, ["shell input gamepad keyevent --duration 200 KEYCODE_BUTTON_A",
                                   "shell input gamepad keyevent --duration 200 KEYCODE_DPAD_DOWN"])
        self.assertEqual(said, "")

    def test_sends_no_stray_key_where_it_cannot(self):
        presses, said = self.run_pad(OLD)
        self.assertEqual(presses, ["shell input gamepad keyevent KEYCODE_BUTTON_A",
                                   "shell input gamepad keyevent KEYCODE_DPAD_DOWN"])
        self.assertIn("cannot hold a key", said)


if __name__ == "__main__":
    unittest.main()
