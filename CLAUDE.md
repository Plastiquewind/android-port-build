# android-port-build: notes for agents

The build, packaging and device tools of a port: compile the lifted C, the game layer and the host into the game's
native library, package the APK with the launcher and the shared libraries, sign it, and measure and profile it on a
device. See `README.md` for every tool.

## How it is used and tested

`tools/port.py` finds the game repository (`PORT_GAME_ROOT`, else the one holding this as `ext/android-port-build`)
and reads `android/game/build.json`, the manifest, `android/port.json`, `config/modules.json` and `local.json`.

```powershell
python ext/android-port-build/tools/build_apk.py                 # from the game repository: build/apk/<apk>
python ext/android-port-build/tools/build_android.py --shared    # the library only
python -m unittest tests.test_native_bundle tests.test_native_same_unit_calls tests.test_measure_frames tests.test_exe_icon tests.test_art_cache tests.test_check_imports tests.test_pad
```

A full build of a large game takes about 15 minutes: run it in the background. Objects are cached by content.

## Rules specific to the build tools

- **Game-neutral.** Anything about a game comes from the game repository (`build.json`, `tools/game_build.py`
  hooks); never add a game's names, addresses or file lists here.
- **Device tools never restart or reinstall the app** and take the device serial explicitly (`--serial`); they
  check that the installed APK matches the local receipt before using symbols. Keep both properties.
- **Signing**: release keys come only from `PORT_KEYSTORE*` or `local.json`; without them the local debug key is used.
  Never write key material into the repository or logs.
- **Versions**: the versionName comes from a `v*` tag on HEAD (or `--version`) and the versionCode is derived from it
  so it always rises; keep the formula in step with the launcher's `docs/UPDATES.md`.
- Keep the unstripped library next to the packaged one: crash symbolization and profiling depend on it.

## Rules for every change here

- **Name no game and no port.** This repository is shared by every port built on it. Code, comments, tests,
  examples and docs say "the game"; everything about a particular game lives in that game's repository. The only
  exceptions are the existing credits in `README.md` and `THIRD_PARTY_NOTICES.md`. Before committing, search the diff
  for the names of the games you know about.
- **It lives inside game repositories.** Game repositories hold this one as a git submodule at `ext/android-port-build`, and its
  tools find the game repository two folders up or at `PORT_GAME_ROOT`. Test a change from a game repository that
  holds it (the android-port-template, or a real port), and keep game-repository changes out of the same commit: commit
  inside the submodule, then the game commits the new pin separately.
- **Existing ports run on this code.** Every port pins this repository and picks up a change the next time it
  moves its pin, usually without re-reading the diff. A change made for one port must not break the others:
  - Keep the current behaviour by default. New behaviour is opted into from the game repository (a `port_game.h`
    hook or macro, a `build.json` or `port.json` key), unless it is a plain bug fix that every port wants.
  - Do not rename, remove or change the meaning of anything a game repository uses: hooks, macros, configuration
    keys and their defaults, tool names and flags, file paths and formats, saved settings. When that cannot be
    avoided, keep the old form working for a while, or write in the commit message exactly what each port must
    change when it moves its pin.
  - Check the change against every game repository on this machine that holds this one (the folders next to it
    with `ext/android-port-build`), not only the one you work in: build it there and run its tests with that port's
    `ext/android-port-build` checked out at your commit, then put its pin back. Do not commit, stash or switch branches in a
    port you only test; leave a port with uncommitted work alone and say so. Changes to threads, locks, waits or
    GPU synchronisation also need long device runs (the devkit's `try-changes` skill).
  - Say in the commit message, and to the user, which ports were checked and which were not.
- **Match the model to the change.** Load the devkit's `orchestrate` skill first. Design changes that every port's
  behaviour rests on (threads and locks, the guest CPU model, lifter passes, rendering and GPU synchronisation, file
  and settings formats) need an Opus session; say so when the session runs on a smaller model, and let the user
  switch. A small, bounded fix with its test fits Sonnet or the devkit's `port-builder` subagent. Before a port moves
  its pin to the change, have the `change-reviewer` subagent review the diff.
- **Publishing is the maintainer's call.** Commit locally; pushing to the shared repository, tags and releases happen
  only on request.
- Write documentation in plain English prose.

The architecture and pitfalls shared by every port, and agent skills for the whole workflow, are in
[android-port-devkit](https://github.com/Plastiquewind/android-port-devkit).
