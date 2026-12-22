"""Resolve a model's short English answer locally. Only the caller supplies executable choices.

Use the parser from the same T1OS checkout as the remote session. This sample
does not need a model, a filesystem fixture, special authority or a live pipe.
"""

from catalogue import shipped
from review import ClarificationRequired, OutsideRequest


def _parse(text, digest):
    from brickcore.language import Fault

    grammar = shipped()
    if digest != grammar.digest:
        raise OutsideRequest("The connected shell uses a different grammar.")
    if not isinstance(text, str):
        raise OutsideRequest("Expected a Brick sentence.")
    if text.strip() == "ASK":
        raise ClarificationRequired("The model requested clarification.")
    try:
        return grammar.parse(text)
    except Fault as error:
        raise OutsideRequest("Invalid Brick sentence.") from error


def read_choice(proposal, allowed, *, digest):
    """Match all steps and arguments. Return only a complete offer built by the caller."""
    if not isinstance(allowed, (list, tuple)) or not 1 <= len(allowed) <= 64:
        raise ValueError("Supply between 1 and 64 trusted read choices.")
    options = []
    for sentence in allowed:
        steps = _parse(sentence, digest)
        if any(step.spec.effect != "read" for step in steps):
            raise OutsideRequest("Offer read-only sentences here.")
        options.append([step.typed() for step in steps])
    answer = [step.typed() for step in _parse(proposal, digest)]
    for candidate in options:
        if candidate == answer:
            return {"steps": candidate}
    raise OutsideRequest("No offered read matches the entire proposal.")


def transfer_choice(proposal, intent, *, digest):
    """Produce the trusted transfer for review. This function never applies a change."""
    steps = _parse(proposal, digest)
    if len(steps) != 1:
        raise OutsideRequest("A transfer must be a single action.")
    step = steps[0]
    intent.check({"id": step.spec.id, "args": step.args})
    return intent.call()


def creation_choice(proposal, intent, *, digest):
    """Preserve the dependency. A second independent command cannot select this action."""
    intent.check({"steps": [step.typed() for step in _parse(proposal, digest)]})
    return intent.call()
