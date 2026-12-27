"""Java libraries the launcher asks for: fetched by pin, shrunk to what the app uses, converted to dex files.

launcher.prepare() names a libraries.json when port.json opts into a feature that needs libraries; without one nothing
here runs and the APK stays as it was. The file holds the Maven repository, each artifact with its size and SHA-256,
the R8 rules for what the libraries reach by name ("keep") and the folder of their licenses. The jars are kept in
build/java-libraries/ of the game repository, and so is the result of R8, which takes about a minute, under a key made
of everything that goes into it.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request

R8 = "com.android.tools.r8.R8"
TRACE = "com.android.tools.r8.tracereferences.TraceReferences"


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    """The manifest with its paths resolved."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1:
        raise ValueError(f"{path}: unknown schema {data.get('schema')}")
    data["keep"] = path.parent / data["keep"]
    data["licenses"] = path.parent / data["licenses"]
    return data


def licenses(data):
    """The license files of the artifacts, each once."""
    files = sorted({data["licenses"] / item["license"] for item in data["artifacts"]})
    for path in files:
        if not path.is_file():
            raise ValueError(f"missing license {path}")
    return files


def _download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "java-libraries"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def fetch(data, cache, download=_download):
    """The artifacts' jars in cache, downloaded when absent or changed. Only bytes with the pinned hash are kept."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    jars = []
    for item in data["artifacts"]:
        group, name, version = item["artifact"].split(":")
        target = cache / f"{name}-{version}.jar"
        if not target.is_file() or digest(target) != item["sha256"]:
            url = f"{data['repository'].rstrip('/')}/{group.replace('.', '/')}/{name}/{version}/{target.name}"
            print(f"fetching {url}", flush=True)
            body = download(url)
            if len(body) != item["size"] or hashlib.sha256(body).hexdigest() != item["sha256"]:
                raise ValueError(f"{item['artifact']}: the download is not the pinned file")
            partial = target.with_suffix(".part")
            partial.write_bytes(body)
            os.replace(partial, target)
        jars.append(target)
    return jars


def _run(java, tool, main, *args):
    command = [str(java), "-Xmx3g", "-cp", str(tool), main, *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"{main} failed:\n{(result.stdout + result.stderr)[-6000:]}")


def shrink(jars, keep, app, java, r8, android, min_api, cache, classfile=False):
    """The libraries' dex files with only what the compiled classes in the jar app use and the rules in keep name.
    With classfile a jar for the PC instead, for tests of the shrunk libraries."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shrink-", dir=cache) as temporary:
        stage = Path(temporary)
        used = stage / "used.pro"
        _run(java, r8, TRACE, "--keep-rules", "--lib", android, *[x for jar in jars for x in ("--target", jar)],
             "--source", app, "--output", used)
        if classfile:   # android.jar has none of the classes that lambdas compile to; for dex files R8 replaces them
            with used.open("a", encoding="utf-8") as rules:
                rules.write("-dontwarn java.lang.invoke.**\n")
        key = hashlib.sha256(json.dumps([sorted((jar.name, digest(jar)) for jar in jars), digest(keep), digest(used), digest(r8),
                                         digest(android), str(min_api), classfile]).encode()).hexdigest()[:24]
        result = cache / f"shrunk-{key}"
        if not result.is_dir():
            print("shrinking the Java libraries with R8 (about a minute, kept for later builds)", flush=True)
            out = stage / "out"
            out.mkdir()
            target = out / "libraries.jar" if classfile else out
            _run(java, r8, R8, "--release", "--lib", android, *(["--classfile"] if classfile else ["--min-api", str(min_api)]),
                 "--pg-conf", keep, "--pg-conf", used, "--output", target, *jars)
            shutil.copyfile(used, out / "used.pro")
            os.replace(out, result)
        else:
            print("Java libraries: unchanged since an earlier build", flush=True)
    if classfile:
        return [result / "libraries.jar"]
    return sorted(result.glob("classes*.dex"), key=lambda path: (len(path.name), path.name))
