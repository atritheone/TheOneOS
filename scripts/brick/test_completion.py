"""Exercise the actual GUI Tab handler with a synthetic prompt, cursor and file list."""

import ast
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from catalogue import BUILD, shipped


class CompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = BUILD / "brick/brick.py"
        functions = [
            f
            for f in ast.parse(source.read_bytes()).body
            if isinstance(f, ast.FunctionDef) and f.name in ("completeonce", "completebrickphrase")
        ]
        cls.tab = compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec")
        cls.language = shipped()

    def press(self, line, tail="", names=()):
        candidates = Mock(side_effect=lambda prefix: [n for n in names if n.startswith(prefix)])
        ns = {
            "os": os,
            "INPUTBUF": line + tail,
            "CURSORPOS": len(line),
            "LASTTABBUF": "",
            "LASTTABCANDS": [],
            "DIRTY_PROMPT": False,
            "brickengine": lambda: SimpleNamespace(ctx=SimpleNamespace(language=self.language)),
            "pathcandidates": candidates,
            "showcandidates": Mock(),
            "ERRORCOLOUR": 0,
            "guiprint": Mock(),
        }
        exec(self.tab, ns)  # noqa: S102 - local GUI handler
        ns["completeonce"]()
        ns["guiprint"].assert_not_called()
        self.assertEqual(ns["INPUTBUF"][ns["CURSORPOS"] :], tail)
        self.assertGreaterEqual(ns["CURSORPOS"], len(line))
        self.assertTrue(ns["DIRTY_PROMPT"])
        self.shown = ns["showcandidates"]
        return ns["INPUTBUF"][: ns["CURSORPOS"]]

    def test_connectors_and_help(self):
        for prefix in ("read a also ", "read a then ", "check file a otherwise ", "read a; ", "read a\n"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.press(prefix + "has"), prefix + "hash ")
                self.assertEqual(self.press(prefix + "help has"), prefix + "help hash ")
        self.assertEqual(self.press("show requirements for has"), "show requirements for hash ")
        self.assertEqual(self.press('read "then; also" also has', " app.log"), 'read "then; also" also hash')
        self.press("read x also read y with ")
        self.shown.assert_called_once_with(["with numbers"])

    def test_completed_path_stays_one_literal_operand(self):
        for name in ("paper draft.txt", "test; create bad", 'row"2', "then", "log", "tick|tock", "a*.log"):
            with self.subTest(name=name):
                command = self.press('read "a; b" also hash "' + name[:1], names=[name])
                steps = self.language.parse(command)
                self.assertEqual(len(steps), 2)
                self.assertEqual(steps[1].args, {"path": name})
                self.assertEqual(steps[1].link, "also")
        self.assertEqual(self.press("read app.", names=["app.log", "app.loc"]), "read app.lo")

    def test_partial_directory_and_multiple_names(self):
        self.assertEqual(self.press("read fo", names=["folder/a", "folder/b"]), "read folder/")
        self.assertEqual(self.press("read q", names=["q one", "q two"]), "read q")
        self.shown.assert_called_once_with(["q one", "q two"])
        self.assertEqual(self.press("read ap", names=[]), "read ap")
