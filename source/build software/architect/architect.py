"""
architect.py

architect handles permissions in The One OS.
"""



# imports
import os
import sys
import json
import socket
import struct
import stat
import tty
import time
import termios
import hashlib
import ctypes
import errno
import secrets

BUILD_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BUILD_ROOT not in sys.path:
    sys.path.insert(0, BUILD_ROOT)

from broker import broker as authbroker



# globals
ARCH_PROTECTED_NONRECURSIVE = [
    '/software',
    '/master',
    '/the one',
    '/.rubbish',
    '/.remainder',
    '/.ephemeral',
    '/the one/settings',
    '/the one/logs',
    '/the one/software',
    '/the one/resources',
    '/the one/drivers',
    '/the one/catalogue',
]

ARCH_PROTECTED_RECURSIVE = [
    '/boot',
    '/the one/master',
    '/the one/build',
]

TEXTCOLOUR = 0xEFEFEF
ERRORCOLOUR = 0xFF0000
T1OS_PR_GET_ARCHITECT = 0x54510003
MASTERFILE = '/the one/master/master.txt'
ARCHITECTSOCKET = '/.ephemeral/architect/control.sock'
PROCESSROOT = '/the one/drivers/processes'
MAXIMUMREQUEST = 8192
MAXIMUMRESPONSE = 8192


class ArchitectRequestError(RuntimeError):

    pass



# gui functions
def guilog(*values, sep=' ', end='\n', file=None, flush=False, colour=None, bg=None, bold=False, underline=False, italic=False):

    try:

        # import printer from brick
        from __main__ import guiprint

        # build text from values
        parts = []
        for v in values:

            try:

                parts.append(str(v))

            except Exception as e:

                parts.append(f'<error {e}>')

        # join with separator
        text = sep.join(parts)

        # forward to guiprint with styling
        guiprint(
            text,
            sep='',
            end=end,
            file=file,
            flush=flush,
            colour=colour,
            bg=bg,
            bold=bool(bold),
            underline=bool(underline),
            italic=bool(italic),
        )

    except Exception:

        # fallback plain output (no styling)
        if file is not None:

            file.write((sep.join([str(v) for v in values])) + ('' if end is None else end))

            if flush:

                file.flush()

            return

        print(sep.join([str(v) for v in values]), end='' if end is None else end)


def guirepaint():

    import __main__

    # check gui environment
    if not os.environ.get('BRICK_WINDOW'):

        # not in gui mode
        return

    # get window id and socket
    winid = getattr(__main__, 'WINID', None)

    sock = getattr(__main__, 'SOCK', None)

    if not winid or not sock:

        # no window to repaint
        return

    rect = None

    try:

        # try to use main's dirty rectangle
        getdirty = getattr(__main__, 'getdirty', None)

        if callable(getdirty):

            d = getdirty()

            if d:

                rect = [int(d[0]), int(d[1]), int(d[2]), int(d[3])]

    except Exception:

        # error getting dirty area
        rect = None

    if rect is None:

        try:

            # fallback to full window size
            gfx = getattr(__main__, 'gfx', None)

            w = int(getattr(gfx, '_xres', 0))

            h = int(getattr(gfx, '_yres', 0))

            if w > 0 and h > 0:

                rect = [0, 0, w, h]

        except Exception:

            # error getting window size
            rect = None

    if rect is None:

        # nothing to repaint
        return

    try:

        # send damage message to window server
        sendline = getattr(__main__, 'sendline', None)

        if callable(sendline):

            sendline(sock, {"op": "DAMAGE", "winid": winid, "rect": rect})

    except Exception:

        # error sending damage
        return


def guipresent(host=None):

    try:

        if host is None:

            import __main__ as host

        # Brick's wrapper keeps the CPU buffer and managed scene in lockstep
        managedpresent = getattr(host, 'presentbrick', None)

        if callable(managedpresent):

            managedpresent()
            return True

        # compatibility path for older or non-managed GUI hosts
        rawpresent = getattr(host, 'present', None)

        if callable(rawpresent):
            rawpresent()

        legacyrepaint = getattr(host, 'guirepaint', None)

        if callable(legacyrepaint):
            legacyrepaint()
        else:
            guirepaint()

        return False

    except Exception:

        return False


def guipresentdiagnostic():

    class ManagedHost:

        def __init__(self):
            self.managed = 0
            self.raw = 0
            self.damage = 0

        def presentbrick(self):
            self.managed += 1

        def present(self):
            self.raw += 1

        def guirepaint(self):
            self.damage += 1

    class LegacyHost:

        def __init__(self):
            self.raw = 0
            self.damage = 0

        def present(self):
            self.raw += 1

        def guirepaint(self):
            self.damage += 1

    managedhost = ManagedHost()
    legacyhost = LegacyHost()
    managed = guipresent(managedhost)
    legacy = guipresent(legacyhost)

    return {
        'managed_selected': bool(managed and managedhost.managed == 1),
        'managed_legacy_damage_suppressed': bool(managedhost.raw == 0 and managedhost.damage == 0),
        'legacy_selected': bool(not legacy and legacyhost.raw == 1 and legacyhost.damage == 1),
    }


def _promptcharacters(values):

    for value in values or ():
        if not isinstance(value, str):
            continue
        if value.startswith('<') and value.endswith('>'):
            yield value
            continue
        for character in value:
            yield character


def guiline(prompt, host=None):

    oldbuf = ''
    oldpos = 0
    try:

        if host is None:
            import __main__ as host
        guiprint = host.guiprint
        pollchars = host.pollchars
        drawcontent = host.drawcontent
        maxinput = host.MAXINPUT
        blinkinterval = host.BLINKINTERVAL
        enterinputmodal = host.enterinputmodal
        exitinputmodal = host.exitinputmodal
        import time

        # take the modal lock so brick doesn't read keys
        enterinputmodal()

        # announce the prompt in the scroll
        guiprint(prompt)

        # save brick input state
        oldbuf = getattr(host, 'INPUTBUF', '')

        oldpos = getattr(host, 'CURSORPOS', 0)

        # local modal buffer
        buf = ''

        # render once
        host.INPUTBUF = buf

        host.CURSORPOS = 0

        # blink state
        last = time.monotonic()

        cursor_on = True

        while True:

            for ch in _promptcharacters(pollchars(timeout_ms=16)):

                if ch in ('\n', '\r'):
                    return buf.strip()

                if ch in ('\b', '\x7f'):
                    if buf:

                        buf = buf[:-1]

                        # mirror into brick for visual echo
                        host.INPUTBUF = buf

                        host.CURSORPOS = len(buf)

                    continue

                if isinstance(ch, str) and 32 <= ord(ch) <= 126:

                    if len(buf) < maxinput:

                        buf += ch

                        # mirror into brick for visual echo
                        host.INPUTBUF = buf

                        host.CURSORPOS = len(buf)

                    continue

            now = time.monotonic()

            if now - last >= blinkinterval:

                cursor_on = not cursor_on

                last = now

            drawcontent(cursor_on)

            guipresent(host)

            time.sleep(0.010)

    except Exception as e:

        guilog(f'> error prompting {e}', colour=ERRORCOLOUR)

        return ''

    finally:

        # restore brick input state
        host.INPUTBUF = oldbuf

        host.CURSORPOS = oldpos

        exitinputmodal()

        try:

            drawcontent(True)
            guipresent(host)

        except Exception:

            pass


def guipass(prompt, ready=None, host=None):

    oldbuf = ''
    oldpos = 0
    try:

        if host is None:
            import __main__ as host
        guiprint = host.guiprint
        pollchars = host.pollchars
        drawcontent = host.drawcontent
        maxinput = host.MAXINPUT
        blinkinterval = host.BLINKINTERVAL
        enterinputmodal = host.enterinputmodal
        exitinputmodal = host.exitinputmodal
        import time

        enterinputmodal()

        guiprint(prompt)

        # save brick input state
        oldbuf = getattr(host, 'INPUTBUF', '')

        oldpos = getattr(host, 'CURSORPOS', 0)

        # secret buffer (unmasked)
        buf = ''

        # initial mirror (masked)
        host.INPUTBUF = ''

        host.CURSORPOS = 0

        # The GUI input modal is now active and its secret buffer is ready.
        # Callers which drive a trusted test session can synchronize here
        # instead of guessing how long prompt construction will take.
        if callable(ready):
            ready()

        last = time.monotonic()

        cursor_on = True

        while True:

            for ch in _promptcharacters(pollchars(timeout_ms=16)):

                if ch in ('\n', '\r'):
                    return buf

                if ch in ('\b', '\x7f'):
                    if buf:

                        buf = buf[:-1]

                        # mirror masked bullets
                        masked = '●' * len(buf)

                        host.INPUTBUF = masked

                        host.CURSORPOS = len(masked)

                    continue

                if isinstance(ch, str) and 32 <= ord(ch) <= 126:

                    if len(buf) < maxinput:

                        buf += ch

                        # mirror masked bullets
                        masked = '●' * len(buf)

                        host.INPUTBUF = masked

                        host.CURSORPOS = len(masked)

                    continue

            now = time.monotonic()

            if now - last >= blinkinterval:

                cursor_on = not cursor_on

                last = now

            drawcontent(cursor_on)

            guipresent(host)

            time.sleep(0.010)

    except Exception as e:

        guilog(f'> error password prompt {e}', colour=ERRORCOLOUR)

        return ''

    finally:

        # restore brick input state
        host.INPUTBUF = oldbuf

        host.CURSORPOS = oldpos

        exitinputmodal()

        try:

            drawcontent(True)
            guipresent(host)

        except Exception:

            pass


def readpass(prompt: str, ready=None, host=None):

    pw = guipass(prompt, ready=ready, host=host)

    if pw != '':
        return pw

    sys.stdout.write(prompt)

    sys.stdout.flush()

    try:
        # get the terminal file descriptor
        fd = sys.stdin.fileno()

    except Exception as e:

        # error getting stdin fd
        guilog(f"> cannot get stdin file descriptor {e}", colour=ERRORCOLOUR)

        return ""

    try:

        # save current terminal settings
        old = termios.tcgetattr(fd)

    except Exception as e:

        # error retrieving terminal settings
        guilog(f"> cannot get terminal settings {e}", colour=ERRORCOLOUR)

        return ""

    # create buffer for the entered password
    pwd = ''

    try:

        try:

            # switch terminal to raw mode
            tty.setraw(fd)

        except Exception as e:

            # error setting raw mode
            guilog(f"> cannot set raw mode {e}", colour=ERRORCOLOUR)

            return ""

        while True:

            try:

                # read input one character at a time
                ch = sys.stdin.read(1)

            except Exception as e:

                # error reading from stdin
                guilog(f"> error reading input {e}", colour=ERRORCOLOUR)

                break

            # on 'enter', stop reading
            if ch in ('\r', '\n'):
                break

            # handle backspace/delete
            if ch in ('\x7f', '\b'):

                if pwd:

                    # remove last character from buffer
                    pwd = pwd[:-1]

                    # erase one dot from the display
                    sys.stdout.write('\b \b')

                    sys.stdout.flush()

            # for any other character, add to password buffer
            else:

                pwd += ch

                # display a bullet for each character
                sys.stdout.write('●')

                sys.stdout.flush()

    finally:

        # restore original terminal settings
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

    # move to a new line after finishing input
    sys.stdout.write('\n')

    # return the collected password
    return pwd


def pbkdf2hmac(name, password, salt, iterations, dklen=None):

    # Kept only as a tightly bounded legacy diagnostic helper. New hashes and
    # verification are broker-owned.
    if (
        name != authbroker.LEGACY_PBKDF2_ALGORITHM
        or iterations != authbroker.LEGACY_PBKDF2_ITERATIONS
        or not isinstance(password, (bytes, bytearray))
        or not isinstance(salt, (bytes, bytearray))
        or len(password) > authbroker.MAX_PASSWORD_BYTES
        or len(salt) != 16
        or dklen not in (None, 32)
    ):
        return b''
    return hashlib.pbkdf2_hmac(
        name, bytes(password), bytes(salt), iterations, dklen=32
    )


def verifypw(pw, stored):

    return authbroker.verify_password(pw, stored)


def loadrole():

    global currentrole
    try:
        operation = ctypes.CDLL(None, use_errno=True).prctl
        operation.argtypes = (
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
        )
        operation.restype = ctypes.c_int
        ctypes.set_errno(0)
        result = operation(T1OS_PR_GET_ARCHITECT, 0, 0, 0, 0)
        if result in (0, 1):
            currentrole = 'architect' if result == 1 else 'master'
            return currentrole
        errornumber = ctypes.get_errno() or errno.EINVAL
        if errornumber not in (errno.EINVAL, errno.ENOSYS, errno.EPERM):
            raise OSError(errornumber, 'could not read the system role')
    except (AttributeError, OSError):
        pass

    # Source diagnostics run on kernels without the T1OS role prctl. Keep the
    # in-process value there; a real T1OS kernel always supplies the live role.
    value = globals().get('currentrole', 'master')
    currentrole = value if value in ('master', 'architect') else 'master'
    return currentrole


def saverole(role, pw=''):

    return changeroleprocess(role, pw)


def requestrolechange(target, password='', timeout=8.0, socketpath=None):

    """Ask the measured Architect service to authenticate and persist a role."""

    request = {
        'format': 1,
        'action': 'change role',
        'target': str(target or '').strip().lower(),
        'password': str(password),
    }
    encoded = (json.dumps(
        request, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
    if len(encoded) > MAXIMUMREQUEST:
        raise ArchitectRequestError('architect request is too large')
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(max(0.1, float(timeout)))
        connection.connect(str(socketpath or ARCHITECTSOCKET))
        connection.sendall(encoded)
        response = bytearray()
        while len(response) < MAXIMUMRESPONSE:
            block = connection.recv(min(4096, MAXIMUMRESPONSE - len(response)))
            if not block:
                break
            response.extend(block)
            if b'\n' in block:
                break
        line = bytes(response).split(b'\n', 1)[0]
        if not line:
            raise ArchitectRequestError('architect service closed without a response')
        try:
            result = json.loads(line.decode('utf-8', errors='strict'))
        except (UnicodeError, ValueError, TypeError) as error:
            raise ArchitectRequestError('architect service returned invalid data') from error
        if not isinstance(result, dict) or result.get('status') != 'ok':
            raise ArchitectRequestError(str(
                result.get('message') if isinstance(result, dict) else ''
            ) or 'role change failed')
        return result
    except ArchitectRequestError:
        raise
    except (FileNotFoundError, ConnectionRefusedError) as error:
        raise ArchitectRequestError('architect service is unavailable') from error
    except OSError as error:
        raise ArchitectRequestError('architect request failed') from error
    finally:
        connection.close()


# role change helpers
def changeroleprocess(target, pw):

    global currentrole
    target = str(target or '').strip().lower()
    if target not in ('master', 'architect'):
        guilog('> role must be master or architect', colour=ERRORCOLOUR)
        return False
    try:
        response = requestrolechange(target, pw, timeout=8.0)
        role = str(response.get('role') or '').strip().lower()
        if role != target:
            raise RuntimeError('the role service returned an invalid role')
        currentrole = role
        return True
    except Exception as error:
        message = str(error).replace(':', ' ').strip().lower() or 'role change failed'
        guilog(f'> {message}', colour=ERRORCOLOUR)
        return False
    finally:
        pw = ''


# role functions
def architect(args=None, host=None):

    # architect will set the global current role value
    global currentrole

    # Read the LSM's cache of the authoritative second master-file line.
    currentrole = loadrole()

    # revert to master
    if currentrole == 'architect':

        try:

            # revert prompt
            resp = guiline(
                '> you are currently architect. revert to master? (yes/no) ',
                host=host)

        # revert cancel
        except (EOFError, KeyboardInterrupt):

            return

        # yes response
        if resp.lower() == 'yes':

            password = readpass('> enter master password ', host=host)
            confirmation = readpass('> confirm master password ', host=host)
            if not secrets.compare_digest(password, confirmation):
                password = ''
                confirmation = ''
                guilog('> passwords do not match', colour=ERRORCOLOUR)
                return
            if changeroleprocess('master', password):

                # update in-process role
                currentrole = 'master'

                guilog('> role changed to master', colour=TEXTCOLOUR)

            else:

                # helper failed
                guilog('> remaining as architect', colour=TEXTCOLOUR)

            password = ''
            confirmation = ''

        else:

            # cancel role change
            guilog('> remaining as architect', colour=TEXTCOLOUR)

        return

    # become architect
    if currentrole == 'master':

        try:

            # warning prompt
            guilog('> architect can modify anything in the operating system. becoming so can lead to irreparable damage to the system.', colour=TEXTCOLOUR)

            # confirmation prompt
            resp = guiline(
                '  do you want to become architect? (yes/no) ', host=host)

            if resp.lower() == 'yes':

                password = readpass('> enter master password ', host=host)
                confirmation = readpass(
                    '> confirm master password ', host=host)
                if not secrets.compare_digest(password, confirmation):
                    password = ''
                    confirmation = ''
                    guilog('> passwords do not match', colour=ERRORCOLOUR)
                    return

                # call helper to perform the authenticated role-file update
                if changeroleprocess('architect', password):

                    # set role to architect in-process while the LSM reaches
                    # its next 500 ms master-file refresh.
                    currentrole = 'architect'

                    guilog('> role changed to architect', colour=TEXTCOLOUR)

                else:

                    guilog('> remaining as master', colour=TEXTCOLOUR)

                password = ''
                confirmation = ''

            else:

                guilog('> remaining as master', colour=TEXTCOLOUR)

        # become architect cancel
        except (EOFError, KeyboardInterrupt):

            return


def check(path):

    try:

        role = loadrole()

    except NameError as e:

        # currentrole undefined error
        guilog(f'> role state error {e}', colour=ERRORCOLOUR)

        return False

    try:
        # define real path
        rp = os.path.realpath(path)

    except Exception as e:

        # error resolving path
        guilog(f'> could not resolve path {path} {e}', colour=ERRORCOLOUR)

        return False

    if role == 'architect':
        return True

    try:

        # if given path is protected then forbid
        for p in ARCH_PROTECTED_NONRECURSIVE:

            if rp == p:

                return False

        for p in ARCH_PROTECTED_RECURSIVE:

            if rp == p or rp.startswith(p + os.sep):

                return False

    except NameError as e:

        # protected path lists undefined
        guilog(f'> protected paths missing {e}', colour=ERRORCOLOUR)

        return False

    except Exception as e:

        # error checking protected paths
        guilog(f'> error checking protected paths {e}', colour=ERRORCOLOUR)

        return False

    # otherwise allow
    return True


def requirepermission(fn):

    def wrapper(args=None):

        # use provided paths or default to current tier
        paths = args or ['.']

        # only check the first two paths for permission
        for p in paths[:2]:

            # if any check fails, notify and abort
            if not check(p):
                guilog('> permission denied', colour=ERRORCOLOUR)
                return

        # return the original function
        return fn(args)

    # return the decorated function
    return wrapper


# Derive display state from the LSM's 500 ms master-file refresh.
currentrole = loadrole()


def processstarttime(pid):

    try:
        with open(os.path.join(PROCESSROOT, str(int(pid)), 'stat'),
                  'r', encoding='ascii') as stream:
            value = stream.read(4096)
        end = value.rfind(')')
        fields = value[end + 2:].split()
        return int(fields[19]) if end > 0 and len(fields) > 19 else 0
    except (OSError, TypeError, ValueError):
        return 0


def processdomain(pid):

    root = os.path.join(PROCESSROOT, str(int(pid)), 'attr')
    for relative in (os.path.join('t1os', 'current'), 'current'):
        try:
            with open(os.path.join(root, relative),
                      'r', encoding='ascii') as stream:
                value = stream.read(128).strip()
        except OSError:
            continue
        if value.startswith('t1os:'):
            return value[5:].strip()
    return ''


def peeridentity(channel):

    try:
        raw = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        pid, uid, gid = struct.unpack('3i', raw)
    except (AttributeError, OSError, struct.error):
        return None
    started = processstarttime(pid)
    domain = processdomain(pid)
    if (
        pid < 2 or uid != 1000 or gid != 1000 or not started or
        domain not in ('brick', 'settings')
    ):
        return None
    return {
        'pid': pid, 'uid': uid, 'gid': gid,
        'started': started, 'domain': domain,
    }


def handlerolerequest(request, peer):

    try:
        if (
            not isinstance(peer, dict) or
            int(peer.get('uid', -1)) != 1000 or
            int(peer.get('gid', -1)) != 1000 or
            str(peer.get('domain') or '') not in ('brick', 'settings') or
            int(peer.get('pid', 0)) < 2 or int(peer.get('started', 0)) <= 0
        ):
            raise ValueError('role denied')
        if not isinstance(request, dict) or int(request.get('format', 0)) != 1:
            raise ValueError('role denied')
        if str(request.get('action') or '').strip().lower() != 'change role':
            raise ValueError('role denied')
        target = str(request.get('target') or '').strip().lower()
        if target not in ('master', 'architect'):
            raise ValueError('role denied')
        password = request.get('password')
        if not isinstance(password, str) or len(password) > authbroker.MAX_PASSWORD_CHARS:
            raise ValueError('role denied')
        result = authbroker.authenticate_master(
            MASTERFILE, password, scope='architect:change', migrate=True)
        password = ''
        if not result.ok:
            return {
                'status': 'error', 'message': 'authentication failed',
                'retry_after': float(result.retry_after or 0.0),
            }
        authbroker.atomic_write_role(MASTERFILE, target)
        return {
            'status': 'ok', 'role': target,
            'username': str(result.username or ''),
            'migrated': bool(result.migrated),
        }
    except (OSError, ValueError, authbroker.AuthenticationError):
        return {'status': 'error', 'message': 'role change failed'}


def preparesocketdirectory(path):

    directory = os.path.dirname(os.path.abspath(path))
    parent = os.path.dirname(directory)
    name = os.path.basename(directory)
    flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    parentfd = os.open(parent, flags)
    try:
        state = os.fstat(parentfd)
        if not stat.S_ISDIR(state.st_mode) or state.st_uid != 0:
            raise PermissionError('unsafe architect socket parent')
        directoryfd = os.open(name, flags, dir_fd=parentfd)
        try:
            state = os.fstat(directoryfd)
            if (
                not stat.S_ISDIR(state.st_mode) or
                state.st_uid != 0 or state.st_gid != 1000 or
                stat.S_IMODE(state.st_mode) != 0o2710
            ):
                raise PermissionError('unsafe architect socket directory')
        finally:
            os.close(directoryfd)
    finally:
        os.close(parentfd)


def handleserviceclient(channel, peer):

    try:
        payload = bytearray()
        while len(payload) <= MAXIMUMREQUEST and b'\n' not in payload:
            block = channel.recv(min(4096, MAXIMUMREQUEST + 1 - len(payload)))
            if not block:
                break
            payload.extend(block)
        line, separator, _remainder = bytes(payload).partition(b'\n')
        if not separator or not line or len(line) > MAXIMUMREQUEST:
            raise ValueError('invalid architect request')
        request = json.loads(line.decode('utf-8', errors='strict'))
        response = handlerolerequest(request, peer)
    except Exception:
        response = {'status': 'error', 'message': 'role change failed'}
    encoded = (json.dumps(
        response, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
    try:
        channel.sendall(encoded)
    except OSError:
        pass
    finally:
        channel.close()


def serve():

    # A production image intentionally has no master account.  Architect must
    # still publish its service before Startup creates master.txt.  Do not
    # create or guess credentials here; the first authenticated role request
    # will validate the file Startup created.
    try:
        authbroker.ensure_role_line(MASTERFILE)
    except FileNotFoundError:
        pass
    preparesocketdirectory(ARCHITECTSOCKET)
    if os.path.lexists(ARCHITECTSOCKET):
        state = os.lstat(ARCHITECTSOCKET)
        if not stat.S_ISSOCK(state.st_mode):
            raise PermissionError('unsafe architect socket path')
        os.unlink(ARCHITECTSOCKET)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        oldmask = os.umask(0o117)
        try:
            listener.bind(ARCHITECTSOCKET)
        finally:
            os.umask(oldmask)
        state = os.lstat(ARCHITECTSOCKET)
        if (
            not stat.S_ISSOCK(state.st_mode) or
            state.st_uid != 0 or state.st_gid != 1000 or
            stat.S_IMODE(state.st_mode) != 0o660
        ):
            raise PermissionError('unsafe architect socket permissions')
        listener.listen(8)
        guilog('architect service ready')
        while True:
            channel, _ = listener.accept()
            peer = peeridentity(channel)
            if peer is None:
                channel.close()
                continue
            handleserviceclient(channel, peer)
    finally:
        listener.close()


def changerolecli():

    if len(sys.argv) != 2 or sys.argv[1] not in ('to-master', 'to-architect'):
        guilog('> use architect.py to-master or architect.py to-architect',
               colour=ERRORCOLOUR)
        return 2
    target = 'architect' if sys.argv[1] == 'to-architect' else 'master'
    password = ''
    try:
        password = sys.stdin.readline(authbroker.MAX_PASSWORD_CHARS + 2)
    except Exception:
        password = ''
    if not password.endswith('\n') or '\n' in password[:-1]:
        guilog('> invalid password input', colour=ERRORCOLOUR)
        return 1
    password = password[:-1]
    if not changeroleprocess(target, password):
        password = ''
        return 1
    password = ''
    guilog(f'> role changed to {target}', colour=TEXTCOLOUR)
    return 0


# execute change role
if __name__ == '__main__':

    if len(sys.argv) == 1 or (len(sys.argv) == 2 and sys.argv[1] == '--service'):
        serve()
        code = 0
    else:
        code = changerolecli()

    sys.exit(code)
