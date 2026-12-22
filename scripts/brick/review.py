"""Example AI boundary for a single file transfer or a dependent creation.

Keep the request, authenticated connection and decision in the calling application.
A model can propose a typed call. It has no access to this client's approval step.
The caller obtains all required values from its own trusted context.
"""

import hashlib
import re
from dataclasses import dataclass, field

from client import checked, require

ACTIONS = ("files.copy", "files.move", "files.rename")


class ClarificationRequired(ValueError):
    """The caller has insufficient trusted information to offer the operation."""


class OutsideRequest(ValueError):
    """The proposal falls outside this specific request."""


def literal(name):
    return name not in (".", "..") and not any(c in name for c in "/\\\0\n\r\t")


def plan_identity(step, action):
    require(
        step.get("id") == action
        and step.get("status") == "ok"
        and step.get("code") == "preview"
        and re.fullmatch(r"P[0-9a-f]{16}", step.get("plan") or "")
        and re.fullmatch(r"[0-9a-f]{64}", step.get("digest") or ""),
        "Invalid plan identity",
    )


@dataclass(frozen=True)
class NewFile:
    """Enter a specified direct child, then propose a single new empty file there."""

    start: str
    tier: str
    name: str

    def __post_init__(self):
        if not all(isinstance(s, str) and s for s in (self.start, self.tier, self.name)):
            raise ClarificationRequired("Confirm the starting tier, child tier and new file name first.")
        if not re.fullmatch(r"[0-9]+/.*", self.start) or not all(map(literal, (self.tier, self.name))):
            raise OutsideRequest("Supply the current Brick tier and two literal names.")

    @property
    def cwd(self):
        return self.start.rstrip("/") + "/" + self.tier

    def call(self):
        return {
            "steps": [
                {"id": "files.change_tier", "args": {"path": self.tier}, "link": "start"},
                {"id": "files.create", "args": {"path": self.name}, "link": "then"},
            ]
        }

    def check(self, proposal):
        if proposal == "ASK":
            raise ClarificationRequired("The proposal asks for clarification.")
        if proposal != self.call():
            raise OutsideRequest("Enter the selected tier and create the selected file only on success.")

    def preview(self, client, proposal):
        """A successful navigation changes the session tier. Only the file creation is pending."""
        self.check(proposal)
        call = self.call()
        call["steps"][1]["args"]["preview"] = True
        response = checked(client.call(call, cwd=self.start))
        require(
            response.get("complete")
            and response.get("code") == "preview"
            and response.get("cwd") == self.cwd
            and len(response["steps"]) == 2,
            "Missing dependent preview",
        )
        enter, create = response["steps"]
        require(
            enter.get("id") == "files.change_tier"
            and enter.get("status") == "ok"
            and enter.get("code") == "changed_tier",
            "Unexpected navigation",
        )
        plan_identity(create, "files.create")
        empty = hashlib.sha256(b"").hexdigest()
        target = self.cwd + "/" + self.name
        require(
            create.get("targets") == 1
            and response["items"] == [{"path": target, "action": "create", "before": None, "after": empty}],
            "Unexpected creation target or content",
        )
        return Review(self, create["digest"], create["plan"], empty, client)


@dataclass(frozen=True)
class Transfer:
    """Two literal names in one existing tier, with no wildcard or optional clauses."""

    cwd: str
    action: str
    source: str
    destination: str

    def __post_init__(self):
        if not all(isinstance(s, str) and s for s in (self.cwd, self.action, self.source, self.destination)):
            raise ClarificationRequired("Confirm the tier, action, source and destination first.")
        if self.action not in ACTIONS or self.source == self.destination:
            raise OutsideRequest("Choose a single-file transfer and a different destination.")
        if not re.fullmatch(r"[0-9]+/.*", self.cwd) or not all(map(literal, (self.source, self.destination))):
            raise OutsideRequest("Supply the current Brick tier and two literal file names.")

    def call(self):
        return {"id": self.action, "args": {"source": self.source, "destination": self.destination}}

    def schema(self):
        """The proposed action is optional. ASK never sends a request."""
        return {"enum": [self.call(), "ASK"]}

    def check(self, proposal):
        if proposal == "ASK":
            raise ClarificationRequired("The proposal asks for clarification.")
        if proposal != self.call():
            raise OutsideRequest("The proposed action, arguments or paths differ from the request.")

    def preview(self, client, proposal):
        """Reject any disagreement before touching the transport. Send only trusted fields."""
        self.check(proposal)
        call = self.call()
        call["args"]["preview"] = True
        response = checked(client.call(call, cwd=self.cwd))
        require(
            response.get("complete") and response.get("code") == "preview" and len(response["steps"]) == 1,
            "Missing transfer preview",
        )
        step = response["steps"][0]
        plan_identity(step, self.action)
        root = self.cwd.rstrip("/") + "/"
        source, target = root + self.source, root + self.destination
        expected = [("create", target, source)]
        if self.action != "files.copy":
            expected.append(("remove", source, None))
        observed = [(r.get("action"), r.get("path"), r.get("source")) for r in response["items"]]
        require(
            observed == expected and step.get("targets") == len(expected),
            "Unexpected resolved transfer paths",
        )
        require(
            re.fullmatch(r"[0-9a-f]{64}", response["items"][0].get("after") or ""), "Missing content digest"
        )
        return Review(self, step["digest"], step["plan"], response["items"][0]["after"], client)


@dataclass(frozen=True)
class Review:
    request: Transfer | NewFile
    digest: str
    plan: str
    content_sha256: str
    _connection: object = field(repr=False)

    def discard(self):
        return checked(
            self._connection.call(
                {"id": "files.discard_plan", "args": {"target": self.plan}}, cwd=self.request.cwd
            )
        )

    def apply(self, approved_digest, *, key):
        """Only call after the user or an independent policy approves this exact review."""
        if not approved_digest or approved_digest != self.digest:
            raise OutsideRequest("The approval belongs to a different preview.")
        return checked(
            self._connection.call(
                {"id": "files.apply_plan", "args": {"target": self.plan}}, cwd=self.request.cwd, key=key
            )
        )
