"""Extract the shipped metadata without importing a T1OS window on the host."""

import ast
import re
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "source/build software"
sys.path.insert(0, str(BUILD))
from brick.brick import Language


@lru_cache(maxsize=1)
def original():
    module = ast.parse((BUILD / "brick/brick.py").read_text("utf8"))
    small = []
    for node in ast.walk(module):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "makespec":
            row = dict(
                zip(
                    ("name", "aliases", "description", "usages"),
                    (ast.literal_eval(arg) for arg in node.args[:4]),
                )
            )
            row.update(category="", headless=True, restricted=len(node.args) > 5, architect=False)
            row.update({kw.arg: ast.literal_eval(kw.value) for kw in node.keywords if kw.arg != "grammar"})
            small.append(row)
    return small


@lru_cache(maxsize=2)
def shipped(*, windows=False):
    return Language(original(), windows=windows)


def overview(text):
    """Keep the portable overview aligned with the registry used by the manual."""
    lang = shipped()
    count = len(lang.specs)
    title = f"Portable Brick has **{count} directives and {len(lang.by_name) - count} aliases**."
    updated, matches = re.subn(r"^Portable Brick has \*\*\d+ directives and \d+ aliases\*\*\.",
                                title, text, flags=re.MULTILINE)
    if matches != 1:
        raise ValueError("Missing portable catalogue count in docs/brick/README.md")
    return updated
