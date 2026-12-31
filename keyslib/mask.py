"""keys run --mask: run a command and hide the keys it prints.

`keys` stays as the command's parent and relays its output, each key replaced
by its name. This prevents accidents; it isn't a wall. Only the exact value is
found, and only in what goes through stdout and stderr.

With stdout and stderr on a terminal, the command gets a terminal of its own
(a pty), so colours, prompts and full-screen programs work. Two processes
stand between:

    keys (relay)  -  monitor (leads the pty's session)  -  the command

The monitor is what lets Ctrl+Z work: the kernel won't suspend a command whose
parent is in another session. Otherwise there is no pty and no monitor, and
each stream has a pipe.
"""

import contextlib
import ctypes
import errno
import fcntl
import os
import re
import resource
import select
import signal
import stat
import struct
import termios
import time
import tty

from .model import KeysError, mask

SHORTEST = 8      # a shorter value would match ordinary text
LET_OUT = 3       # this much of what may be a key's start isn't held for long
PUBLIC = re.compile(rb"sk-(?:or-(?:v1-)?|ant-|proj-)|github_pat_|[a-z]{2,5}[-_](?=.{16})")  # nor this, which says only whose it is
WAIT = 0.05       # how long
CUT = 12          # at the very end, a key cut this long still counts as one
CHUNK = 65536
FORWARDED = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGUSR1, signal.SIGUSR2)
WATCHED = {*FORWARDED, signal.SIGCHLD, signal.SIGWINCH, signal.SIGCONT, signal.SIGTSTP}
SI_KERNEL = 0x80  # sent by the terminal, not by a program


class Masker:
    """One stream. Keys are found whole, however the writes cut them."""

    def __init__(self, secrets):
        """secrets: [(value, what to show instead)]"""
        self.labels = {}
        for value, label in secrets:
            for form in {value, value.replace("\n", "\r\n")}:  # a terminal's line ends
                self.labels.setdefault(form.encode("utf-8", "surrogateescape"), label.encode())
        self.values = sorted(self.labels, key=len, reverse=True)
        self.any = re.compile(b"|".join(map(re.escape, self.values)))
        self.first = re.compile(b"[" + b"".join(re.escape(bytes([b])) for b in sorted({v[0] for v in self.values})) + b"]")
        self.open = {v: max(LET_OUT, len(m.group())) if (m := PUBLIC.match(v)) else LET_OUT for v in self.values}
        self.buffer, self.shown = b"", 0  # shown: how much of it is out already

    def _held_from(self, start):
        """Where what may become a key starts, or the end."""
        at = max(start, len(self.buffer) - len(self.values[0]) + 1)
        while m := self.first.search(self.buffer, at):
            tail = self.buffer[m.start():]
            if any(len(v) > len(tail) and v.startswith(tail) for v in self.values):
                return m.start()
            at = m.start() + 1
        return len(self.buffer)

    def _take(self, final):
        out, at = [], 0

        def plain(end):
            out.append(self.buffer[max(at, self.shown):max(end, self.shown)])
        while True:
            held = len(self.buffer) if final else self._held_from(at)
            m = self.any.search(self.buffer, at)
            # One that may still grow into a longer key waits for it.
            if m is None or m.start() >= held:
                break
            plain(m.start())
            out.append(self.labels[m.group()])
            at = m.end()
            self.shown = max(self.shown, at)
        if final:
            cut = self._held_from(at)
            if len(self.buffer) - cut >= CUT:
                plain(cut)
                tail = self.buffer[cut:]
                out.append(self.labels[next(v for v in self.values if v.startswith(tail))])
                at = self.shown = held = len(self.buffer)
        plain(held)
        self.shown = max(self.shown, held) - held
        self.buffer = self.buffer[held:]
        return b"".join(out)

    def feed(self, data):
        self.buffer += data
        return self._take(False)

    def waiting(self):
        """Whether `let_out` would give something."""
        return self.shown < len(self.buffer) and all(
            len(self.buffer) <= n for v, n in self.open.items() if v.startswith(self.buffer))

    def let_out(self):
        """The few bytes held, so a prompt that ends like a key starts isn't
        stuck. If the key does follow, the rest of it is still masked."""
        out = self.buffer[self.shown:]
        self.shown = len(self.buffer)
        return out

    def end(self):
        return self._take(True)


def labels(bindings, values):
    """-> ([(value, label)], [variables too short to mask])"""
    out, short = [], []
    for b in bindings:
        value = values[b.var]
        if len(value) < SHORTEST:
            short.append(b.var)
        else:
            out.append((value, "[%s %s]" % (b.name, mask(value))))
    return out, short


# ---- signals, terminals --------------------------------------------------------

def _signal_fd(signals):
    """A file that reads the (blocked) signals, and says who sent each."""
    libc = ctypes.CDLL(None, use_errno=True)
    wanted = ctypes.create_string_buffer(128)
    libc.sigemptyset(wanted)
    for s in signals:
        libc.sigaddset(wanted, int(s))
    fd = libc.signalfd(-1, wanted, os.O_CLOEXEC | os.O_NONBLOCK)
    if fd < 0:
        raise KeysError("can't watch for signals: %s" % os.strerror(ctypes.get_errno()))
    return fd


def _signals(fd):
    """-> [(signal, from the terminal?, sender)]"""
    out = []
    with contextlib.suppress(BlockingIOError):
        while data := os.read(fd, 128):
            number, _, code, sender = struct.unpack_from("IiiI", data)
            out.append((number, code == SI_KERNEL, sender))
    return out


def _become(command, env, old_mask, failed):
    """In the child: turn into the command, as it would have started alone."""
    try:
        for s in (signal.SIGPIPE, signal.SIGXFSZ):  # Python's own settings
            signal.signal(s, signal.SIG_DFL)
        if signal.getsignal(signal.SIGINT) != signal.SIG_IGN:  # a script's `command &` ignores it
            signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
        os.execvpe(command[0], command, env)
    except OSError as e:
        os.write(failed, struct.pack("i", e.errno or 1))
    finally:
        os._exit(127)


def _monitor(slave, stdio, command, env, old_mask, failed, report):
    """The pty's session leader: starts the command in a group of its own, and
    tells the relay each time it stops or ends."""
    try:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTTOU})
        pid = os.fork()
        if pid == 0:
            os.setpgid(0, 0)
            os.tcsetpgrp(slave, os.getpid())
            for fd, to in enumerate(stdio):
                os.dup2(to, fd)
            _become(command, env, old_mask, failed)
        os.write(report, struct.pack("ii", pid, 0))
        # The command's now: held here, they would never be seen to close. But
        # the pty stays, or it would hang up on a command that closes it for a while.
        for fd in {0, 1, 2, failed, *stdio} - {slave}:
            with contextlib.suppress(OSError):
                os.close(fd)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.pthread_sigmask(signal.SIG_SETMASK, {signal.SIGTTOU})
        while True:
            _, status = os.waitpid(pid, os.WUNTRACED)
            os.write(report, struct.pack("ii", pid, status))
            if not os.WIFSTOPPED(status):
                break
    finally:
        os._exit(0)


def _unread(fd):
    try:
        return struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\0" * 4))[0] if fd is not None else 0
    except OSError:
        return 0


def _on_terminal(fd):
    """Whether it's the terminal this process belongs to, not just any."""
    try:
        return os.tcgetpgrp(fd) >= 0
    except OSError:
        return False


def _same_file(a, b):
    try:
        return os.path.sameopenfile(a, b)
    except OSError:
        return False


class _Out:
    """Where a stream goes. Written only when there's room, so that a reader
    that pauses never keeps `keys` from hearing a signal."""

    def __init__(self, fd):
        self.fd, self.pending, self.gone, self.own, self.trouble = fd, bytearray(), False, False, None
        mode = os.fstat(fd).st_mode
        self.poll = not stat.S_ISREG(mode)
        if stat.S_ISFIFO(mode) or stat.S_ISCHR(mode):
            # Opened again: whether writes may wait is shared with whoever
            # else holds this one.
            with contextlib.suppress(OSError):
                self.fd = os.open("/proc/self/fd/%d" % fd, os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
                self.own = True

    def write(self):
        # On a file that may make it wait, no more than there's room for.
        part = bytes(self.pending[:CHUNK if self.own or not self.poll else 2048])
        try:
            done = os.write(self.fd, part)
        except (BlockingIOError, InterruptedError):
            return
        except OSError as e:  # nobody reads any more
            self.gone, done = True, len(self.pending)
            if e.errno in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
                self.trouble = e.strerror
        del self.pending[:done]


class _Stream:
    def __init__(self, source, out, secrets, pty=False):
        self.source, self.out, self.masker, self.since, self.pty = source, out, Masker(secrets), None, pty

    def read(self):
        """-> how much was read; 0 at the end"""
        try:
            data = os.read(self.source, CHUNK)
        except BlockingIOError:
            return 1
        except OSError:  # a pty whose other side is closed
            data = b""
        self.out.pending += self.masker.feed(data)
        self.since = time.monotonic()
        return len(data)

    def close(self):
        if self.source is not None:
            self.out.pending += self.masker.end()
            if not self.pty:  # closing that one hangs up, on the monitor too
                os.close(self.source)
            self.source = None


class _Terminal:
    """The user's terminal, while the command has a pty instead."""

    def __init__(self, fd, master):
        self.fd, self.master, self.before, self.gone = fd, master, None, False

    def ours(self):
        try:
            return os.tcgetpgrp(self.fd) == os.getpgrp()
        except OSError:
            return False

    def take(self):
        """Keys go straight to the command, Ctrl+C included. Never from the
        background: the terminal is someone else's then."""
        if self.before is None and self.ours():
            with contextlib.suppress(termios.error):
                before = termios.tcgetattr(self.fd)
                tty.setraw(self.fd, termios.TCSANOW)
                self.before = before
        self.resize()

    def give_back(self):
        if self.before is not None:
            if self.ours():
                with contextlib.suppress(termios.error):
                    termios.tcsetattr(self.fd, termios.TCSANOW, self.before)
            self.before = None

    def resize(self):
        with contextlib.suppress(OSError):
            size = fcntl.ioctl(self.fd, termios.TIOCGWINSZ, b"\0" * 8)
            if size != fcntl.ioctl(self.master, termios.TIOCGWINSZ, b"\0" * 8):
                fcntl.ioctl(self.master, termios.TIOCSWINSZ, size)


# ---- the relay -----------------------------------------------------------------

def run(command, env, secrets):
    """Run `command`, its output masked. -> its exit code. If a signal ended
    it, this process ends by the same one."""
    old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, WATCHED)
    relay = None
    try:
        relay = _Relay(command, env, secrets, old_mask)
        status = relay.loop()
    finally:
        if relay:
            relay.close()
        while signal.sigtimedwait(WATCHED - {signal.SIGTERM, signal.SIGHUP}, 0):
            pass  # meant for the command, which has ended
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
    trouble = next((s.out.trouble for s in relay.streams if s.out.trouble), None)
    if trouble:  # which the command would have met itself
        raise KeysError("couldn't write what the command printed: %s" % trouble)
    if os.WIFSIGNALED(status):
        _die(os.WTERMSIG(status))
    return os.waitstatus_to_exitcode(status)


def _die(number):
    with contextlib.suppress(OSError, ValueError):
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # there are keys in this memory
    with contextlib.suppress(OSError, ValueError):
        signal.signal(number, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {number})
    os.kill(os.getpid(), number)
    os._exit(128 + number)


class _Relay:
    def __init__(self, command, env, secrets, old_mask):
        self.signals = _signal_fd(WATCHED)
        self.terminal, self.typed, self.report = None, bytearray(), None
        self.tstp, self.status, self.pid = False, None, None
        failed, fail = os.pipe()  # closed by a successful exec
        if _on_terminal(1):
            self._start_pty(command, env, secrets, old_mask, fail)
        else:
            self._start_pipes(command, env, secrets, old_mask, fail)
        os.close(fail)
        why = os.read(failed, 4)
        os.close(failed)
        if why:
            number = struct.unpack("i", why)[0]
            self.close()
            raise OSError(number, os.strerror(number))
        null = os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
        os.dup2(null, 0)  # the command's: whoever writes there hears when it closes it
        os.close(null)
        if self.terminal:
            self.terminal.take()

    def _start_pty(self, command, env, secrets, old_mask, fail):
        master, slave = os.openpty()
        try:
            outer = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
        except OSError:
            outer = os.dup(1)
        with contextlib.suppress(termios.error):
            termios.tcsetattr(slave, termios.TCSANOW, termios.tcgetattr(outer))
        self.terminal = _Terminal(outer, master)
        self.terminal.resize()
        report, tell = os.pipe()
        stdin = slave if _on_terminal(0) else 0
        errors = None if _on_terminal(2) else os.pipe()
        self.child = os.fork()
        if self.child == 0:
            os.close(master)
            if errors:
                os.close(errors[0])
            _monitor(slave, (stdin, slave, errors[1] if errors else slave), command, env, old_mask, fail, tell)
        os.close(slave)
        os.close(tell)
        self.report = report
        os.set_blocking(master, False)
        self.streams = [_Stream(master, _Out(1), secrets, pty=True)]
        if errors:
            os.close(errors[1])
            os.set_blocking(errors[0], False)
            self.streams.append(_Stream(errors[0], _Out(2), secrets))

    def _start_pipes(self, command, env, secrets, old_mask, fail):
        # 2>&1: one pipe, or lines from the two could change places.
        together = _same_file(1, 2)
        pipes = [os.pipe() for _ in range(1 if together else 2)]
        self.pid = self.child = os.fork()
        if self.child == 0:
            try:
                writers = [w for _, w in pipes]
                # Out of the way first: one could itself be 1 or 2.
                writers = [fcntl.fcntl(w, fcntl.F_DUPFD_CLOEXEC, 3) for w in writers]
                os.dup2(writers[0], 1)
                os.dup2(writers[-1], 2)
                _become(command, env, old_mask, fail)
            finally:
                os._exit(127)
        for _, w in pipes:
            os.close(w)
        self.streams = [_Stream(r, _Out(fd), secrets) for (r, _), fd in zip(pipes, (1, 2))]
        for s in self.streams:
            os.set_blocking(s.source, False)

    # ---- signals and stops

    def _told(self):
        """The signals that came, one by one."""
        came = _signals(self.signals)
        for i, one in enumerate(came):
            self.woken = any(number == signal.SIGCONT for number, _, _ in came[i + 1:])
            yield one
        self.woken = False

    def _signal(self, number, from_terminal):
        if number == signal.SIGWINCH:
            if self.terminal:
                self.terminal.resize()
        elif number == signal.SIGCHLD:
            self._child_changed()
        elif number == signal.SIGCONT:
            self._resume()
        elif number == signal.SIGTSTP:
            self.tstp = True
            if not from_terminal or self.terminal:
                self._send(number, from_terminal)
        elif self.terminal or not from_terminal:
            # Without a pty, the terminal told the command too. (So did a
            # program that told the whole group, but that can't be seen: the
            # command hears it twice. A group of its own would be worse: it
            # would outlive a `kill -9` of ours.)
            self._send(number, from_terminal)

    def _send(self, number, everyone=False):
        if self.pid is None:
            return
        with contextlib.suppress(OSError):
            if everyone and self.terminal:  # whatever is in front there, as a terminal does
                os.killpg(os.tcgetpgrp(self.terminal.master), number)
            else:
                os.kill(self.pid, number)

    def _child_changed(self):
        while self.child:
            pid, status = os.waitpid(self.child, os.WNOHANG | os.WUNTRACED)
            if not pid:
                return
            if os.WIFSTOPPED(status):
                if not self.terminal:
                    self._stopped(os.WSTOPSIG(status))
                continue
            self.child = None
            if not self.terminal:
                self.status = status

    def _reported(self):
        """The monitor says how the command is."""
        data = os.read(self.report, 8)
        if len(data) < 8:  # it's gone: the pty too, then, and the command was told
            os.close(self.report)
            self.report = None
            if self.status is None:
                self.status = signal.SIGHUP
            return
        self.pid, status = struct.unpack("ii", data)
        if os.WIFSTOPPED(status):
            self._stopped(os.WSTOPSIG(status))
        elif status or self.known:
            self.status = status
        self.known = True

    known = False  # the first report only gives its number

    def _stopped(self, number):
        """The command was suspended (Ctrl+Z): so are we, for the shell to
        notice, and whoever else is in this job with us."""
        if not self.terminal and not self.tstp and number not in (signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU):
            return  # a program stopped it, and will wake it
        for s in self.streams:
            self._flush(s.out)
        if self.terminal:
            self.terminal.give_back()
            os.kill(0, signal.SIGTSTP)
        self._pause()
        self._resume()

    woken = False  # a SIGCONT was read along with what's being handled now

    def _pause(self):
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        while signal.sigtimedwait({signal.SIGTSTP}, 0):
            pass
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTSTP})
        # The shell sees the others in this job stop, and may say `fg` before
        # we do. Stopping after that would be for good: nobody says it twice.
        if not self.woken and signal.SIGCONT not in signal.sigpending():
            os.kill(os.getpid(), signal.SIGTSTP)  # here until `fg`; or on at once, with no shell to come back to
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTSTP})

    def _resume(self):
        self.tstp = False
        if self.terminal:
            self.terminal.take()
            if self.pid is not None:
                with contextlib.suppress(OSError):
                    os.killpg(self.pid, signal.SIGCONT)
        else:
            self._send(signal.SIGCONT)

    def _tell_the_others(self, typed):
        """Ctrl+C is for everything in this job (the script `keys` is in, what
        pipes into it), and only the command gets it through the pty."""
        with contextlib.suppress(OSError, termios.error):
            settings = termios.tcgetattr(self.terminal.master)
            if settings[3] & termios.ISIG:
                for number, char in ((signal.SIGINT, termios.VINTR), (signal.SIGQUIT, termios.VQUIT)):
                    if settings[6][char] != b"\0" and settings[6][char] in typed:
                        os.kill(0, number)  # blocked here, and not passed on: it's from us

    # ---- moving bytes

    @staticmethod
    def _flush(out):
        """What's left, as long as somebody takes it."""
        while out.pending and not out.gone:
            if out.poll and not select.select([], [out.fd], [], 1)[1]:
                return
            out.write()

    def loop(self):
        while self.status is None:
            self._turn()
        # What the command wrote is all there now. What something it left
        # running may still write isn't waited for.
        for s in self.streams:
            left = 1 << 17 if s.pty else _unread(s.source)
            while s.source is not None and left > 0 and select.select([s.source], [], [], 0.02 if s.pty else 0)[0]:
                n = s.read()
                left -= n
                if not n or not self._flush_all(s.out):
                    break
            s.close()
            self._flush_all(s.out)
        return self.status

    def _flush_all(self, out):
        """However long the reader takes. False if told to end meanwhile."""
        while out.pending and not out.gone:
            told, room, _ = select.select([self.signals], [out.fd] if out.poll else [], [], None if out.poll else 0)
            for number, from_terminal, _ in self._told() if told else ():
                if number in (signal.SIGTERM, signal.SIGHUP):
                    return False
                if number == signal.SIGTSTP:
                    self._pause()
            if room or not out.poll:
                out.write()
        return True

    def _turn(self):
        poll, now, wait = select.poll(), time.monotonic(), None
        poll.register(self.signals, select.POLLIN)
        if self.report is not None:
            poll.register(self.report, select.POLLIN)
        for s in self.streams:
            if s.out.pending:
                if s.out.poll:
                    poll.register(s.out.fd, select.POLLOUT)
                else:
                    wait = 0
            elif s.source is not None:
                poll.register(s.source, select.POLLIN)
                if s.masker.waiting():
                    left = max(0, s.since + WAIT - now)
                    wait = left if wait is None else min(wait, left)
        t = self.terminal
        if t and not t.gone:
            if t.before is None:  # in the background, until `fg`
                wait = 0.5 if wait is None else min(wait, 0.5)
            elif self.typed:
                poll.register(t.master, select.POLLOUT | (select.POLLIN if not self.streams[0].out.pending
                                                          and self.streams[0].source is not None else 0))
            else:
                poll.register(t.fd, select.POLLIN)
        ready = dict(poll.poll(None if wait is None else wait * 1000 + 1))

        if self.signals in ready:
            for number, from_terminal, sender in self._told():
                if sender != os.getpid() or number == signal.SIGCHLD:
                    self._signal(number, from_terminal)
        if self.report in ready:
            self._reported()
        for s in self.streams:
            self._move(s, ready)
        if t and not t.gone:
            if t.before is None:
                t.take()
            elif self.typed:
                if ready.get(t.master, 0) & select.POLLOUT:
                    with contextlib.suppress(BlockingIOError, OSError):
                        del self.typed[:os.write(t.master, self.typed)]
            elif t.fd in ready:
                try:
                    typed = os.read(t.fd, 4096)
                    self._tell_the_others(typed)
                    self.typed += typed
                    t.gone = not self.typed
                except OSError:
                    t.gone = True  # the terminal is gone; so says SIGHUP

    def _move(self, s, ready):
        out = s.out
        if out.pending:
            if not out.poll or out.fd in ready:
                out.write()
        elif s.source is not None:
            if ready.get(s.source, 0) & ~select.POLLOUT:
                if not s.read():
                    s.close()
            elif s.masker.waiting() and time.monotonic() >= s.since + WAIT:
                out.pending += s.masker.let_out()
        if out.gone and not self.terminal and s.source is not None:
            s.close()  # so the command hears it, as it would have
            out.pending.clear()

    def close(self):
        if self.terminal:
            self.terminal.give_back()
            os.close(self.terminal.master)
        for s in self.streams:
            if s.source is not None and not s.pty:
                os.close(s.source)
            s.source = None
        for fd in (self.signals, self.report):
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)
        self.report = None


def wanted(flag, by_agent):
    """Whether to mask: --mask or --no-mask, else KEYS_MASK (1, or `agent` for
    agents only). A value it doesn't know masks."""
    if flag is not None:
        return flag
    setting = os.environ.get("KEYS_MASK", "").strip().lower()
    if setting in ("agent", "agents"):
        return by_agent
    return setting not in ("", "0", "no", "off", "false")
