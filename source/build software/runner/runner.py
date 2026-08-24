#!"/the one/software/python/bin/python" -B
"""Execute one user-selected Python file in the immutable runner domain."""

import builtins
import ctypes
import errno
import os
import posixpath
import stat
import sys
import types


RUNNER_PATH = '/the one/build/runner/runner.py'
PYTHON_PATH = '/the one/software/python/bin/python'
PROCESS_ROOT = '/the one/drivers/processes'
T1OS_PR_SET_DOMAIN = 0x54510001
T1OS_RUNNER_DOMAIN = 0
MAXIMUM_ARGUMENTS = 6
MAXIMUM_ARGUMENT_BYTES = 256
ALLOWED_ROOTS = ('/master', '/.ephemeral/volumes', '/software')
SAFE_ENVIRONMENT = frozenset((
    'COLORTERM', 'COLUMNS', 'HOME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'LINES',
    'PATH', 'TERM', 'T1OS_CONSOLE', 'T1OS_VM_TEST', 'TZ',
))


class RunnerError(ValueError):
    """A rejected runner request, distinct from exceptions in user source."""


def currentdomain():
    """Read the kernel-assigned domain for this process."""

    root = os.path.join(PROCESS_ROOT, 'self', 'attr')
    for relative in (os.path.join('t1os', 'current'), 'current'):
        try:
            with open(
                os.path.join(root, relative), 'r', encoding='ascii',
                errors='strict',
            ) as stream:
                label = stream.read(128).strip()
        except OSError:
            continue
        if label.startswith('t1os:'):
            return label[5:].strip()
    return None


def targetpath(value):
    """Return one normalized Python-data path from an approved user root."""

    target = str(value)
    if (
        not target.startswith('/') or not target.lower().endswith('.py') or
        any(character in target for character in ('\x00', '\n', '\r')) or
        len(target.encode('utf-8')) > 4096
    ):
        raise RunnerError('Python file denied')
    target = posixpath.normpath(target)
    if not any(
        target.startswith(root + '/')
        for root in ALLOWED_ROOTS
    ):
        raise RunnerError('Python file denied')
    return target


def arguments(values):
    """Bound the user-controlled argv tail before any transition or read."""

    result = [str(value) for value in values]
    if len(result) > MAXIMUM_ARGUMENTS or any(
        len(value.encode('utf-8')) > MAXIMUM_ARGUMENT_BYTES or
        any(character in value for character in ('\x00', '\n', '\r'))
        for value in result
    ):
        raise RunnerError('Python arguments denied')
    return result


def cleanenvironment():
    """Keep terminal/session basics while excluding Python import controls."""

    return {
        key: value for key, value in os.environ.items()
        if key in SAFE_ENVIRONMENT
    }


def transition():
    """Bind a runner transition to this immutable script and interpreter."""

    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    runner = os.open(RUNNER_PATH, flags)
    try:
        interpreter = os.open(PYTHON_PATH, flags)
        try:
            operation = ctypes.CDLL(None, use_errno=True).prctl
            operation.argtypes = (
                ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
                ctypes.c_ulong, ctypes.c_ulong,
            )
            operation.restype = ctypes.c_int
            ctypes.set_errno(0)
            if operation(
                T1OS_PR_SET_DOMAIN,
                T1OS_RUNNER_DOMAIN,
                runner,
                interpreter,
                0,
            ) != 0:
                number = ctypes.get_errno() or errno.EPERM
                raise PermissionError(number, 'runner transition denied')
            os.execve(
                RUNNER_PATH,
                [RUNNER_PATH, *sys.argv[1:]],
                cleanenvironment(),
            )
        finally:
            os.close(interpreter)
    finally:
        os.close(runner)


def executesource(target, trailing):
    """Compile from a no-follow descriptor, then execute as ``__main__``."""

    if currentdomain() != 'runner':
        raise PermissionError('user Python requires the runner domain')
    flags = os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(target, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise PermissionError('Python file is not regular')
        chunks = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(descriptor)

    if currentdomain() != 'runner':
        raise PermissionError('runner domain changed before execution')
    code = compile(b''.join(chunks), target, 'exec', dont_inherit=True)
    targetdirectory = os.path.dirname(target)
    sys.argv[:] = [target, *trailing]
    if sys.path:
        sys.path[0] = targetdirectory
    else:
        sys.path.append(targetdirectory)

    module = types.ModuleType('__main__')
    namespace = module.__dict__
    namespace.update({
        '__builtins__': builtins,
        '__cached__': None,
        '__doc__': None,
        '__file__': target,
        '__loader__': None,
        '__name__': '__main__',
        '__package__': None,
        '__spec__': None,
    })
    sys.modules['__main__'] = module
    exec(code, namespace, namespace)


def main(argv=None):
    values = list(sys.argv[1:] if argv is None else argv)
    if not values:
        raise RunnerError('Python file required')
    target = targetpath(values[0])
    trailing = arguments(values[1:])
    if currentdomain() != 'runner':
        transition()
        raise RuntimeError('runner transition returned')
    executesource(target, trailing)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except RunnerError as error:
        print(f'python runner: {error}', file=sys.stderr, flush=True)
        raise SystemExit(126)
