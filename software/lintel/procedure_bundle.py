"""Build a self-extracting procedure with the offline Lintel runtime. Requires supported Windows Python."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

# Keep this small launcher independent of the user's PATH after Python starts.
ENTRY = '''import hashlib, json, os, subprocess, sys, tempfile, zipfile
from pathlib import Path

def main():
    with tempfile.TemporaryDirectory(prefix="Lintel-Lab-Bundle-") as tmp, zipfile.ZipFile(sys.argv[0]) as package:
        root = Path(tmp)
        raw = package.read("bundle.json")
        if hashlib.sha256(raw).hexdigest() != EXPECTED:
            raise ValueError("Changed bundle index")
        index = json.loads(raw)
        for name, digest in index["files"].items():
            payload = package.read(name)
            if hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError("Changed payload " + name)
            path = root / name
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Invalid payload path")
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(payload)
        subprocess.run([sys.executable, "-I", "-B", root / "LintelSetup.pyz", "--lab", root],
                       stdout=subprocess.DEVNULL, check=True)
        exe = root / "bin/lintel.exe"
        script = root / "procedure" / index["entry"]
        host = []
        args = sys.argv[1:]
        while args and (args[0] in ("--plan", "--desktop", "--events", "--unattended", "--remove",
                                    "--quiet", "--plain", "--no-progress", "--describe")
                        or args[0].startswith(("--approve-plan=", "--answers="))):
            host.append(args.pop(0))
        return subprocess.call([exe, "--local", *host, "--file", script, *args],
                               env=dict(os.environ, LINTEL_NO_BROKER="1"))

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        print("Procedure bundle failed -", error, file=sys.stderr)
        sys.exit(2)
'''


def bundle(installer, entry, includes, output):
    if entry.suffix.lower() != ".bpl" or output.suffix.lower() not in (".exe", ".pyz"):
        raise ValueError("Choose a .bpl entry and a new .exe or .pyz output.")
    root = entry.resolve().parent
    paths = {"LintelSetup.pyz": installer}
    names = set()
    for path in [entry, *includes]:
        relative = path.absolute().relative_to(root)
        if ".." in relative.parts or path.resolve() != root / relative or not path.is_file():
            raise ValueError("Include only ordinary files in the entry tier.")
        member = "procedure/" + relative.as_posix()
        if member.casefold() in names:
            raise ValueError("Duplicate bundle entry")
        names.add(member.casefold())
        paths[member] = path
    payload = {name: path.read_bytes() for name, path in paths.items()}
    index = json.dumps(dict(version=1, entry=entry.name,
                            files={key: sha256(data).hexdigest() for key, data in payload.items()}),
                       sort_keys=True).encode()
    main = ("EXPECTED = " + repr(sha256(index).hexdigest()) + "\n" + ENTRY).encode()
    with zipfile.ZipFile(installer) as archive:
        stub = archive.read("launcher.bin") + b"#!python.exe -I -B\n"
    # The Windows launcher locates its shebang using ZIP-relative offsets.
    data = BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, content in payload.items():
            package.writestr(name, content)
        package.writestr("bundle.json", index)
        package.writestr("__main__.py", main)
    with output.open("xb") as stream:
        if output.suffix.lower() == ".exe":
            stream.write(stub)
        stream.write(data.getbuffer())
    return sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("entry", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("include", nargs="*", type=Path)
    cli.add_argument("--installer", type=Path, default=Path(__file__).parent / "dist/LintelSetup.pyz")
    args = cli.parse_args()
    from build import inspect
    inspect(args.installer)
    print(bundle(args.installer, args.entry, args.include, args.output))
