"""Use the One OS package manager with a per-user, independent package store."""

import base64
import fcntl
import hashlib
import os

from brickcore.context import Fault, result
from brickcore.journal import Change
from volumes import DATA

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
    # Point every mutable directory at Linux storage. User packages are
    # visible to an explicitly run program, never on the shell's import path.
    ROOT.mkdir(exist_ok=True, mode=0o700)
    targets = {
        "SITE_PACKAGES": "site-packages",
        "BIN": "bin",
        "MANAGEMENT_ROOT": "manager",
        "CATALOGUE": "catalogue",
    }
    for key, relative in targets.items():
        folder = ROOT / relative
        folder.mkdir(exist_ok=True, mode=0o700)
        os.environ["T1OS_PYTHON_" + key] = str(folder)
    os.environ["T1OS_PYTHON_IMAGE_CATALOGUE"] = "/the one/software/python/lib/python3.14/site-packages"


def operate(operation, fields=None, fd=None):
    from python import python as manager

    if operation not in QUERIES | set(MUTATIONS.values()):
        raise Fault("unsupported_operation")
    method = getattr(manager, "op_" + operation)
    with (ROOT / "manager.lock").open("ab") as channel:
        fcntl.flock(channel, fcntl.LOCK_EX)
        try:
            manager.ensure_store()
            if operation in ("install_wheel", "apply_lock"):
                return method(fields, fd)
            return method(fields or {})
        except manager.ManagerError as error:
            raise Fault(error.code, str(error)) from None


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
