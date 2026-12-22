#!/usr/bin/env python3
"""The art a port's build hook makes from the installed game, kept so later builds do not need the game.

tools/game_build.py's resources(res) composes the icon, the launcher's backdrop or the loading splash from the
player's installed game. build_apk.py runs it through resources() here: what the hook wrote is copied to
build/art-cache/ in the game repository, and when the hook cannot find the game's files the copy is used instead. The
folder holds the game's art, so it must never be in git: nothing is written to it unless git ignores it.

    python ext/android-port-build/tools/art_cache.py list
    python ext/android-port-build/tools/art_cache.py import build/apk/<earlier>.apk [game_splash.jpg ...]

import fills the folder from an APK of this port built earlier, for when the game is already gone: the images in its
res/ that android/app/res does not have, and those named on the command line (an image the hook replaces). The images
are taken as made by the present art scripts: use the latest APK.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import traceback
import zipfile

FOLDER = "build/art-cache"
RECORD = "art.json"
COMMAND = "python ext/android-port-build/tools/art_cache.py"
IMAGES = (".png", ".jpg", ".jpeg", ".webp")


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files(folder):
    return {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}


def _scripts(root):
    """The hook and the script most ports draw with: the art is out of date when they change."""
    paths = (root / "tools/game_build.py", root / "tools/launcher_art.py")
    return {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in paths if p.is_file()}


def _private(root, names):
    """Whether git ignores every file the cache would hold, in the folder and in its temporary copies."""
    if not any((folder / ".git").exists() for folder in (root, *root.parents)):
        return True   # not in a git repository
    paths = [f"{folder}/{name}" for folder in (FOLDER, FOLDER + ".new", FOLDER + ".old")
             for name in (RECORD, *(f"res/{name}" for name in names))]
    try:
        result = subprocess.run(["git", "-C", str(root), "check-ignore", "-z", "--stdin"],
                                input="\0".join(paths).encode(), capture_output=True)
    except OSError:
        return False
    return result.returncode == 0 and set(result.stdout.decode().split("\0")) >= set(paths)


def _record(root):
    cache, old = root / FOLDER, root / (FOLDER + ".old")
    if old.is_dir() and not cache.exists():   # a replacement that was interrupted
        old.rename(cache)
    path = cache / RECORD
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _sha(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def _store(root, files, original, source):
    """Replaces the cache with files, {path under res/: bytes}; original is android/app/res in the same form. False
    when git would track the folder. The previous copy stays until the new one is complete."""
    if not _private(root, files):
        return False
    previous = _record(root)
    cache, fresh, old = root / FOLDER, root / (FOLDER + ".new"), root / (FOLDER + ".old")
    for leftover in (fresh, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    for name, data in files.items():
        target = fresh / "res" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    record = {"source": source, "scripts": _scripts(root),
              "files": {name: _sha(data) for name, data in sorted(files.items())},
              "committed": {name: _sha(original[name]) for name in sorted(files) if name in original}}
    (fresh / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if cache.exists():
        cache.rename(old)
    try:
        fresh.rename(cache)
    except OSError:
        if old.exists():
            old.rename(cache)
        raise
    shutil.rmtree(old, ignore_errors=True)
    dropped = sorted(set(previous["files"]) - set(files)) if previous else []
    if dropped:
        print(f"art: WARNING: no longer made, dropped from {FOLDER}/: {', '.join(dropped)}", flush=True)
    return True


def _game_missing(error, root, res):
    """Whether a hook's error can mean that the game is not installed, and not a fault in the port."""
    if isinstance(error, SystemExit):
        return isinstance(error.code, str)
    if not isinstance(error.filename, (str, Path)):
        return False   # a helper program that was not found, for example
    path = Path(error.filename).resolve()
    return not any(path.is_relative_to(folder.resolve()) for folder in (root, res))


def _place(error):
    frame = traceback.extract_tb(error.__traceback__)[-1]
    return f"{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}"


def resources(root, res, hook):
    """hook(res), with its output kept in FOLDER; without the game's files, the kept output. Returns "game" or
    "cache"."""
    root, res = Path(root), Path(res)
    original = {name: path.read_bytes() for name, path in _files(res).items()}
    try:
        hook(res)
    except (SystemExit, FileNotFoundError) as missing:
        if not _game_missing(missing, root, res):
            raise
        record = _record(root)
        if record is None:
            raise SystemExit(f"{missing}\nNo copy of the art in {FOLDER}/ either: build once with the game installed, or "
                             f"fill it from an earlier APK of this port ({COMMAND} import <apk>)") from missing
        for name, path in _files(res).items():   # what the hook wrote before it stopped
            if name not in original:
                path.unlink()
        for name, data in original.items():
            (res / name).write_bytes(data)
        for name, digest in record["files"].items():
            source = root / FOLDER / "res" / name
            if not source.is_file() or _digest(source) != digest:
                raise SystemExit(f"{FOLDER}/res/{name} is missing or changed: fill the folder again") from missing
            target = res / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        print(f"art: WARNING: the art hook stopped ({_place(missing)}): {missing}\n"
              f"art: WARNING: using {len(record['files'])} image(s) kept in {FOLDER}/ (from {record['source']})", flush=True)
        if record["scripts"] != _scripts(root):
            print("art: WARNING: the art scripts changed since these images were made; build with the game installed "
                  "to renew them", flush=True)
        changed = [name for name in record["files"] if record["committed"].get(name) != _sha(original.get(name))]
        if changed:
            print(f"art: WARNING: changed in android/app/res since, and replaced by the kept image: {', '.join(changed)}",
                  flush=True)
        return "cache"
    made = {name: path.read_bytes() for name, path in _files(res).items()}
    made = {name: data for name, data in made.items() if original.get(name) != data}
    if made:
        try:
            if not _store(root, made, original, "the installed game"):
                print(f"art: WARNING: not kept for builds without the game: git does not ignore {FOLDER}*", flush=True)
        except OSError as error:
            print(f"art: WARNING: not kept for builds without the game: {error}", flush=True)
    return "game"


def import_apk(root, apk, names=()):
    """Fills FOLDER from an APK's res/ images. Returns their paths under res/, and the committed images it left out
    although the APK's differ."""
    root = Path(root)
    original = {name: path.read_bytes() for name, path in _files(root / "android/app/res").items()}
    committed = {Path(name).name: data for name, data in original.items()}
    found, left_out = {}, []
    with zipfile.ZipFile(apk) as archive:
        for entry in archive.namelist():
            match = re.fullmatch(r"res/([a-z0-9-]+)/([^/]+)", entry)
            if not match or not match[2].lower().endswith(IMAGES):
                continue
            data = archive.read(entry)
            if match[2] in committed and match[2] not in names:
                # aapt2 rewrites PNG files, so a difference there says nothing.
                if not match[2].lower().endswith(".png") and committed[match[2]] != data:
                    left_out.append(match[2])
                continue
            # aapt2 adds the API level a qualifier needs (drawable-nodpi-v4); the source folder has none.
            found[f"{re.sub(r'-v[0-9]+$', '', match[1])}/{match[2]}"] = data
    absent = set(names) - {Path(name).name for name in found}
    if absent:
        raise SystemExit(f"Not in {apk}: {', '.join(sorted(absent))}")
    if not found:
        raise SystemExit(f"{apk} has no images that android/app/res does not have")
    if not _store(root, found, original, Path(apk).name):
        raise SystemExit(f"git does not ignore {FOLDER}* in {root}: add /build/ to .gitignore first")
    return sorted(found), sorted(left_out)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="what the folder holds")
    importer = commands.add_parser("import", help="fill the folder from an earlier APK of this port")
    importer.add_argument("apk", type=Path)
    importer.add_argument("names", nargs="*", help="images the hook replaces in android/app/res")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import port
    if args.command == "import":
        with zipfile.ZipFile(args.apk) as archive:
            manifest, package = archive.read("AndroidManifest.xml"), port.manifest_package()
        if package.encode() not in manifest and package.encode("utf-16-le") not in manifest:
            raise SystemExit(f"{args.apk} is not an APK of {package}")
        found, left_out = import_apk(port.GAME, args.apk, args.names)
        for name in found:
            print(name)
        if left_out:
            print(f"WARNING: the APK's differ from android/app/res but were left out: {', '.join(left_out)}. "
                  "If the art hook makes them, run import again with their names after the APK")
        return
    record = _record(port.GAME)
    if record is None:
        print(f"{FOLDER}/ is empty")
        return
    print(f"from {record['source']}" + ("" if record["scripts"] == _scripts(port.GAME) else " (the art scripts changed since)"))
    for name in record["files"]:
        print(name)


if __name__ == "__main__":
    main()
