"""A browser started for a headless run must not outlive it (E-09, P5.3; found 20.11.2026).

An Edge started for a PDF export on 17.11.2026 kept running for days as a visible InPrivate window with the
run's private profile folder and explorer.exe as parent; its 563 MB profile stayed in the temp folder.
`remove_profile` now stops every process that names the run's profile folder and deletes the folder.
The tests use a stand-in process (Python) that holds a file in the profile open, like a running browser.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tokenometer.output import headless, lockers

PROGRAM = Path(sys.executable).name  # the stand-in plays the browser

_HOLD = ("import sys, time\n"
         "f = open(sys.argv[1], 'w')\n"
         "print('ready', flush=True)\n"
         "time.sleep(120)\n")


def _start_holder(profile: Path) -> subprocess.Popen:
    """A process whose command line names `profile` (like --user-data-dir) and keeps a file in it open."""
    proc = subprocess.Popen([sys.executable, "-c", _HOLD, str(profile / "lockfile"), f"--user-data-dir={profile}"],
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    if proc.stdout.readline().strip() != "ready":
        proc.kill()
        raise RuntimeError("holder did not start")
    return proc


class RemoveProfileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="tokenometer-headless-"))
        self.procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(10)
            if proc.stdout:
                proc.stdout.close()
        shutil.rmtree(self.work, ignore_errors=True)

    def _holder(self, name: str) -> tuple[Path, subprocess.Popen]:
        profile = Path(tempfile.mkdtemp(prefix=f"profile-{name}-", dir=self.work))
        proc = _start_holder(profile)
        self.procs.append(proc)
        return profile, proc

    def test_empty_profile_goes_without_process_search(self) -> None:
        profile = Path(tempfile.mkdtemp(prefix="profile-", dir=self.work))
        (profile / "Default").mkdir()
        with mock.patch.object(headless, "stray_pids", return_value=[]) as find:
            self.assertTrue(headless.remove_profile(profile, settle=0.1))
        self.assertFalse(profile.exists())
        if sys.platform == "win32":
            find.assert_not_called()  # the common case costs no PowerShell start

    def test_finds_only_processes_of_this_profile(self) -> None:
        mine, proc = self._holder("mine")
        other, other_proc = self._holder("other")
        pids = headless.stray_pids(mine, PROGRAM)
        self.assertIn(proc.pid, pids)
        self.assertNotIn(other_proc.pid, pids)

    @unittest.skipUnless(sys.platform == "win32", "program-name filter is the Windows safeguard")
    def test_other_program_is_never_stopped(self) -> None:
        profile, proc = self._holder("scanner")  # e.g. a virus scanner reading a file of the profile
        self.assertEqual(headless.stray_pids(profile, "msedge.exe"), [])
        self.assertFalse(headless.remove_profile(profile, "msedge.exe", settle=0.1))
        self.assertIsNone(proc.poll())
        self.assertEqual(lockers.image_name(proc.pid), PROGRAM)

    def test_stops_leftover_process_and_deletes_folder(self) -> None:
        profile, proc = self._holder("left")
        other, other_proc = self._holder("keep")
        self.assertTrue(headless.remove_profile(profile, PROGRAM, settle=0.2))
        self.assertFalse(profile.exists())
        self.assertIsNotNone(proc.wait(10))
        self.assertIsNone(other_proc.poll(), "a process of another profile was stopped")
        self.assertTrue(other.exists())

    def test_without_process_list_nothing_is_stopped(self) -> None:
        profile, proc = self._holder("nolist")
        with (mock.patch.object(lockers, "locking_pids", side_effect=OSError("no restart manager")),
              mock.patch.object(headless.subprocess, "run", side_effect=OSError("no ps"))):
            self.assertEqual(headless.stray_pids(profile, PROGRAM), [])
            gone = headless.remove_profile(profile, PROGRAM, settle=0.1)
        self.assertIsNone(proc.poll())
        if sys.platform == "win32":
            self.assertFalse(gone)  # the open file keeps the folder; reported, not hidden
            self.assertTrue(profile.exists())

    def test_run_cleans_up_after_timeout(self) -> None:
        seen: list[Path] = []
        real = headless.remove_profile

        def record(profile: Path, program: str | None = None, settle: float = 1.0) -> bool:
            seen.append(profile)
            self.assertEqual(program, "msedge.exe")
            return real(profile, program, settle=0.1)

        boom = subprocess.TimeoutExpired(cmd="msedge", timeout=1)
        with mock.patch.object(headless.subprocess, "run", side_effect=boom) as run, \
                mock.patch.object(headless, "remove_profile", side_effect=record):
            with self.assertRaises(subprocess.TimeoutExpired):
                headless._run(Path("msedge.exe"), "about:blank", [], self.work, 800, 600, 1)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())
        # the browser's temp files land inside the profile and go with it (empty Importer_* folders, S16)
        env = run.call_args.kwargs["env"]
        self.assertEqual(Path(env["TEMP"]).parent, seen[0])
        self.assertEqual(env["TMP"], env["TEMP"])


if __name__ == "__main__":
    unittest.main()
