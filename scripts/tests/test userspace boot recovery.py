#!/usr/bin/env python3
"""Focused host-safe regression checks for the August userspace boot fixes."""

import sys as _t1os_incremental_sys
from pathlib import Path as _T1OSIncrementalPath

if __name__ == "__main__":
    _t1os_incremental_scripts = next(
        (parent for parent in _T1OSIncrementalPath(__file__).resolve().parents
         if (parent / "incremental_test.py").is_file()),
        None,
    )
    if _t1os_incremental_scripts is not None:
        _t1os_incremental_sys.path.insert(0, str(_t1os_incremental_scripts))
        from _incremental_test import guard as _t1os_incremental_guard
        if _t1os_incremental_guard(__file__, _t1os_incremental_sys.argv[1:]):
            raise SystemExit(0)

import ast
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zoneinfo


ROOT = Path(__file__).resolve().parents[2]


def source(relative):
    return (ROOT / relative).read_text(encoding='utf-8')


def function(text, name):
    tree = ast.parse(text)
    lines = text.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return '\n'.join(lines[node.lineno - 1:node.end_lineno])
    raise AssertionError(f'missing function {name}')


def require(text, *needles):
    for needle in needles:
        assert needle in text, f'missing recovery contract: {needle}'


def selectedfunctions(text, names, namespace):
    tree = ast.parse(text)
    selected = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in names
    ]
    assert {node.name for node in selected} == set(names)
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, '<selected-functions>', 'exec'), namespace)


def main():
    lsm = source('source/entry/kernel/t1os_lsm.c')
    protected = re.search(
        r'static const char \*prot_nonrec\[\]\s*=\s*\{(.*?)\};',
        lsm, re.DOTALL)
    assert protected and '"/.ephemeral"' not in protected.group(1)
    require(
        lsm,
        'static bool t1os_is_ephemeral_path',
        'if (t1os_is_ephemeral_path(name)) {',
        't1os_struct_path_is_ephemeral(&destination)',
        'static bool t1os_is_reign_time_output_path',
        '!strcmp(target, "/.ephemeral")',
    )

    hardware_init = source('source/entry/init/init hardware.sh')
    software_init = source('source/entry/init/init software.sh')
    require(
        hardware_init,
        'nodev,nosuid,mode=1777',
        'mkdir -m 02710 "$ephemeral/exchange"',
        'chown 0:1000 "$ephemeral/exchange"',
        'chmod 02710 "$ephemeral/exchange"',
        'mkdir -m 0750 "$ephemeral/volumes"',
        'chown 0:1000 "$ephemeral/volumes"',
        'chmod 0750 "$ephemeral/volumes"',
        'mkdir -m 01733 "$ephemeral/network"',
        'mkdir -m 02710 "$ephemeral/architect"',
        'chown 0:1000 "$ephemeral/architect"',
        'chmod 02710 "$ephemeral/architect"',
    )
    require(
        software_init,
        '"/mnt/.rubbish"',
        '"/mnt/software"',
        'chown 1000:1000 "/mnt/software" "/mnt/.rubbish"',
        'chmod 0755 "/mnt/software"',
        'chmod 0700 "/mnt/.rubbish"',
        "stat -c '%u:%g:%a' \"/mnt/software\"",
        "stat -c '%u:%g:%a' \"/mnt/.rubbish\"",
        'mode=1777,nosuid,nodev',
        'mkdir -m 02710 "/mnt/.ephemeral/exchange"',
        'chown 0:1000 "/mnt/.ephemeral/exchange"',
        'chmod 02710 "/mnt/.ephemeral/exchange"',
        'mkdir -m 0750 "/mnt/.ephemeral/volumes"',
        'chown 0:1000 "/mnt/.ephemeral/volumes"',
        'chmod 0750 "/mnt/.ephemeral/volumes"',
        'mkdir -m 01733 "/mnt/.ephemeral/network"',
        'mkdir -m 02710 "/mnt/.ephemeral/architect"',
        'chown 0:1000 "/mnt/.ephemeral/architect"',
        'chmod 02710 "/mnt/.ephemeral/architect"',
    )

    runtime_contract = json.loads(source('source/settings/runtime paths.json'))
    minimum = runtime_contract['minimum_production_inventory']
    packaged_common = set(minimum['packaged_common'])
    packaged_hardware = set(minimum['packaged_hardware_additions'])
    created = {
        path
        for category, paths in minimum.items()
        if not category.startswith('packaged_')
        for path in paths
    }
    assert runtime_contract['schema'] == 2
    assert packaged_common.isdisjoint(created)
    assert packaged_hardware.isdisjoint(created)
    assert {
        '/.ephemeral',
        '/.rubbish',
        '/software',
        '/the one/drivers/control',
        '/the one/drivers/nodes',
        '/the one/drivers/processes',
        '/the one/drivers/state',
        '/the one/logs',
        '/the one/software/python/pip',
    } == set(minimum['created_before_handoff'])
    assert {'/master', '/the one/master'} == set(
        minimum['created_by_startup']
    )
    assert {'/the one/settings/session'} == set(
        minimum['created_after_authentication']
    )
    assert runtime_contract['creation_parent_metadata'] == {
        path: {'uid': 0, 'gid': 0, 'mode': '0755'}
        for path in (
            '/',
            '/the one',
            '/the one/drivers',
            '/the one/settings',
            '/the one/software/python',
        )
    }

    production_prepare = source('scripts/build/prepare prod build.ps1')
    preparation_names = {
        '/.ephemeral': '"$ephemeral_root"',
        '/.rubbish': '"$rubbish_root"',
        '/software': '"$software_root"',
        '/the one/logs': '"$logs_root"',
    }
    for path in created:
        if path in preparation_names:
            expected = preparation_names[path]
        elif path.startswith('/the one/'):
            expected = '"$one_root/' + path.removeprefix('/the one/') + '"'
        elif path == '/the one':
            expected = '"$one_root"'
        else:
            expected = '"$mount_point/' + path.removeprefix('/') + '"'
        # Settings descendants disappear through the complete atomic settings
        # replacement rather than needing a separate rm argument.
        if path.startswith('/the one/settings/'):
            continue
        require(production_prepare, expected)

    goddess = source('source/build software/GODDESS/GODDESS.py')
    early = function(goddess, 'main')
    require(
        function(goddess, 'createephemeral'),
        'os.chmod(EPHEMERALTIER, 0o1777)',
    )

    inputserver = source('source/build software/input/inputserver.py')
    windowserver = source('source/build software/windows/windowserver.py')
    pythonmanager = source('source/build software/python/python.py')
    network = source('source/build software/network/network.py')
    for implementation, name in (
        (function(inputserver, 'makepaths'), 'InputServer'),
        (function(windowserver, 'securedirectory'), 'WindowServer'),
        (function(pythonmanager, 'prepare_socket_directory'), 'Python manager'),
    ):
        require(
            implementation,
            "parent == '/.ephemeral'" if name == 'Python manager'
            else 'parent == "/.ephemeral"',
            '0o1777',
        )
    require(
        function(network, 'writeinitialstate'),
        'statmodule.S_IMODE(status.st_mode) != 0o1733',
    )
    assert (
        early.index('normaliseservicesettings()') <
        early.index('normalisedesktopsettings()') <
        early.index('birth(PRESTARTOPS)')
    )
    assert 'normalisepersistentdesktoptiers()' not in early
    require(
        hardware_init,
        'ensure_persistent_runtime_permissions() {',
        "software='/mnt/software'",
        "rubbish='/mnt/.rubbish'",
        "logs='/mnt/the one/logs'",
        'before executing GODDESS activates',
        'ensure_persistent_runtime_permissions',
        'expected_software_metadata',
        'system log tier is not writable',
        'ensure_log_user_readability() {',
        '-exec "$busybox" chown 0:1000 {} +',
        '-exec "$busybox" chmod 0640 {} +',
    )
    require(
        function(goddess, 'normaliseservicesettings'),
        'directorymode=0o755, filemode=0o644',
        "('virtualbox.txt', b'true\\n')",
        "('timezone.txt', b'Australia/Sydney\\n')",
        'os.mknod(',
        'statmodule.S_IFREG | 0o644',
        "('common.txt', 'atreyan.txt')",
        'rootownedfiles=rootownedfiles',
        "if relative == 'network':",
        'os.fchmod(descriptor, 0o777)',
    )
    require(
        function(goddess, 'normalisedesktopsettings'),
        "'array'",
        "'chromium'",
        "'expanse'",
        "'operations centre'",
        "'write'",
        'directorymode=0o700, filemode=0o600',
    )
    require(
        function(goddess, '_normaliseownedtree'),
        'preservednames=()',
        'if name in preservednames:',
    )
    require(
        function(goddess, 'normalisepersistentdesktoptiers'),
        "softwaretier='/software'",
        "rubbishtier='/.rubbish'",
        "('t1os-python', 't1os-python-index') if developertest else ()",
        '(rubbishtier, 0o700, 0o600, ())',
        'os.lstat(path)',
        'os.mkdir(path, mode=directorymode)',
        "getattr(os, 'O_NOFOLLOW', 0)",
        'directorymode=directorymode',
        'filemode=filemode',
        'preservednames=preservednames',
        'os.fchown(descriptor, 0, 0)',
        'os.fchmod(descriptor, 0o1777)',
    )
    architect = source('source/build software/architect/architect.py')
    require(architect, "'/software'", "'/.rubbish'")
    require(lsm, '"/software"', '"/.rubbish"')
    require(goddess, "('python', PYTHONSCRIPT, 'behind')")
    assert "('Python', PYTHONSCRIPT" not in goddess

    network = source('source/build software/network/network.py')
    require(
        network,
        'def ensurenetworkruntime():',
        'os.chmod(NETWORKRUNTIME, 0o1733)',
        'os.chmod(temporary, 0o644)',
        'except OSError:',
    )

    operations = source('source/build software/operations/operationsserver.py')
    operations_main = function(operations, 'main')
    assert operations_main.index('initialiseclockfrommotherboard()') < operations_main.index('loadstate()')
    require(
        operations,
        "'TIME_SAMPLE_SET': frozenset(('reign',))",
        "VALIDRECOVERYACTIONS = frozenset(('python', 'build', 'reset', 'reinstall'))",
        "authentication = authbroker.authenticate_master(",
        "recovery_token=token",
        'zoneinfo.ZoneInfo.from_file(stream, key=name)',
        "if kind == 'python':",
        "return [target, *trailing]",
        "PYTHONRUNNER = '/the one/build/runner/runner.py'",
        "'profile': 'runner'",
        "MASTERIMAGEEXTERNALROOT = '/.ephemeral/volumes'",
        'def openmasterimagesource(',
        'def importmasterimage(',
        "getattr(os, 'O_NOFOLLOW', 0)",
        'hashlib.sha256()',
        'sourceroot=MASTERIMAGEEXTERNALROOT',
    )
    operationhelpers = {
        'os': os,
        'statmodule': stat,
        'hashlib': hashlib,
        're': re,
        'MASTERSETTINGSDIRECTORYMODE': 0o711,
        'MASTERSETTINGSFILEMODE': 0o644,
        'MASTERIMAGEIMPORTMAXBYTES': 64 * 1024 * 1024,
        'MASTERIMAGEIMPORTROOT': '/the one/settings/master/images',
    }
    selectedfunctions(
        operations,
        {'openmasterimagesource', 'importmasterimage', 'cleanupmasterimageimports'},
        operationhelpers,
    )
    with tempfile.TemporaryDirectory() as temporary:
        externalroot = os.path.join(temporary, 'external volume')
        os.makedirs(externalroot)
        sourcepath = os.path.join(externalroot, 'external master.png')
        importroot = os.path.join(temporary, 'protected images')
        payload = b'\x89PNG\r\n\x1a\nexternal-image'
        with open(sourcepath, 'wb') as stream:
            stream.write(payload)
        imported = operationhelpers['importmasterimage'](
            sourcepath,
            directory=importroot,
            sourceroot=externalroot if os.name != 'nt' else None,
        )
        assert os.path.dirname(imported) == importroot
        assert os.path.basename(imported) == hashlib.sha256(payload).hexdigest() + '.png'
        assert Path(imported).read_bytes() == payload
        if os.name != 'nt':
            assert stat.S_IMODE(os.stat(imported).st_mode) == 0o644
        stale = os.path.join(importroot, ('f' * 64) + '.jpg')
        Path(stale).write_bytes(b'stale')
        operationhelpers['cleanupmasterimageimports'](
            imported, directory=importroot)
        assert os.path.isfile(imported) and not os.path.exists(stale)

    recovery = source('source/entry/init/angel recovery.sh')
    require(
        recovery,
        "angel_normal_boot_relative='T1OS/recovery-complete'",
        'angel_arm_normal_boot() {',
        'angel_arm_normal_boot "$action"',
        'angel_unmount_esp || return 1',
    )
    require(
        hardware_init,
        'angel_clear_normal_boot_request || true',
    )

    zonepath = ROOT / 'source/software/chromium/resources/zoneinfo/Australia/Sydney'
    with zonepath.open('rb') as stream:
        sydney = zoneinfo.ZoneInfo.from_file(stream, key='Australia/Sydney')
    wallclock = datetime.datetime(2026, 8, 16, 21, 48, tzinfo=sydney)
    assert wallclock.utcoffset() == datetime.timedelta(hours=10)
    assert datetime.datetime.fromtimestamp(wallclock.timestamp(), sydney) == wallclock

    reign = source('source/build software/reign/reign.py')
    require(
        function(reign, 'syncinternettime'),
        "'action': 'TIME_SAMPLE_SET'",
        "result.get('status') != 'ok'",
    )
    assert reign.index("if __name__ == '__main__':") < reign.index('    initialise()')

    array = source('source/build software/array/array.py')
    assert (
        array.index('{"id": "delete", "label": "delete"}') <
        array.index('{"id": "destroy", "label": "destroy"}') <
        array.index('{"id": "rename", "label": "rename"}')
    )
    require(
        function(array, 'buildactions'),
        'ACTIONVIS["delete"] = True',
        'ACTIONVIS["destroy"] = True',
    )
    require(
        function(array, 'listdir'),
        'for root in ARRAYLSMMASTERDENIED',
        'physical == root or physical.startswith(root + os.sep)',
    )

    audioserver = source('source/build software/audio/audioserver.py')
    audioscan = function(audioserver, 'scan')
    require(audioscan, "os.path.join(NODESPATH, 'snd')")
    assert 'os.listdir(NODESPATH)' not in audioscan

    guestadditions = source('source/software/virtualbox/guestadditions.py')
    require(
        guestadditions,
        'virtualbox exchange connected to the host',
        'virtualbox {label} pending while its runtime and devices become ready',
        'args=("exchange", clipready, runclip)',
    )
    require(
        function(guestadditions, 'drmready'),
        'WSCONN is not None',
        'LASTFBSIZE[0] > 0',
        'LASTFBSIZE[1] > 0',
    )
    assert 'virtualbox clipboard' not in guestadditions
    require(
        function(array, 'setfileclipboard'),
        'ok, response = exsetfiles(payload, source="array")',
        'exchange is unavailable',
        'if not CLIPBOARDHAS:',
    )
    require(
        function(array, 'runaction'),
        'if actionid == "destroy":',
        'openconfirm("destroy", selectedpaths())',
    )
    typedlaunch = function(array, 'opsrun')
    require(typedlaunch, '"op": "LAUNCH_CATALOGUE"', '"args": list(args)')
    assert '"op": "RUN"' not in typedlaunch
    require(
        function(array, 'runitem'),
        'prog = PYTHONRUNNERPROG if ispython else target',
        'arguments = [target] if ispython else []',
    )
    exchange = source('source/build software/exchange/exchange.py')
    require(
        exchange,
        'RUNTIMEROOT="/.ephemeral/exchange"',
        'SOCKPATH=RUNTIMEROOT + "/control.sock"',
    )
    require(
        function(exchange, 'validateruntime'),
        'stat.S_ISDIR(status.st_mode)',
        'status.st_uid != 0 or status.st_gid != 1000',
        'stat.S_IMODE(status.st_mode) != 0o2710',
    )
    exchange_serveropen = function(exchange, 'serveropen')
    require(
        exchange_serveropen,
        'os.chmod(SOCKPATH, 0o660)',
    )
    assert 'os.chown(' not in exchange_serveropen
    brick = source('source/build software/brick/brick.py')
    require(function(brick, 'main'), 'if startupfile is not None:', 'run([str(startupfile)])')
    require(
        brick,
        "'settings': SETTINGSAPPPATH",
        'RUNAPPLICATIONPATHS = frozenset(RUNAPPLICATIONALIASES.values())',
    )
    require(
        function(brick, 'opsrun'),
        'if target in RUNAPPLICATIONPATHS:',
        "'op': 'LAUNCH_CATALOGUE'",
        "'path': PYTHONRUNNERPATH",
        "'args': [target]",
    )
    require(
        function(brick, 'consolechild'),
        "os.path.realpath(sys.executable), '-I'",
        'PYTHONRUNNERPATH, str(prog)',
    )
    assert 'def runfilewithoutwindow(' not in brick
    assert '"--run-file"' not in brick
    require(
        function(brick, 'run'),
        'RUNAPPLICATIONALIASES.get',
        'if iscatalogueapplication:',
        "opsrun(prog, prog_args, name, logpath, user, 'front')",
    )

    runner = source(
        'source/build software/runner/runner.py')
    require(
        runner,
        '#!"/the one/software/python/bin/python" -B',
        "if currentdomain() != 'runner':",
        'T1OS_RUNNER_DOMAIN = 0',
        "getattr(os, 'O_NOFOLLOW', 0)",
        "compile(b''.join(chunks), target, 'exec'",
    )

    expanse = source('source/build software/expanse/expanse.py')
    require(
        function(expanse, 'desktoprunitem'),
        '"path": PYTHONRUNNERPROGRAM',
        '"args": [target]',
    )

    operationscentre = source(
        'source/build software/operations/operationscentre.py')
    require(
        operationscentre,
        'VERSION = 2',
        'SORTREVERSE = False',
        "< 2 and SORTCOLUMN == 'name'",
    )

    require(
        function(expanse, 'masterimagesettingstick'),
        'loadmasterimagesettings()',
        'painttaskbar(sock)',
    )

    window = source('source/build software/windows/windowserver.py')
    picker = function(window, 'pickerfinish')
    require(picker, 'The authenticated Picker process has already performed filesystem')
    for forbidden in ('os.path.isfile', 'os.path.isdir', 'os.access', 'pickerpathwritable'):
        assert forbidden not in picker, f'WindowServer repeated Picker probe: {forbidden}'

    print('userspace boot recovery contracts: passed')


if __name__ == '__main__':
    main()
