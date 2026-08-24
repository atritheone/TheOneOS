#!/usr/bin/env python3
"""Host-safe contracts for user Python's least-authority execution lane."""

import importlib.util
import os
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / 'source/build software/runner/runner.py'


def source(relative):
    return (ROOT / relative).read_text(encoding='utf-8')


def require(text, *needles):
    for needle in needles:
        assert needle in text, f'missing runner contract: {needle}'


def loadrunner():
    specification = importlib.util.spec_from_file_location(
        't1os_runner_contract', RUNNER)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def testpolicycontracts():
    runner = source('source/build software/runner/runner.py')
    operations = source(
        'source/build software/operations/operationsserver.py')
    brick = source('source/build software/brick/brick.py')
    array = source('source/build software/array/array.py')
    expanse = source('source/build software/expanse/expanse.py')
    kernel = source('source/entry/kernel/t1os_lsm.c')

    require(
        runner,
        '#!"/the one/software/python/bin/python" -B',
        "RUNNER_PATH = '/the one/build/runner/runner.py'",
        "if currentdomain() != 'runner':",
        'T1OS_RUNNER_DOMAIN = 0',
        "getattr(os, 'O_NOFOLLOW', 0)",
        "module = types.ModuleType('__main__')",
    )
    require(
        operations,
        "PYTHONRUNNER = '/the one/build/runner/runner.py'",
        "'profile': 'runner'",
        "'arguments': 'python'",
        "'arguments': 'python', 'public': False",
        "if kind == 'python':",
    )
    assert "'runner': frozenset((DESKTOPUID,))" not in operations
    require(
        brick,
        "PYTHONRUNNERPATH = '/the one/build/runner/runner.py'",
        "os.path.realpath(sys.executable), '-I'",
        'PYTHONRUNNERPATH, str(prog)',
        "'path': PYTHONRUNNERPATH",
    )
    assert 'def runfilewithoutwindow(' not in brick
    assert '--run-file' not in brick
    require(array, 'prog = PYTHONRUNNERPROG if ispython else target')
    require(expanse, '"path": PYTHONRUNNERPROGRAM', '"args": [target]')
    require(
        kernel,
        '#define T1OS_RUNNER_SCRIPT           "/the one/build/runner/runner.py"',
        'T1OS_DOMAIN_RUNNER = 0',
        'case T1OS_DOMAIN_RUNNER: return "runner";',
        'static bool t1os_runner_launch(',
        'launcher == T1OS_DOMAIN_BRICK',
        't1os_runner_launch(target, path)',
        'Runner needs read-only access to the selected user source.',
        'User programs executed by the immutable Runner have the same ordinary',
        't1os_domain_is(T1OS_DOMAIN_RUNNER) ||',
    )


def testargumentpolicy():
    runner = loadrunner()
    runner.ALLOWED_ROOTS = ('/master', '/software')
    assert runner.targetpath('/master/me/test.py') == '/master/me/test.py'
    assert runner.targetpath('/software/a/../test.py') == '/software/test.py'
    for denied in (
        'relative.py', '/the one/build/brick/brick.py', '/master/me/test.txt',
        '/master/me/bad\n.py',
    ):
        try:
            runner.targetpath(denied)
        except ValueError:
            pass
        else:
            raise AssertionError(f'runner accepted denied path: {denied!r}')
    assert runner.arguments(['one', 'two']) == ['one', 'two']
    for denied in (['a'] * 7, ['bad\nargument'], ['x' * 257]):
        try:
            runner.arguments(denied)
        except ValueError:
            pass
        else:
            raise AssertionError(f'runner accepted denied arguments: {denied!r}')


def testsourceexecutesonlyafterdomaincheck():
    runner = loadrunner()
    originalmain = sys.modules['__main__']
    originalargv = list(sys.argv)
    originalpath = list(sys.path)
    try:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'selected.py'
            target.write_text(
                'import sys\nRESULT = (__name__, __file__, list(sys.argv))\n',
                encoding='utf-8',
            )
            runner.currentdomain = lambda: 'brick'
            try:
                runner.executesource(os.fspath(target), ['one'])
            except PermissionError:
                pass
            else:
                raise AssertionError('Brick-domain source execution was accepted')

            runner.currentdomain = lambda: 'runner'
            runner.executesource(os.fspath(target), ['one', 'two'])
            executed = sys.modules['__main__']
            assert executed.RESULT == (
                '__main__', os.fspath(target),
                [os.fspath(target), 'one', 'two'],
            )
    finally:
        sys.modules['__main__'] = originalmain
        sys.argv[:] = originalargv
        sys.path[:] = originalpath


def main():
    testpolicycontracts()
    testargumentpolicy()
    testsourceexecutesonlyafterdomaincheck()
    print('Python runner contracts passed')


if __name__ == '__main__':
    main()
