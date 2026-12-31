"""keys run --mask: no key comes through, and the command can't tell."""

import contextlib
import fcntl
import os
import pty
import random
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
import unittest.mock

from helpers import ROOT, SECRET, add, run, FakeStore

from keyslib import mask

OTHER = "hf_LEAKCANARYabcdefghijklmnopZq"
LABEL = "[main sk-…a3f2]"
# keys, with two fake keys in memory: MAIN_API_KEY and HF_TOKEN.
KEYS = r"""
import os, sys
real = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR",)}
sys.path[:0] = [%r, %r]
import helpers
from keyslib import cli
store = helpers.FakeStore()
helpers.add(store, "main", "OpenRouter", "--var", "MAIN_API_KEY", secret=helpers.SECRET)
helpers.add(store, "hf", "HuggingFace", secret=%r)
sys.exit(cli.main(["run", "--key", "main", "--key", "hf", "-q", *sys.argv[1:]], store))
""" % (str(ROOT), str(ROOT / "tests"), OTHER)


def keys(*argv):
    return [sys.executable, "-c", KEYS, "--mask", "--", *argv]


def py(code):
    return keys(sys.executable, "-c", "import os, sys, time, signal\nK = os.environ['MAIN_API_KEY']\n" + code)


class MaskerTest(unittest.TestCase):
    def masker(self, *values):
        return mask.Masker([(v, "<%d>" % i) for i, v in enumerate(values)])

    def test_cut_anywhere(self):
        text = ("a %s b%s%s" % (SECRET, SECRET, OTHER)).encode()
        for i in range(len(text) + 1):
            for j in (i, i + 1, i + 7):
                m = self.masker(SECRET, OTHER)
                self.assertEqual(m.feed(text[:i]) + m.feed(text[i:j]) + m.feed(text[j:]) + m.end(), b"a <0> b<0><1>")

    def test_a_byte_at_a_time_with_pauses(self):
        m, out = self.masker(SECRET), b""
        for b in ("sk-or " + SECRET + " s").encode():
            out += m.feed(bytes([b]))
            if m.waiting():
                out += m.let_out()
        self.assertEqual(out + m.end(), b"sk-or sk-or-v1-<0> s")  # the part that says whose it is may come early

    def test_one_key_starts_like_another(self):
        long, short = SECRET + "XYZ12345", SECRET
        for text, want in ((long, b"<0>"), (short + "XYQ", b"<1>XYQ"), (short, b"<1>")):
            for i in range(len(text)):
                m = self.masker(long, short)
                self.assertEqual(m.feed(text[:i].encode()) + m.feed(text[i:].encode()) + m.end(), want)

    def test_a_key_cut_at_the_end(self):
        m = self.masker(SECRET)
        self.assertEqual(m.feed(b"x" + SECRET[:-1].encode()) + m.end(), b"x<0>")
        self.assertEqual(m.feed(SECRET[:6].encode()) + m.end(), SECRET[:6].encode())

    def test_against_a_plain_replace(self):
        rng = random.Random(7)
        for _ in range(3000):
            values = list({"".join(rng.choice("ab") for _ in range(rng.randint(8, 11))) for _ in range(2)})
            text = "".join(rng.choice("ab") for _ in range(rng.randint(0, 80)))
            by_length = sorted(values, key=len, reverse=True)
            want = re.sub("|".join(by_length), lambda m: "<%d>" % values.index(m.group()), text)
            m, out, at = self.masker(*values), b"", 0
            while at < len(text):
                n = rng.randint(1, 9)
                out += m.feed(text[at:at + n].encode())
                if rng.random() < 0.3 and m.waiting():
                    out += m.let_out()
                    want = None  # a few bytes come early: only check nothing leaks
                at += n
            out = (out + m.end()).decode()
            if want is not None:
                self.assertEqual(out, want)
            if want is None:
                for v in values:
                    self.assertNotIn(v, out)

    def test_wanted(self):
        with unittest.mock.patch.dict(os.environ):
            for setting, person, agent in ((None, False, False), ("0", False, False), ("1", True, True), ("agent", False, True),
                                           ("whatever", True, True)):
                os.environ.pop("KEYS_MASK", None)
                if setting is not None:
                    os.environ["KEYS_MASK"] = setting
                self.assertEqual((mask.wanted(None, False), mask.wanted(None, True)), (person, agent), setting)
                self.assertEqual((mask.wanted(True, False), mask.wanted(False, True)), (True, False))

    def test_said_beforehand(self):
        store = FakeStore()
        add(store, "main")
        add(store, "tiny", "Tiny", secret="abc")
        self.assertIn("would be masked", run(store, "run", "--key", "main", "--mask", "--dry-run", "--", "true").out)
        self.assertNotIn("masked", run(store, "run", "--key", "main", "--dry-run", "--", "true").out)
        with unittest.mock.patch.object(mask, "run", return_value=7) as ran:
            r = run(store, "run", "--key", "main", "--key", "tiny", "--mask", "--", "true")
        self.assertEqual(r.code, 7)
        self.assertEqual(len(ran.call_args[0][2]), 1)
        self.assertIn("TINY_API_KEY is too short to be masked", r.err)


class PipeTest(unittest.TestCase):
    def run_(self, argv, **kw):
        kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": 30, **kw}
        r = subprocess.run(argv, **kw)
        for text in (r.stdout, r.stderr):
            for secret in (SECRET[9:], OTHER[3:]):  # nor any piece of it
                for i in range(len(secret) - 7):
                    self.assertNotIn(secret[i:i + 8].encode(), text or b"")
        return r

    def test_both_streams_stay_apart(self):
        r = self.run_(py("print('out', K, end=''); print('err', K, os.environ['HF_TOKEN'], file=sys.stderr)"))
        self.assertEqual((r.returncode, r.stdout.decode()), (0, "out " + LABEL))
        self.assertEqual(r.stderr.decode(), "err %s [hf hf_…opZq]\n" % LABEL)

    def test_one_stream_keeps_its_order(self):
        code = "for i in range(300): os.write(1 + i % 2, b'%d ' % i); os.write(1 + i % 2, K.encode())"
        want = "".join("%d %s" % (i, LABEL) for i in range(300))
        self.assertEqual(self.run_(py(code), stderr=subprocess.STDOUT).stdout.decode(), want)
        with tempfile.TemporaryFile() as f:  # as agents do it
            self.run_(py(code), stdout=f, stderr=subprocess.STDOUT)
            f.seek(0)
            self.assertEqual(f.read().decode(), want)

    def test_a_lot_of_it_and_a_slow_reader(self):
        lines = 60000
        p = subprocess.Popen(py("for i in range(%d): print(i, K)" % lines), stdout=subprocess.PIPE)
        time.sleep(0.5)
        out = p.communicate(timeout=30)[0].decode()
        self.assertEqual(out, "".join("%d %s\n" % (i, LABEL) for i in range(lines)))

    def test_exit_codes(self):
        for code in (0, 1, 2, 77, 126, 127, 128, 130, 255):
            self.assertEqual(self.run_(keys("sh", "-c", "exit %d" % code)).returncode, code)

    def test_ended_by_a_signal(self):
        for s in (signal.SIGTERM, signal.SIGKILL, signal.SIGSEGV, signal.SIGINT, signal.SIGPIPE, signal.SIGABRT, signal.SIGHUP):
            self.assertEqual(self.run_(keys("sh", "-c", "kill -%d $$" % s)).returncode, -s)

    def test_a_command_that_isnt_there(self):
        r = self.run_(keys("no-such-command-here"))
        self.assertEqual((r.returncode, r.stderr), (1, b"keys: command not found: no-such-command-here\n"))

    def test_stdin_and_a_reader_that_leaves(self):
        self.assertEqual(self.run_(keys("cat"), stdin=None, input=b"hello " + SECRET.encode()).stdout.decode(), "hello " + LABEL)
        for masked in (True, False):
            argv = keys("yes")
            if not masked:
                argv.remove("--mask")
            p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            p.stdout.readline()
            p.stdout.close()
            self.assertEqual(p.wait(10), -signal.SIGPIPE)
            self.assertEqual(p.stderr.read(), b"")
            p.stderr.close()

    def test_signals_passed_on(self):
        code = ("signal.signal(signal.%s, lambda *a: (os.write(1, b'got it ' + K.encode() + b'\\n'), sys.exit(9)))\n"
                "print('ready', flush=True)\ntime.sleep(20)")
        for name in ("SIGTERM", "SIGHUP", "SIGINT", "SIGUSR1"):
            p = subprocess.Popen(py(code % name), stdout=subprocess.PIPE)
            self.assertEqual(p.stdout.readline(), b"ready\n")
            time.sleep(0.2)
            p.send_signal(getattr(signal, name))
            self.assertEqual((p.communicate(timeout=10)[0].decode(), p.returncode), ("got it %s\n" % LABEL, 9))

    def test_a_reader_that_takes_its_time(self):
        r = self.run_(["sh", "-c", "\"$@\" | (sleep 2.5; cat)", "x", *keys("seq", "20000")])
        self.assertEqual(len(r.stdout.splitlines()), 20000)

    def test_something_left_printing(self):
        started = time.monotonic()
        r = self.run_(keys("sh", "-c", "(for i in $(seq 100); do echo t; sleep .05; done) & sleep .1; echo hi"))
        self.assertIn(b"hi\n", r.stdout)
        self.assertLess(time.monotonic() - started, 3)

    def test_a_full_disk(self):
        with open("/dev/full", "w") as full:
            r = self.run_(keys("seq", "9"), stdout=full)
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"No space left", r.stderr)

    def test_in_the_background_of_a_script(self):
        """`command &` in a script ignores Ctrl+C: the command still does."""
        r = self.run_(["sh", "-c", "\"$@\" & wait", "x", *keys("grep", "SigIgn", "/proc/self/status")])
        self.assertEqual(int(r.stdout.split()[1], 16) & 0b1111, 0b0110)  # INT and QUIT

    def test_a_writer_hears_the_command_close_its_input(self):
        p = subprocess.Popen(keys("sh", "-c", "exec <&-; echo closed; sleep 2"), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(p.stdout.close)
        p.stdout.readline()
        with self.assertRaises(BrokenPipeError):
            os.write(p.stdin.fileno(), b"x")
        with contextlib.suppress(BrokenPipeError):
            p.stdin.close()
        self.assertEqual(p.wait(10), 0)

    def test_a_terminal_that_isnt_ours(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        p = subprocess.Popen(keys("sh", "-c", "read x; echo got $x $MAIN_API_KEY"), stdin=slave, stdout=slave, stderr=slave,
                             start_new_session=True)
        os.close(slave)
        os.write(master, b"hello\n")
        self.assertEqual(p.wait(10), 0)
        self.assertIn(b"got hello " + LABEL.encode(), os.read(master, 4096))

    def test_a_signal_while_nobody_reads(self):
        p = subprocess.Popen(keys("yes"), stdout=subprocess.PIPE)
        self.addCleanup(p.stdout.close)
        time.sleep(0.7)
        p.terminate()
        time.sleep(0.2)
        while p.stdout.read(65536):
            pass
        self.assertEqual(p.wait(10), -signal.SIGTERM)

    def test_something_left_running(self):
        started = time.monotonic()
        r = self.run_(keys("sh", "-c", "sleep 15 & echo $MAIN_API_KEY"))
        self.assertEqual(r.stdout.decode(), LABEL + "\n")
        self.assertLess(time.monotonic() - started, 8)

    def test_everything_that_prints_the_environment(self):
        for command in ("env", "printenv", "set", "export -p", "set -x; : $MAIN_API_KEY $HF_TOKEN", "cat /proc/self/environ",
                        "echo $MAIN_API_KEY >&2; exec 2>&1; env", "printf %s $MAIN_API_KEY$HF_TOKEN$MAIN_API_KEY"):
            r = self.run_(keys("sh", "-c", command))
            self.assertIn(b"[main sk-", r.stdout + r.stderr, command)

    def test_started_with_its_output_closed(self):
        for how in (">&-", "2>&-", "<&- >&- 2>&-"):
            r = subprocess.run(["sh", "-c", "%s %s run -- true %s; echo $? >&3" % (sys.executable, ROOT / "bin" / "keys", how)],
                               cwd="/", stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=lambda: os.dup2(1, 3), timeout=20)
            self.assertNotIn(b"Traceback", r.stderr, how)

    def test_keys_killed(self):
        """Nothing unmasked comes after."""
        p = subprocess.Popen(py("print(os.getpid(), flush=True)\ntime.sleep(1.5)\nprint(K, flush=True)"), stdout=subprocess.PIPE)
        child = int(p.stdout.readline())
        p.kill()
        self.assertEqual(p.communicate(timeout=10)[0], b"")
        for _ in range(50):
            if not os.path.exists("/proc/%d" % child):
                break
            time.sleep(0.1)
        else:
            self.fail("the command is still there")


class Terminal:
    """A person's terminal, with bash in it or one command."""

    def __init__(self, argv, size=(24, 80)):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update(TERM="xterm", PS1="$ ", HISTFILE="/dev/null")
            os.execvp(argv[0], argv)
        self.resize(*size)
        self.text = ""

    def resize(self, rows, cols):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def type(self, text):
        os.write(self.fd, text.encode())

    def until(self, wanted, seconds=10):
        """Read up to `wanted`; -> what came before it"""
        end = time.monotonic() + seconds
        while wanted not in self.text:
            left = end - time.monotonic()
            if left <= 0 or not self.read(left):
                raise AssertionError("no %r in %r" % (wanted, self.text[-1500:]))
        before, _, self.text = self.text.partition(wanted)
        return before

    def read(self, seconds):
        if not select.select([self.fd], [], [], seconds)[0]:
            return False
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            return False
        assert SECRET.encode() not in data
        self.text += data.decode("utf-8", "replace")
        return bool(data)

    def end(self):
        while self.read(5):
            pass
        return os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1])

    def close(self):
        with contextlib.suppress(OSError):
            os.kill(self.pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            os.close(self.fd)
        with contextlib.suppress(OSError):
            os.waitpid(self.pid, 0)


class TerminalTest(unittest.TestCase):
    def open(self, argv, **kw):
        t = Terminal(argv, **kw)
        self.addCleanup(t.close)
        return t

    def bash(self):
        """Interactive, with `masked` running keys run --mask --."""
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
            f.write("#!/bin/sh\nexec %s \"$@\"\n" % " ".join("'%s'" % a.replace("'", "'\\''") for a in keys()))
        self.addCleanup(os.unlink, f.name)
        os.chmod(f.name, 0o755)
        t = self.open(["bash", "--norc", "--noprofile", "-i"])
        t.type("bind 'set enable-bracketed-paste off'; masked() { %s \"$@\"; }; echo rea''dy\n" % f.name)
        t.until("ready\r\n")
        t.until("$ ")
        return t

    def test_a_terminal_for_the_command(self):
        t = self.open(py("print([os.isatty(i) for i in range(3)], os.get_terminal_size(), K)\nsys.exit(5)"), size=(31, 97))
        code = t.end()
        self.assertEqual((t.text, code), ("[True, True, True] os.terminal_size(columns=97, lines=31) %s\r\n" % LABEL, 5))

    def test_a_prompt_and_hidden_typing(self):
        t = self.open(py("import getpass\nprint(input('Your pas'), getpass.getpass('Secret: ') == K, open('/dev/tty').readline())"))
        t.until("Your pas")  # ends like a key starts: not stuck
        t.type("typed\n")
        t.until("Secret: ")
        time.sleep(0.1)
        t.type(SECRET + "\n")
        t.until("\n")
        t.type("more\n")
        t.until("typed True more")
        self.assertEqual(t.end(), 0)

    def test_ctrl_c_and_its_own_handler(self):
        t = self.open(py("try: print('ready', flush=True); time.sleep(20)\nexcept KeyboardInterrupt: print('stopped'); sys.exit(4)"))
        t.until("ready")
        t.type("\x03")
        t.until("stopped")
        self.assertEqual(t.end(), 4)
        t = self.open(keys("sleep", "20"))
        time.sleep(0.8)
        t.type("\x03")
        self.assertEqual(t.end(), -signal.SIGINT)

    def test_ctrl_c_stops_the_script_around_it(self):
        t = self.bash()
        t.type("(for i in 1 2 3; do echo it$i; masked sleep 8; done; echo af''ter); echo back$?\n")
        t.until("it1\r\n")
        time.sleep(0.8)
        t.type("\x03")
        self.assertNotIn("it2", t.until("$ "))
        t.type("sleep 7 | masked cat; echo ba''ck\n")
        time.sleep(0.8)
        t.type("\x03")
        t.until("$ ", 4)

    def test_errors_elsewhere(self):
        """2>file: the output still goes to a terminal."""
        with tempfile.NamedTemporaryFile() as f:
            t = self.open(["sh", "-c", "\"$@\" 2>%s" % f.name, "x", *py("print(os.isatty(1), os.isatty(2), K)\nos.write(2, K.encode())")])
            self.assertEqual(t.end(), 0)
            self.assertIn("True False " + LABEL, t.text)
            self.assertEqual(f.read().decode(), LABEL)

    def test_closes_its_terminal_for_a_while(self):
        t = self.open(keys("sh", "-c", "exec <&- >&- 2>&-; sleep .3; seq 9000 >/dev/tty; sleep .3; echo $MAIN_API_KEY >/dev/tty"))
        t.until("\n9000\r\n" + LABEL)
        self.assertEqual(t.end(), 0)

    def test_resized(self):
        t = self.open(py("signal.signal(signal.SIGWINCH, lambda *a: os.write(1, b'now %d %d' % os.get_terminal_size()))\n"
                         "print('ready', flush=True)\nwhile True: time.sleep(1)"))
        t.until("ready")
        t.resize(40, 120)
        t.until("now 120 40")

    def test_ctrl_z_and_back(self):
        t = self.bash()
        t.type("stty -a | md5sum; masked %s -c 'import time; print(\"on\", flush=True); input(); print(\"woke\")'; echo code=$?\n"
               % sys.executable)
        before = re.search(r"([0-9a-f]{32})", t.until("on\r\n"))[1]
        t.type("\x1a")
        t.until("Stopped")
        t.until("$ ")
        t.type("stty -a | md5sum; jobs\n")  # the terminal is the shell's again
        self.assertIn(before, t.until("Stopped"))
        t.until("$ ")
        t.type("fg\n")
        time.sleep(0.5)
        t.type("\n")
        t.until("woke")
        t.until("$ ")
        t.type("stty -a | md5sum\n")
        t.until(before)

    def test_ctrl_z_inside_a_script(self):
        t = self.bash()
        t.type("cat > /dev/null <<< x; (masked sleep 30; echo after)\n")
        time.sleep(1.2)
        t.type("\x1a")
        t.until("Stopped")
        t.type("fg\n")
        time.sleep(0.6)
        t.type("\x03")
        t.until("$ ")

    def test_ctrl_z_without_a_terminal_for_output(self):
        t = self.bash()
        t.type("masked sh -c 'echo $MAIN_API_KEY; sleep 1.5; echo done' | cat\n")
        t.until("\r\n" + LABEL)
        t.type("\x1a")
        t.until("Stopped")
        t.until("$ ")
        t.type("fg\n")
        t.until("\r\ndone")

    def test_fg_before_it_stopped(self):
        """The shell saw the others stop and said `fg`: too late to stop now."""
        def ends(before):
            p = subprocess.Popen([sys.executable, "-c", """if True:
                import os, signal, sys
                sys.path.insert(0, %r)
                from keyslib import mask
                signal.pthread_sigmask(signal.SIG_BLOCK, mask.WATCHED)
                relay = object.__new__(mask._Relay)
                %s
                relay._pause()""" % (str(ROOT), before)], process_group=0)
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            return not os.WIFSTOPPED(os.waitpid(p.pid, os.WUNTRACED)[1])
        self.assertFalse(ends("pass"))
        self.assertTrue(ends("os.kill(os.getpid(), signal.SIGCONT)"))
        self.assertTrue(ends("relay.woken = True"))  # it was read already

    def test_with_nobody_to_come_back_to(self):
        """No shell: Ctrl+Z does nothing, as without keys."""
        t = self.open(py("signal.signal(signal.SIGTSTP, signal.SIG_DFL)\nprint('ready', flush=True)\ntime.sleep(1.5)\nprint('done')"))
        t.until("ready")
        t.type("\x1a")
        t.until("done")
        self.assertEqual(t.end(), 0)

    def test_in_the_background_then_not(self):
        t = self.bash()
        t.type("masked sh -c 'sleep 1; read x; echo got $x' & sleep 0.5; echo still he''re\n")
        t.until("still here")  # the shell keeps its terminal
        t.type("fg\n")
        time.sleep(1.5)
        t.type("this\n")
        t.until("got this")

    @unittest.skipUnless(shutil.which("less"), "needs less")
    def test_full_screen(self):
        t = self.open(["sh", "-c", "seq 500 | \"$@\"; echo left", "x", *keys("less")])
        t.until("\n:")  # its prompt; and its keyboard is the terminal, not stdin
        t.type("G")
        t.until("500")
        t.resize(10, 60)
        time.sleep(0.3)
        t.type("q")
        t.until("left")

    def test_the_terminal_goes(self):
        t = self.open(py("print('pid', os.getpid(), flush=True)\ntime.sleep(20)"))
        t.until("pid ")
        child = int(t.until("\r"))
        os.close(t.fd)
        for _ in range(50):
            if not os.path.exists("/proc/%d" % child):
                return
            time.sleep(0.1)
        self.fail("the command is still there")


if __name__ == "__main__":
    unittest.main()
