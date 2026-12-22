"""Check inclusion via the OS's own protected-root manifest builder, without deploying."""

import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from catalogue import BUILD, ROOT

BUILDER = ROOT / "scripts/build/build boot protected roots.py"


class PackageTests(unittest.TestCase):
    def test_lintel_distribution_matches_the_shell(self):
        # Read-only and cross-platform. Neither WSL nor the generated runtime
        # is needed to check the downloadable installer and its source inputs.
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "software/lintel/release.py")],
            cwd=ROOT,
            capture_output=True,
            check=False,
            timeout=90,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode("utf8", "replace"))

    def test_build_software_from_git(self):
        # Git includes the boot policy and the entire Brick source tree. Use
        # the production inventory builder even without generated OS images.
        config = json.loads((ROOT / "source/python/build/runtime.json").read_bytes())
        policy = config["profiled_python_entrypoints"]
        contract = next(r for r in config["protected_external_roots"] if r["name"] == "build_software")
        entries = {(row["root"], row["path"]) for row in policy["entries"]}
        root = runpy.run_path(str(BUILDER))["inventory_root"](ROOT, contract, entries)
        expected = self.check_brick_files(root)
        for relative, mode in expected.items():
            if mode == "0555":
                self.assertTrue((BUILD / relative).read_bytes().startswith(policy["shebang"].encode()))

    @unittest.skipUnless((ROOT / "source/software").is_dir(), "requires generated One OS runtime roots")
    def test_complete_image_policy(self):
        builder = BUILDER
        audit = ROOT / "scripts/audits/validate profiled python entrypoints.py"

        def invoke(script, *args):
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(script), "--repo", str(ROOT), *args],
                cwd=ROOT,
                check=False,
                capture_output=True,
                timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode("utf8", "replace"))
            return json.loads(result.stdout)

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "protected.json"
            report = invoke(builder, "--output", str(output))
            self.assertEqual(report["component"], "t1os-boot-protected-roots")
            self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), report["sha256"])
            manifest = json.loads(output.read_bytes())
        root = next(r for r in manifest["roots"] if r["name"] == "build_software")
        expected = self.check_brick_files(root)
        # The project's separate policy auditor explicitly requires POSIX.
        if os.name == "posix":
            policy, _, identities = runpy.run_path(str(audit))["load_policy"](ROOT)
            self.assertEqual(policy, manifest["profiled_python_entrypoints"])
            self.assertEqual(len(identities), report["profiled_python_entrypoints"])
            for relative, mode in expected.items():
                self.assertEqual(("build_software", relative) in identities, mode == "0555")

    def check_brick_files(self, root):
        self.assertEqual(root["destination"], "/the one/build")
        by_name = {r["path"]: r for r in root["files"]}
        expected = {p.relative_to(BUILD).as_posix(): "0444" for p in (BUILD / "brickcore").glob("*.py")}
        self.assertIn("brickcore/__init__.py", expected)
        self.assertEqual({p for p in by_name if p.startswith("brickcore/")}, set(expected))
        expected["rubbish/rubbish.py"] = "0444"
        for name in ("brick/brick.py", "array/array.py", "operations/operationsserver.py"):
            expected[name] = "0555"
        for name, mode in expected.items():
            with self.subTest(file=name):
                self.assertEqual(by_name[name]["install_mode"], mode)
                self.assertEqual(
                    by_name[name]["sha256"], hashlib.sha256((BUILD / name).read_bytes()).hexdigest()
                )
        return expected


if __name__ == "__main__":
    unittest.main()
