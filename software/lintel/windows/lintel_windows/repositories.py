"""Inspect local Windows repositories through Git's stable plumbing commands."""

import os
import contextlib
import subprocess

import windows_brick as brick

from .files import pinned, translate
from .providers import result


@contextlib.contextmanager
def local_reads(exe, root):
    """Pin ordinary local metadata. Do not load project-defined helpers."""
    from .files import handle, check_handle, k

    meta = root / ".git"
    if not meta.is_dir():
        raise brick.Fault("unsupported_repository", "Use an ordinary local checkout.")
    with pinned(meta), contextlib.ExitStack() as stack:
        for key in ("commondir", "config.worktree", "objects/info/alternates", "objects/info/http-alternates"):
            if os.path.lexists(meta / key):
                raise brick.Fault("unsupported_repository", "External or shared Git metadata is unsupported.")
        for key in ("objects", "refs", "HEAD", "index", "packed-refs"):
            if os.path.lexists(meta / key):
                stack.enter_context(pinned(meta / key))
        config = meta / "config"
        h = handle(config, 0x80, share=1)
        stack.callback(k.CloseHandle, h)
        check_handle(h)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
        keys = subprocess.run([str(exe), "config", "--file", str(config), "--no-includes",
                               "--name-only", "--list", "-z"], cwd=root, env=env, timeout=10,
                              stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if keys.returncode or any(key.startswith((b"include.", b"includeif.", b"filter.", b"core.worktree",
                b"core.attributesfile", b"core.excludesfile", b"extensions.worktreeconfig", b"diff.external"))
                for key in keys.stdout.lower().split(b"\0")):
            raise brick.Fault("unsupported_repository", "Check Git configuration for external helpers or paths.")
        yield env


def inspect(exe, volumes, req):
    number, _, path = translate(volumes, req["path"])
    _, _, workspace = translate(volumes, req["cwd"])
    if not path.is_relative_to(workspace):
        raise PermissionError()
    root = path if path.is_dir() else path.parent
    while root.is_relative_to(workspace) and not (root / ".git").exists():
        if root == root.parent:
            break
        root = root.parent
    if not root.is_relative_to(workspace) or not (root / ".git").exists():
        raise brick.Fault("not_a_repository")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_LAZY_FETCH="1",
        GIT_LITERAL_PATHSPECS="1",
        GIT_PAGER="cat",
        GIT_CEILING_DIRECTORIES=str(root.parent),
    )

    def git(*args, optional=False):
        cmd = [
            str(exe),
            "--no-pager",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=NUL",
            "-c",
            "submodule.recurse=false",
            *args,
        ]
        out = subprocess.run(
            cmd,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if out.returncode and not (optional and out.returncode == 1):
            raise brick.Fault("git_failed", out.stderr[:512].decode("utf8", "replace"))
        if len(out.stdout) > brick.LIMITS["output"]:
            raise brick.Fault("limit_exceeded")
        return out.stdout.decode("utf-8", "replace")

    def differences(requests):
        # Batch only paths whose exact header can be checked. Quoted names,
        # unusual Git configuration and ambiguous headers use single-file Git.
        import re

        options = ("diff", "--no-ext-diff", "--no-textconv", "--no-color")

        def batch(chunk, cached):
            paths = [path for path, _ in chunk]
            args = (*options, *(["--cached"] if cached else []), "--")
            if len(paths) > 1:
                try:
                    raw = git(*args, *paths)
                except brick.Fault as error:
                    if error.code != "limit_exceeded":
                        raise
                else:
                    pieces = re.split(r"(?m)(?=^diff --git )", raw)
                    mapped = {part.partition("\n")[0]: part for part in pieces if part}
                    headers = [f"diff --git a/{p} b/{p}" for p in paths]
                    if len(pieces) == len(paths) + 1 and set(headers) == mapped.keys():
                        return [mapped[h] for h in headers]
            return [git(*args, path) for path in paths]

        for cached in (False, True):
            pending = [(p, row) for p, row, index in requests if index == cached]
            start = 0
            while start < len(pending):
                stop = start + 1
                size = len(pending[start][0])
                while stop < min(len(pending), start + 32) and size + len(pending[stop][0]) < 7000:
                    size += len(pending[stop][0])
                    stop += 1
                chunk = pending[start:stop]
                for (_, row), diff in zip(chunk, batch(chunk, cached), strict=True):
                    if len(diff) > 262144:
                        raise brick.Fault("diff_limit")
                    if "Binary files " in diff:
                        row["binary"] = True
                    else:
                        row["diff"] = diff[diff.index("--- ") :] if "--- " in diff else ""
                start = stop

    def head():
        return git("rev-parse", "--verify", "--quiet", "HEAD", optional=True).strip()

    with pinned(root), pinned(root / ".git"), contextlib.ExitStack() as stack:
        if req.get("connector"):
            env.update(stack.enter_context(local_reads(exe, root)))
        name = req["name"]
        before = head()
        if name == "show history of":
            rows = []
            if before:
                tail = ["--", path.relative_to(root).as_posix()] if path != root else []
                raw = git(
                    "log",
                    "--first-parent",
                    "--no-show-signature",
                    "--no-decorate",
                    "--format=%H%x00%P%x00%B",
                    "-z",
                    "--max-count=100001",
                    before,
                    *tail,
                )
                parts = raw.split("\0")
                if parts[-1] or (len(parts) - 1) % 3:
                    raise brick.Fault("invalid_history")
                if len(parts) > 300001:
                    raise brick.Fault("limit_exceeded")
                for i in range(0, len(parts) - 1, 3):
                    rows.append(
                        dict(
                            commit=parts[i],
                            parents=parts[i + 1].split(),
                            message=parts[i + 2].rstrip(),
                        )
                    )
            answer = result(rows, "history", traversal="first_parent")
        elif name == "show branches in":
            rows = []
            for entry in git(
                "for-each-ref",
                "--format=%(refname:strip=2)%00%(objectname)%00%(HEAD)",
                "refs/heads",
            ).splitlines():
                label, commit, current = entry.split("\0")
                rows.append(dict(name=label, current=current == "*", commit=commit))
            answer = result(rows)
        elif name == "show conflicts in":
            rows = []
            for line in git("ls-files", "--unmerged", "-z").split("\0")[:-1]:
                info, file = line.split("\t", 1)
                mode, oid, stage = info.split()
                rows.append(dict(path=file, stage=int(stage), object=oid))
            answer = result(rows)
        else:
            rows = []
            staged = name == "show staged changes in"
            requests = []
            changes = git(
                "status",
                "--porcelain=v1",
                "-z",
                "--no-renames",
                "--ignore-submodules=all",
                "--untracked-files=all",
            )
            for item in changes.split("\0")[:-1]:
                x, y, file = item[0], item[1], item[3:]
                if staged and x in (" ", "?"):
                    continue
                flag = x if staged or y == " " else y
                state = {"?": "untracked", "D": "deleted", "A": "added"}.get(flag, "modified")
                row = dict(
                    path=file,
                    state=state,
                    staged=x not in (" ", "?"),
                    unstaged=not staged and y != " ",
                )
                if name == "show difference in":
                    if "file" in req["args"] and file != req["args"]["file"]:
                        continue
                    if flag == "?":
                        import difflib

                        target = root / file
                        with pinned(target):
                            if target.stat().st_size > 262144:
                                raise brick.Fault("diff_limit")
                            try:
                                text = target.read_bytes().decode()
                                row["diff"] = "".join(
                                    difflib.unified_diff(
                                        [],
                                        text.splitlines(True),
                                        "a/" + file,
                                        "b/" + file,
                                    )
                                )
                            except UnicodeError:
                                row["binary"] = True
                    else:
                        requests.append((file, row, y == " "))
                rows.append(row)
            differences(requests)
            answer = result(sorted(rows, key=lambda row: row["path"]), "changes")
        if before != head():
            raise brick.Fault("stale_revision")
        return answer


def transfer(exe, volumes, req, approval):
    """A single explicit local-repository grant. No implicit origin or forced ref updates."""
    import re

    action = req["name"]
    _, _, root = translate(volumes, req["path"])
    _, _, workspace = translate(volumes, req["cwd"])
    label = req["args"].get("branch", approval.get("branch", ""))
    oid = approval.get("commit", "")
    if (
        not root.is_relative_to(workspace)
        or approval.get("path") != req["path"]
        or action != approval.get("action")
        or label != approval.get("branch")
        or not re.fullmatch(r"[A-Za-z0-9][\w./-]*", label)
        or not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", oid)
    ):
        raise brick.Fault("approval_required", status="denied")
    import contextlib
    import urllib.parse

    destination = approval.get("destination", "")
    network = destination.startswith("https://")
    if network:
        parsed = urllib.parse.urlsplit(destination)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
            or parsed.query
            or "\\" in destination
            or any(c.isspace() or ord(c) < 32 for c in destination)
        ):
            raise PermissionError()
    else:
        _, _, destination = translate(volumes, destination)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https" if network else "file",
        GIT_NO_LAZY_FETCH="1",
    )

    def run(*args):
        try:
            return execute(*args)
        except subprocess.TimeoutExpired as exc:
            if args[0] in ("fetch", "push"):
                raise brick.Fault("outcome_unknown", status="partial") from exc
            raise brick.Fault("timed_out", status="timed_out") from exc

    def execute(*args):
        p = subprocess.run(
            [
                exe,
                "-c",
                "core.hooksPath=NUL",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "http.followRedirects=false",
                "-c",
                "credential.interactive=false",
                "-c",
                "protocol.ext.allow=never",
                *args,
            ],
            cwd=root,
            env=env,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        if p.returncode:
            if network and args[0] == "push":
                raise brick.Fault("outcome_unknown", status="partial")
            raise brick.Fault("git_failed", p.stderr.decode(errors="replace")[:512])
        return p.stdout.decode().strip()

    with pinned(root / ".git"), contextlib.nullcontext() if network else pinned(destination):
        ref = "refs/heads/" + label
        run("check-ref-format", ref)
        if run("rev-parse", "--verify", ref) != oid:
            raise brick.Fault("stale_revision")
        if not req["args"].get("preview"):
            if run("ls-remote", "--get-url", "--", str(destination)) != str(destination):
                raise brick.Fault("remote_redirect", status="denied")
            if action == "publish branch":
                run(
                    "push",
                    "--no-verify",
                    "--no-follow-tags",
                    "--",
                    str(destination),
                    oid + ":" + ref,
                )
            else:
                run(
                    "fetch",
                    "--no-tags",
                    "--no-recurse-submodules",
                    "--",
                    str(destination),
                    ref,
                )
        return result(
            [
                dict(
                    path=req["path"],
                    branch=label,
                    commit=oid,
                    destination=approval["destination"],
                )
            ],
            "preview" if req["args"].get("preview") else "completed",
            external=True,
        )


def mutate(exe, volumes, req, grant):
    """One explicit, state-bound Git operation in a trusted local checkout."""
    import hashlib
    import re

    action, args = req["name"], req["args"]
    if (
        action != grant.get("action")
        or req["path"] != grant.get("path")
        or req["cwd"] != grant.get("workspace")
        or not grant.get("commit")
    ):
        raise brick.Fault("approval_required", status="denied")
    _, _, path = translate(volumes, req["path"])
    _, _, root = translate(volumes, req["cwd"])
    if not path.is_relative_to(root) or not (root / ".git").is_dir():
        raise PermissionError()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_LITERAL_PATHSPECS="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_LAZY_FETCH="1",
    )

    def run(*command):
        proc = subprocess.run(
            [
                exe,
                "-c",
                "core.hooksPath=NUL",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "submodule.recurse=false",
                "-c",
                "commit.gpgSign=false",
                *command,
            ],
            env=env,
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
        )
        if proc.returncode:
            raise brick.Fault("git_failed", proc.stderr.decode(errors="replace")[:512])
        return proc.stdout.decode().strip()

    def index():
        file = root / ".git/index"
        if not file.exists():
            return "absent"
        with pinned(file), file.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    with pinned(root / ".git"):
        before = run("rev-parse", "--verify", "HEAD")
        if before != grant["commit"] or grant.get("index") != index():
            raise brick.Fault("stale_revision")
        if action in ("stage", "unstage"):
            file = path.relative_to(root).as_posix()
            if file == "." or ".git" in file.lower().split("/"):
                raise PermissionError()
            with pinned(path) if path.exists() else pinned(path.parent):
                if action == "stage":
                    if not path.is_file():
                        raise PermissionError()
                    with path.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != grant.get("sha256"):
                            raise brick.Fault("stale_revision")
                    run("add", "--", file)
                else:
                    run("restore", "--staged", "--", file)
        elif path != root:
            raise PermissionError()
        elif action in ("create branch", "switch to branch"):
            label = args["branch"]
            if label != grant.get("branch") or not re.fullmatch(r"[A-Za-z0-9][\w./-]*", label):
                raise PermissionError()
            run("check-ref-format", "refs/heads/" + label)
            if action == "create branch":
                run("branch", "--no-track", label, before)
            else:
                if run("rev-parse", "--verify", "refs/heads/" + label) != grant.get("target"):
                    raise brick.Fault("stale_revision")
                run("switch", "--no-guess", label)
        elif action == "commit staged changes in" and args["message"] == grant.get("message"):
            run("commit", "--no-verify", "-m", args["message"])
        else:
            raise PermissionError()
        return result(
            [
                dict(
                    path=req["path"],
                    action=action,
                    before=before,
                    commit=run("rev-parse", "HEAD"),
                    index=index(),
                )
            ],
            "completed",
            external=True,
            reversible=False,
        )
