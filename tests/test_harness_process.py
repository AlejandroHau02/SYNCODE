"""Command supervision and output bounds (hardening audit HD-03, HD-04).

Benign fixtures only: child processes sleep and write their own PID. Every
test checks the observable contract: PIDs gone, directories released, bounded
retention while the command runs, masking before truncation.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_support import HarnessCase, python_command  # noqa: E402

import harness_checks  # noqa: E402

FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            return handle.read().rsplit(b")", 1)[1].split()[0] != b"Z"
    except OSError:
        return True


def wait_dead(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return not pid_alive(pid)


def spawner(pid_file: Path, parent_sleep: float, child_cwd: str = ".") -> list[str]:
    """Parent that starts a sleeping grandchild recording its PID, then sleeps."""
    child = (f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
             "time.sleep(60)")
    code = ("import subprocess, sys, time, os; "
            f"subprocess.Popen([sys.executable, '-c', {child!r}], cwd={child_cwd!r}); "
            f"deadline = time.time() + 10\n"
            f"while not os.path.exists({str(pid_file)!r}) and time.time() < deadline: time.sleep(0.02)\n"
            f"print('started', flush=True); time.sleep({parent_sleep})")
    return python_command(code)


class SupervisionTests(HarnessCase):
    def run_cmd(self, argv, timeout=60):
        return harness_checks.run_command(self.project, {"id": "t", "run": argv, "timeout": timeout})

    def grandchild(self, pid_file: Path) -> int:
        return int(pid_file.read_text(encoding="utf-8"))

    def test_timeout_stops_every_descendant_and_releases_the_directory(self):
        # The audit saw WinError 32/5 when removing the temporary project after
        # this scenario: a surviving grandchild held its working directory.
        work = self.project / "work"
        work.mkdir()
        pid_file = self.base / "grandchild.pid"
        started = time.monotonic()
        result = self.run_cmd(spawner(pid_file, 60, child_cwd=str(work)), timeout=3)
        self.assertEqual(result.status, "error", result)
        self.assertIn("timed out", result.summary)
        self.assertLess(time.monotonic() - started, 3 + harness_checks.CLEANUP_TIMEOUT + 5)
        self.assertTrue(wait_dead(self.grandchild(pid_file)), "grandchild survived the timeout")
        shutil.rmtree(work)  # released: raises WinError 32 if a process still uses it

    def test_lingering_descendant_is_stopped_after_a_successful_exit(self):
        pid_file = self.base / "grandchild.pid"
        result = self.run_cmd(spawner(pid_file, 0))
        self.assertEqual(result.status, "passed", result)
        self.assertIn("1 lingering process(es) stopped", result.summary)
        self.assertTrue(wait_dead(self.grandchild(pid_file)))

    def test_unconfirmed_cleanup_is_an_explicit_error(self):
        with mock.patch.object(harness_checks._Supervisor, "alive", lambda self: 1), \
                mock.patch.object(harness_checks, "CLEANUP_TIMEOUT", 0.2):
            result = self.run_cmd(python_command("print('done')"))
        self.assertEqual(result.status, "error")
        self.assertIn("could not confirm", result.summary)

    @unittest.skipUnless(os.name == "nt", "suspended creation is the Windows mechanism")
    def test_containment_failure_stops_the_command_before_it_runs(self):
        marker = self.base / "ran.txt"

        def refuse(self, process):
            self.process = process
            raise OSError(5, "simulated assignment failure")
        with mock.patch.object(harness_checks._Supervisor, "attach", refuse):
            result = self.run_cmd(python_command(f"open({str(marker)!r}, 'w').write('x')"))
        self.assertEqual(result.status, "error")
        self.assertIn("could not contain", result.summary)
        time.sleep(0.5)
        self.assertFalse(marker.exists(), "the command ran without containment")


class DrainCancellationTests(unittest.TestCase):
    """RV-03: a pipe held open outside the supervised tree never blocks cleanup."""

    def test_cancel_ends_a_drain_whose_pipe_stays_open(self):
        read_fd, write_fd = os.pipe()
        reader = os.fdopen(read_fd, "rb")
        try:
            drain = harness_checks._Drain(reader)
            drain.start()
            os.write(write_fd, b"partial output\n")
            time.sleep(0.3)
            started = time.monotonic()
            drain.cancel()
            self.assertFalse(drain.is_alive())
            self.assertLess(time.monotonic() - started, 1.5)
            reader.close()  # no reader left: closing cannot block
            self.assertIn("partial output", drain.text())
        finally:
            os.close(write_fd)

    @unittest.skipUnless(os.name == "posix", "a new session escapes a POSIX process group")
    def test_writer_outside_the_group_is_an_explicit_error_within_the_bound(self):
        pid_file = self.tmp / "escaped.pid"
        code = ("import subprocess, sys\n"
                f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                "start_new_session=True)\n"
                f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n")
        started = time.monotonic()
        with mock.patch.object(harness_checks, "CLEANUP_TIMEOUT", 1):
            result = harness_checks.run_command(self.tmp, {"id": "t", "run": python_command(code),
                                                           "timeout": 30})
        try:
            self.assertEqual(result.status, "error", result)
            self.assertIn("could not confirm", result.summary)
            self.assertLess(time.monotonic() - started, 15)
        finally:
            os.kill(int(pid_file.read_text()), 9)

    def setUp(self):
        import tempfile
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()


class OutputBoundTests(HarnessCase):
    def run_cmd(self, code):
        return harness_checks.run_command(self.project, {"id": "t", "run": python_command(code),
                                                         "timeout": 120})

    def test_retention_is_bounded_while_the_command_runs(self):
        peaks = []
        drains = []
        original_run, real_read = harness_checks._Drain.run, harness_checks.os.read

        def measured(self):
            drains.append(self)
            original_run(self)

        def read(fd, size):
            # Retained bytes at every read of the drained pipe, while the command runs.
            for drain in drains:
                if drain.fd == fd:
                    peaks.append(len(drain.tail))
            return real_read(fd, size)
        with mock.patch.object(harness_checks._Drain, "run", measured), \
                mock.patch.object(harness_checks.os, "read", read), \
                mock.patch("tempfile.TemporaryFile", side_effect=AssertionError("no temp file")):
            result = self.run_cmd("import sys\nfor _ in range(200): sys.stdout.write('x' * 50000 + '\\n')\nprint('END')")
        self.assertEqual(result.status, "passed", result)
        self.assertLessEqual(max(peaks), harness_checks.MAX_RETAINED_BYTES)
        detail = result.details[0]
        self.assertLessEqual(len(detail), harness_checks.MAX_OUTPUT_CHARS)
        produced = int(detail.split("[output truncated: ", 1)[1].split(" ", 1)[0])
        self.assertGreaterEqual(produced, 200 * 50001)
        self.assertTrue(detail.rstrip().endswith("END"))

    def test_masking_happens_before_the_final_cut(self):
        # The cut used to precede masking: a credential straddling the boundary
        # left an unrecognised fragment of itself in the evidence.
        tail = harness_checks.MAX_OUTPUT_CHARS - 10  # the old cut fell inside the key
        code = f"import sys; sys.stdout.write('{FAKE_KEY}' + 'y' * {tail})"
        result = self.run_cmd(code)
        detail = "".join(result.details)
        for start in range(0, len(FAKE_KEY) - 6):
            self.assertNotIn(FAKE_KEY[start:start + 7], detail)

    def test_short_output_is_kept_whole_and_masked(self):
        result = self.run_cmd(f"print('token {FAKE_KEY}')")
        self.assertEqual(result.details, ["token [redacted aws-access-key-id]\n"])


if __name__ == "__main__":
    unittest.main()
