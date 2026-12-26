"""Finds the functions the lifted modules import that nothing implements: neither a lifted module's export, nor the
host, nor the game layer. Such an import binds to a stub that stops the game when it is called, which may be hours
into it. The list of what is implemented comes from the linked library itself (its void_shims section), so shims made
by macros of the game layer count as well.

A port turns the check on with android/game/missing_imports.json, which gives the reason why each missing function
may stay missing:

  {"groups": [{"reason": "Direct3D 10 renderer: the port runs the Direct3D 9 one",
               "functions": ["d3d10.dll!D3D10CreateDevice", "dsound.dll!#11"]}]}

build_android.py --shared then fails on a missing function that is not listed. Entries that no longer apply are
reported as warnings. A game-layer shim that only forwards to another counts as implemented. Functions looked up by name at run time (GetProcAddress) are not covered: those answer NULL, as
on a Windows without them.

usage: python ext/android-port-build/tools/check_imports.py [--library build/android/lib<library>.so] [--list]
"""
import argparse
import bisect
import json
from pathlib import Path
import re
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import port

LIST = port.GAME / "android/game/missing_imports.json"
R_AARCH64_RELATIVE = 1027


class Library:
    """The parts of a 64-bit little-endian ELF library the check reads: symbols, and data with its pointers."""

    def __init__(self, path):
        self.data = data = Path(path).read_bytes()
        if data[:6] != b"\x7fELF\x02\x01":
            raise ValueError(f"{path}: not a 64-bit little-endian ELF file")
        offset, = struct.unpack_from("<Q", data, 0x28)
        size, count, names = struct.unpack_from("<HHH", data, 0x3A)
        headers = [struct.unpack_from("<IIQQQQIIQQ", data, offset + i * size) for i in range(count)]
        strings = headers[names][4]
        self.sections = {self._text(strings + h[0]): h for h in headers}
        # Address ranges with bytes in the file (SHF_ALLOC, not SHT_NOBITS).
        self.ranges = sorted((h[3], h[3] + h[5], h[4]) for h in headers if h[2] & 2 and h[1] != 8 and h[5])
        self.starts = [r[0] for r in self.ranges]
        self.pointers = {}
        table = self.sections.get(".rela.dyn")
        if table:
            for where, info, addend in struct.iter_unpack("<QQq", data[table[4]:table[4] + table[5]]):
                if info & 0xFFFFFFFF == R_AARCH64_RELATIVE:
                    self.pointers[where] = addend
        if ".relr.dyn" in self.sections:
            raise ValueError(f"{path}: packed relocations (.relr.dyn) are not supported")
        if ".symtab" not in self.sections:
            raise ValueError(f"{path}: no symbol table; check the unstripped library")

    def _text(self, offset):
        return self.data[offset:self.data.index(b"\0", offset)].decode("utf-8", "replace")

    def _offset(self, address):
        i = bisect.bisect_right(self.starts, address) - 1
        if i < 0 or address >= self.ranges[i][1]:
            raise ValueError(f"address {address:#x} is not in the file")
        return self.ranges[i][2] + address - self.ranges[i][0]

    def number(self, address, width=8):
        offset = self._offset(address)
        return int.from_bytes(self.data[offset:offset + width], "little")

    def string(self, address):
        """The C string a pointer at address names, None for a null pointer."""
        target = self.pointers.get(address) or self.number(address)
        return self._text(self._offset(target)) if target else None

    def symbol(self, wanted):
        table = self.sections[".symtab"]
        strings = self.data_section(".strtab")
        for name, _, _, section, value, _ in struct.iter_unpack("<IBBHQQ", self.data[table[4]:table[4] + table[5]]):
            if section and strings.startswith(wanted.encode() + b"\0", name):
                return value
        raise ValueError(f"the library has no symbol {wanted}")

    def data_section(self, name):
        header = self.sections[name]
        return self.data[header[4]:header[4] + header[5]]


def shims(library):
    """{(dll, name or ordinal)} of every function the host and the game layer implement."""
    if "void_shims" not in library.sections:
        raise ValueError("the library has no void_shims section")
    header, found = library.sections["void_shims"], set()
    for address in range(header[3], header[3] + header[5], 32):   # void_shim: dll, name, ordinal, function
        dll = library.string(address).lower()
        name, ordinal = library.string(address + 8), library.number(address + 16, 4)
        if name:
            found.add((dll, name))
        if ordinal:
            found.add((dll, ordinal))
    return found


def aliases(library):
    count = library.number(library.symbol("port_game_dll_alias_count"))
    table = library.symbol("port_game_dll_aliases") if count else 0
    return {library.string(table + 16 * i).lower(): library.string(table + 16 * i + 8).lower() for i in range(count)}


def implemented(found, dll, name):
    """The rules of the host's void_shim_find (host/pe.c), its fallbacks between D3DX versions included. A fallback
    added there and not here makes the check fail, never pass."""
    if (dll, name) in found:
        return True
    if dll == "d3dx9_35.dll" and name in ("D3DXCompileShader", "D3DXDisassembleShader"):
        return ("d3dx9_25.dll", name) in found
    if dll == "d3dx9_43.dll" and isinstance(name, str):
        return implemented(found, "d3dx9_25.dll", name) or implemented(found, "d3dx9_35.dll", name)
    if name == "D3DXMatrixInverse" and dll in ("d3dx9_35.dll", "d3dx10_35.dll"):
        return ("d3dx9_25.dll", name) in found
    return False


def key(dll, name):
    return f"{dll}!{name}" if isinstance(name, str) else f"{dll}!#{name}"


def module_name(name):
    """A module's name as the loader compares it: "Engine" is "engine.dll"."""
    name = name.lower()
    return name if "." in name else name + ".dll"


def images(generated):
    """[(module name, imports, exports, optional)] of the lifted modules; imports are (dll, name or ordinal)."""
    import pefile
    result = []
    modules = re.findall(r'^\s*\{\s*"([^"]+)",\s*"([^"]+)"([^}]*)\}', (generated / "modules.inc").read_text(), re.M)
    if not modules:
        raise SystemExit(f"{generated / 'modules.inc'}: no modules")
    for name, file, rest in modules:   # rest: , base, exe, optional
        with pefile.PE(str(generated / "input" / file), fast_load=True) as pe:
            pe.parse_data_directories([pefile.DIRECTORY_ENTRY[d] for d in (
                "IMAGE_DIRECTORY_ENTRY_EXPORT", "IMAGE_DIRECTORY_ENTRY_IMPORT", "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT")])
            imports = [(entry.dll.decode("latin-1").lower(), item.name.decode("latin-1") if item.name else item.ordinal)
                       for table in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
                       for entry in getattr(pe, table, []) for item in entry.imports]
            exports = set()
            for item in getattr(getattr(pe, "DIRECTORY_ENTRY_EXPORT", None), "symbols", []):
                if item.address and not item.forwarder:
                    exports.add(item.ordinal)
                    if item.name:
                        exports.add(item.name.decode("latin-1"))
        result.append((module_name(name), imports, exports, rest.split(",")[-1].strip() == "1"))
    return result


def missing(modules, found, alias):
    """{function: modules that import it} of the imports nothing implements."""
    lifted, result = {name: (names, optional) for name, _, names, optional in modules}, {}
    for module, imports, *_ in modules:
        for dll, name in imports:
            exports, optional = lifted.get(module_name(alias.get(dll, dll)), (None, True))
            # An optional module may not be installed: its imports then go to the host.
            if (exports is not None and name not in exports) or (optional and not implemented(found, dll, name)):
                result.setdefault(key(dll, name), set()).add(module)
    return result


def reasons(path):
    """{function: reason} from a port's list; a function without a reason, or listed twice, is an error."""
    try:
        groups = json.loads(Path(path).read_text(encoding="utf-8"))["groups"]
        result = {}
        for group in groups:
            reason = group["reason"]
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"no reason for {', '.join(group['functions'])}")
            for function in group["functions"]:
                dll, mark, name = function.partition("!")
                if not (dll and mark and name) or "*" in function:
                    raise ValueError(f"{function!r} is not dll!function")
                function = f"{dll.lower()}!{name}"
                if function in result:
                    raise ValueError(f"{function} is listed twice")
                result[function] = reason
        return result
    except (KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"{path}: {error if isinstance(error, ValueError) else 'needs groups with reason and functions'}")


def check(library, generated, path=LIST):
    """(text to print, functions missing without a reason). Without a list there is nothing to fail on."""
    if not Path(path).is_file():
        return f"imports: not checked (no {Path(path).name})", {}
    listed, linked = reasons(path), Library(library)
    absent = missing(images(Path(generated)), shims(linked), aliases(linked))
    lines = [f"imports: warning: {name} is listed but no longer missing" for name in sorted(set(listed) - set(absent))]
    unlisted = {name: absent[name] for name in sorted(absent) if name not in listed}
    lines += [f"imports: MISSING {name} (used by {', '.join(sorted(users))})" for name, users in unlisted.items()]
    lines.append(f"imports: {len(absent)} missing functions, {len(absent) - len(unlisted)} with a reason, "
                 f"{len(unlisted)} without")
    return "\n".join(lines), unlisted


HELP = ("Each stops the game when it is called. Implement it in the host or the game layer, or give the reason why the "
        "game never calls it in android/game/missing_imports.json.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, default=port.GAME / "build/android" / port.LIBRARY_FILE)
    parser.add_argument("--generated", type=Path, default=port.GAME / "generated")
    parser.add_argument("--list", action="store_true", help="Print every missing function, listed or not")
    args = parser.parse_args()
    if args.list:
        linked = Library(args.library)
        for name, users in sorted(missing(images(args.generated), shims(linked), aliases(linked)).items()):
            print(f"{name}  ({', '.join(sorted(users))})")
        return
    text, unlisted = check(args.library, args.generated)
    print(text)
    if unlisted:
        raise SystemExit(HELP)


if __name__ == "__main__":
    main()
