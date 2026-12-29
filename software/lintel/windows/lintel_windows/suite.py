"""Fixed entry point for Lintel's isolated unittest worker. Never used for discovery-only calls."""

import fnmatch
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest


class Result(unittest.TestResult):
    passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1


class Loader(unittest.TestLoader):
    def _match_path(self, path, full_path, pattern):
        return (path.startswith("test") or path.endswith("_test.py")) and fnmatch.fnmatch(path, pattern)


def main():
    directory, pattern = sys.argv[1:]
    root = Path.cwd()
    sys.path.insert(0, str(root))
    sys.argv[:] = ["unittest"]
    # Python 3.13's private-directory ACL drops the AppContainer SID. Inherit
    # the private work directory's ACL for disposable directories instead.
    work = root.parent
    class TemporaryFiles:
        def __getattr__(self, name):
            return getattr(os, name)

        def mkdir(self, path, mode=0o777):
            if mode == 0o700 and Path(os.fsdecode(path)).resolve().is_relative_to(work):
                mode = 0o777
            return os.mkdir(path, mode)

    tempfile._os = TemporaryFiles()
    tempfile.tempdir = str(work)
    target = root / directory
    if target.is_file():
        # Load exactly this snapshot, even when other packages have a test
        # with the same name. Directory discovery would recurse into them.
        sys.path.insert(0, str(target.parent))
        spec = importlib.util.spec_from_file_location(target.stem, target)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        suite = Loader().loadTestsFromModule(module)
    else:
        suite = Loader().discover(str(target), pattern=pattern)
    result = Result()
    suite.run(result)
    problems = []
    for kind, records in (("failed", result.failures), ("error", result.errors),
                          ("unexpected_success", [(test, "") for test in result.unexpectedSuccesses])):
        for test, detail in records:
            if len(problems) < 24:
                problems.append(dict(test=test.id()[:240], status=kind, detail=detail[-1200:]))
    report = dict(tests=result.testsRun, passed=result.passed, failed=len(result.failures), errors=len(result.errors),
                  skipped=len(result.skipped), expected_failures=len(result.expectedFailures),
                  unexpected_successes=len(result.unexpectedSuccesses), problems=problems,
                  skips=[dict(test=t.id()[:240], reason=str(r)[:240]) for t, r in result.skipped[:24]])
    omitted = report["failed"] + report["errors"] + report["unexpected_successes"] - len(problems)
    if omitted:
        report["problems_omitted"] = omitted
    if report["skipped"] > len(report["skips"]):
        report["skips_omitted"] = report["skipped"] - len(report["skips"])
    encoded = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode("utf8", "replace")
    os.write(1, b"\n@unittest " + encoded + b"\n")
    return 1 if not result.wasSuccessful() else 0 if result.testsRun else 5


if __name__ == "__main__":
    raise SystemExit(main())
