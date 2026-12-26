"""Manage private wheel-only environments and activate updates under a per-user lock."""

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from windows_brick import Change, Fault, persist, result
from .storage import APP, DATA, exclusive

ABI = f"cp{sys.version_info.major}{sys.version_info.minor}"
STORE = DATA / "python" / ABI
POINTER = STORE / "current.json"
PIP = APP / "tools/pip.whl"


def normalize(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,180}", name):
        raise Fault("invalid_module")
    return re.sub("[-_.]+", "-", name).lower()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def active():
    return json.loads(POINTER.read_bytes()) if POINTER.is_file() else {"generation": "base", "history": []}


def packages():
    return STORE / active()["generation"] / "site"


def index(path):
    return {p.relative_to(path).as_posix(): checksum(p) for p in path.rglob("*") if p.is_file()}


def metadata(name):
    import urllib.request

    url = "https://pypi.org/pypi/" + normalize(name) + "/json"
    with urllib.request.urlopen(url, timeout=15) as response:
        info = json.loads(response.read(16 * 1024**2))["info"]
        return {key: info.get(key) for key in ("name", "version", "summary", "license", "requires_python")}


def pip(*args):
    launcher = (
        "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')"
    )
    command = [
        sys.executable,
        "-I",
        "-B",
        "-S",
        "-c",
        launcher,
        str(PIP),
        "--isolated",
        "--disable-pip-version-check",
        "--no-input",
        "--no-cache-dir",
        *map(str, args),
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in ("SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
    }
    proc = subprocess.run(
        command,
        env=env,
        cwd=STORE,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=180,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode:
        raise Fault("resolution_failed", proc.stderr.decode("utf8", "replace")[-700:])


def activate(state, generation, operation):
    history = state["history"][-99:] + [dict(operation=operation, time=time.time(), generation=generation)]
    persist(POINTER, dict(generation=generation, previous=state["generation"], history=history))
    return dict(generation=generation, operation=operation)


def _operate(operation, fields, fd):
    import importlib.metadata

    STORE.mkdir(exist_ok=True, parents=True)
    state = active()
    current = STORE / state["generation"]
    baseline = current / "inventory.json"
    data = (
        json.loads(baseline.read_bytes())
        if baseline.exists()
        else dict(modules=[], files={}, wheels={}, pins=[])
    )
    rows = data["modules"]
    name = normalize(fields["name"]) if "name" in fields else None
    versions = {r["name"]: r["version"] for r in rows}
    pins = set(data["pins"])
    if operation in ("status", "check_modules"):
        ok = index(current / "site") == data["files"] and PIP.is_file()
        return dict(
            core=dict(
                version=sys.version.split()[0],
                implementation="cpython",
                architecture="amd64",
                abi=ABI,
                entrypoint=sys.executable,
                site_packages=str(packages()),
            ),
            health="healthy" if ok else "needs attention",
            ok=ok,
            problems=[] if ok else ["integrity mismatch"],
            managed_modules=len(rows),
            managed_files=len(data["files"]),
            generation=state["generation"],
            install_location=str(packages()),
            system_modules=0,
            native_libraries=sum(k.lower().endswith((".dll", ".pyd")) for k in data["files"]),
        )
    if operation == "history":
        return {"history": state["history"][-fields.get("limit", 50) :]}
    if operation == "list_modules":
        return {"modules": rows}
    if operation == "find_module":
        return metadata(name)
    if operation == "list_updates":
        updates = []
        for key, version in versions.items():
            latest = metadata(key)["version"]
            if latest != version:
                updates.append(dict(name=key, version=version, latest=latest, pinned=key in pins))
        return {"updates": updates}
    if operation == "export_lock":
        payload = json.dumps(
            dict(format=1, abi=ABI, wheels=data["wheels"], pins=sorted(pins)), sort_keys=True
        ).encode()
        return dict(content=base64.b64encode(payload).decode(), sha256=hashlib.sha256(payload).hexdigest())
    if operation == "restore_modules":
        if "previous" not in state:
            raise Fault("no_previous_generation")
        return activate(state, state["previous"], operation)
    if name and operation not in ("install_module",) and name not in versions:
        raise Fault("module_missing")
    if operation == "show_module":
        return {"modules": [r for r in rows if r["name"] == name]}
    if operation == "pin_module":
        pins.add(name)
    if operation in ("unpin_module", "remove_module"):
        pins.discard(name)
    if operation == "remove_module":
        del versions[name]
    if operation == "install_module":
        version = fields.get("version", "")
        if version and not re.fullmatch(r"[a-zA-Z0-9.+!-]{1,120}", version):
            raise Fault("invalid_version")
        if name in pins and version != versions[name]:
            raise Fault("module_pinned")
        versions[name] = version
    if operation in ("update_module", "update_modules"):
        for key in list(versions):
            if key not in pins and (not name or key == name):
                versions[key] = ""
    cache = STORE / "wheels"
    cache.mkdir(exist_ok=True)
    expected = None
    if operation == "apply_lock":
        os.lseek(fd, 0, 0)
        payload = os.read(fd, fields["size"])
        if hashlib.sha256(payload).hexdigest() != fields["sha256"]:
            raise Fault("stale_revision")
        lock = json.loads(payload)
        if lock.get("format") != 1 or lock.get("abi") != ABI or not isinstance(lock.get("wheels"), dict):
            raise Fault("incompatible_lock")
        expected = lock["wheels"]
        pins = {normalize(x) for x in lock["pins"]}
    elif operation in ("repair_modules", "pin_module", "unpin_module"):
        expected = data["wheels"]
    generation = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=STORE) as temp:
        base = Path(temp)
        stage = base / "new"
        site = stage / "site"
        site.mkdir(parents=True)
        pool = base / "pool"
        pool.mkdir()
        if expected is not None:
            for filename, sha in expected.items():
                if not re.fullmatch(r"[\w.+!-]+\.whl", filename) or not re.fullmatch("[a-f0-9]{64}", sha):
                    raise Fault("invalid_lock")
                src = cache / sha / filename
                if not src.exists():
                    project, version = filename.split("-")[:2]
                    pip(
                        "download",
                        "--only-binary=:all:",
                        "--no-deps",
                        "-d",
                        pool,
                        normalize(project) + "==" + version,
                    )
                    src = pool / filename
                if not src.is_file() or checksum(src) != sha:
                    raise Fault("invalid_lock")
                if src.parent != pool:
                    os.link(src, pool / filename)
        else:
            requests = []
            for key, version in versions.items():
                if operation == "install_wheel" and key == normalize(fields["filename"].split("-")[0]):
                    continue
                requests.append(key + ("==" + version if version else ""))
            if operation == "install_wheel":
                filename = fields["filename"]
                if not re.fullmatch(r"[\w.+!-]+\.whl", filename):
                    raise Fault("invalid_wheel")
                path = base / filename
                os.lseek(fd, 0, 0)
                with path.open("xb") as out:
                    while block := os.read(fd, 1024**2):
                        out.write(block)
                if checksum(path) != fields["sha256"]:
                    raise Fault("stale_revision")
                requests.append(path)
            if requests:
                links = [arg for sha in set(data["wheels"].values()) for arg in ("--find-links", cache / sha)]
                pip("download", "--only-binary=:all:", "-d", pool, *links, *requests)
        wheels = index(pool)
        if expected is not None and expected != wheels:
            raise Fault("invalid_lock")
        for filename, sha in wheels.items():
            dest = cache / sha / filename
            dest.parent.mkdir(exist_ok=True)
            if not dest.exists():
                os.link(pool / filename, dest)
            if checksum(dest) != sha:
                raise Fault("invalid_wheel")
        if wheels:
            pip(
                "install",
                "--target",
                site,
                "--no-index",
                "--no-compile",
                "--only-binary=:all:",
                *pool.iterdir(),
            )
        modules = []
        for dist in importlib.metadata.distributions(path=[str(site)]):
            key = normalize(dist.name)
            if operation == "remove_module" and key == name:
                raise Fault("module_in_use")
            modules.append(dict(name=key, version=dist.version, system=False, pinned=key in pins))
        persist(
            stage / "inventory.json",
            dict(files=index(site), modules=modules, wheels=wheels, pins=sorted(pins)),
        )
        stage.rename(STORE / generation)
    return activate(state, generation, operation)


# Serialized package operations


MUTATIONS = {
    "install python module": "install_module",
    "install python wheel": "install_wheel",
    "remove python module": "remove_module",
    "update python module": "update_module",
    "update python modules": "update_modules",
    "pin python module": "pin_module",
    "unpin python module": "unpin_module",
    "repair python modules": "repair_modules",
    "restore python modules": "restore_modules",
    "export python lock": "export_lock",
    "apply python lock": "apply_lock",
}
QUERIES = {"status", "history", "check_modules", "list_modules", "show_module", "find_module", "list_updates"}
ROOT = DATA / "python"


def configure():
    ROOT.mkdir(exist_ok=True, mode=0o700)


def operate(operation, fields=None, fd=None):
    if operation not in QUERIES | set(MUTATIONS.values()):
        raise Fault("unsupported_operation")
    with (ROOT / "manager.lock").open("ab") as channel:
        exclusive(channel)
        return _operate(operation, fields or {}, fd)


def query(operation, fields=None, **kwargs):
    data = operate(operation, fields)
    if operation == "status":
        data["authorization"] = "lintel user"
    return {"ok": True, "data": data}


def change(ctx, name, args):
    ctx.verify()
    operation = MUTATIONS[name]
    if operation == "export_lock":
        target = ctx.resolve(" ".join(args), write=True)
        response = operate(operation)
        content = base64.b64decode(response["content"], validate=True)
        if not content or hashlib.sha256(content).hexdigest() != response["sha256"]:
            raise Fault("invalid_lock")
        tx = Change(ctx, name)
        tx.put(target, content)
        return tx.finish()
    if operation in ("apply_lock", "install_wheel"):
        path = ctx.resolve(" ".join(args))
        with ctx.open(path) as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > (1024 * 1024 if operation == "apply_lock" else 512 * 1024 * 1024):
                raise Fault("file_too_large")
            fields = {"size": size, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}
            if operation == "install_wheel":
                fields["filename"] = path.name
            response = operate(operation, fields, stream.fileno())
    else:
        fields = {"name": args[0]} if args else {}
        if operation == "install_module" and len(args) == 3:
            fields["version"] = args[2]
        response = operate(operation, fields)
    return result([response], operation)
