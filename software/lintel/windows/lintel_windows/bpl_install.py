"""Offline, manifest-backed component installation using a single Brick change."""
from hashlib import sha256
import json
import re
import shutil

import windows_brick as brick
from windows_brick import Fault
from .bpl_ui import activity, label


def leaf(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][-A-Za-z0-9_. ]{0,150}", value):
        raise Fault("invalid_package_name")
    if value.endswith((" ", ".")) or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", value):
        raise Fault("invalid_package_name")
    return value


def read(ctx, parent, name, size=None):
    candidate = parent / name
    path = ctx.resolve(ctx.display(candidate), links=False)
    if path != candidate or path.is_symlink() or path.is_junction():
        raise Fault("linked_asset")
    return ctx.read(path, size or brick.LIMITS["file"])


def digest(data):
    return sha256(data).hexdigest()


def check_space(target, required):
    free = shutil.disk_usage(target if target.exists() else target.parent).free
    if required > free:
        raise Fault("insufficient_space", f"Need {required:,} bytes in the target tier. {free:,} available.")
    return free


class Plan:
    def __init__(self, program, node):
        self.program = program
        self.node = node
        self.components = set()
        self.target = None
        self.handle = None
        self.approved = False
        self.verified = False
        self.summary = []

    def add(self, component, destination):
        ctx = self.program.ctx
        target = ctx.resolve(destination, write=True, links=False)
        if self.target is not None and target != self.target:
            raise Fault("multiple_destinations")
        if target.parent == target or target.is_symlink() or target.is_junction():
            raise Fault("invalid_destination")
        self.target = target
        self.components.add(leaf(component))

    def verify(self):
        p, target = self.program, self.target
        if self.verified or target is None:
            raise Fault("invalid_plan")
        ctx = p.ctx
        ctx.begin()
        root = p.path.parent
        manifest = json.loads(read(ctx, root, "manifest.json", 1024*1024))
        if not isinstance(manifest, list) or not 1 <= len(manifest) <= 512:
            raise Fault("invalid_manifest")
        tx = brick.Change(ctx, "install package")
        index = target / ".bpl-installed.json"
        old = {}
        exists = index.exists()
        if exists:
            prior = read(ctx, target, index.name, 1024*1024)
            old = json.loads(prior)
            if not isinstance(old, dict):
                raise Fault("invalid_inventory")
        removing = "remove" in p.options
        if not target.exists() and not removing:
            tx.put(target, brick.DIRECTORY)
        inventory = {}
        found = set()
        seen = set()
        with activity(p.ui, "_verify", "Checking package files", len(manifest)):
            for record in manifest:
                if not isinstance(record, dict):
                    raise Fault("invalid_manifest")
                name = leaf(record.get("name"))
                component = leaf(record.get("package"))
                if name.casefold() in seen:
                    raise Fault("duplicate_destination")
                seen.add(name.casefold())
                if component in self.components:
                    found.add(component)
                    path = target / name
                    if removing:
                        if name in old and path.is_file():
                            observed = read(ctx, target, name)
                            if digest(observed) != old[name]:
                                raise Fault("modified_file", label(name))
                            tx.put(path, None, replace=True, observed=observed)
                    else:
                        data = read(ctx, root / "assets", name)
                        if digest(data) != record.get("sha256"):
                            raise Fault("checksum_mismatch", label(name))
                        observed = read(ctx, target, name) if path.exists() else None
                        if observed is not None:
                            if digest(observed) != old.get(name):
                                raise Fault("unowned_or_modified", label(name))
                        tx.put(path, data, replace=observed is not None, observed=observed)
                        inventory[name] = record["sha256"]
                p.ui.progress("advance", "_verify", name, 1)
        if found != self.components:
            raise Fault("missing_package")
        remaining = {name: h for name, h in old.items()
                     if name not in {r["name"] for r in manifest if r["package"] in found}}
        remaining.update(inventory)
        if remaining:
            tx.put(index, json.dumps(remaining, sort_keys=True).encode(), replace=exists,
                   observed=prior if exists else None)
        elif exists:
            tx.put(index, None, replace=True, observed=prior)
        ctx.verify()
        self.required = tx.size
        free = check_space(target, self.required)
        tx.finish(preview=True)
        self.verified = True
        self.summary = list(tx.describe())
        self.fingerprint = digest(brick.encode([ctx.display(target), sorted(found), removing, self.summary]))
        if self.summary:
            self.handle = tx.id
        p.ui.message("heading", "Review removal" if removing else "Review installation")
        p.ui.message("plan", f"Target tier   {ctx.display(target)}\nComponents    {', '.join(sorted(found))}\n"
                     f"Staging       {tx.size:,} bytes   {free:,} bytes available")
        for item in self.summary:
            p.ui.message("plan", f"{item['action']:10} {item['path']}")
        p.ui.message("plan", "Review ID   " + self.fingerprint if self.summary else "Already up to date")

    def review(self):
        if not self.verified:
            raise Fault("unverified_plan")
        p = self.program
        if p.preview or not self.handle:
            return "verify only"
        if "approve-plan=" + self.fingerprint in p.options:
            decision = "install"
        else:
            verb = "remove" if "remove" in p.options else "install"
            choices = ["cancel", "verify only", verb]
            if p.prompted:
                choices.insert(1, "back")
            decision = p.ui.ask("Apply these changes?", choices, "cancel")
        self.approved = decision in ("install", "remove")
        return "install" if self.approved else decision

    def apply(self):
        p = self.program
        if p.preview or not self.approved or not self.handle:
            raise Fault("review_required", status="needs_approval")
        self.approved = False
        check_space(self.target, self.required)
        with activity(p.ui, "_publish", "Publishing verified changes"):
            reply = p.engine.run("apply plan " + self.handle)
            if reply["status"] != "ok":
                raise Fault(reply["code"], status=reply["status"])
            change = reply["steps"][-1]["change"]
        p.ui.message("success", f"Committed {change}. To reverse, use undo change {change}.")

    def close(self):
        if self.handle:
            self.program.ctx.plans.pop(self.handle, None)
        self.handle = None
        self.approved = False
