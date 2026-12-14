"""Tests for incremental USB mirroring of session CSVs."""

from __future__ import annotations

import errno
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from session_log_paths import usb_enabled, usb_interval_s, usb_volume_label  # noqa: E402
from usb_log_mirror import (  # noqa: E402
    STATE_ERROR,
    STATE_MIRRORING,
    STATE_READY,
    STATE_SAFE_TO_REMOVE,
    STATE_WAITING,
    UsbLogMirror,
    append_new_bytes,
    find_volume_mount,
    unmount_volume,
)


class AppendNewBytesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_copies_only_new_bytes(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        source.write_bytes(b"header\n")
        self.assertEqual(append_new_bytes(source, dest), 7)
        self.assertEqual(dest.read_bytes(), b"header\n")

        source.write_bytes(b"header\nrow1\n")
        self.assertEqual(append_new_bytes(source, dest), 5)
        self.assertEqual(dest.read_bytes(), b"header\nrow1\n")
        self.assertEqual(append_new_bytes(source, dest), 0)

    def test_truncates_stale_tail_instead_of_rewriting(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        dest.parent.mkdir()
        source.write_bytes(b"abc")
        dest.write_bytes(b"abcdef")
        self.assertEqual(append_new_bytes(source, dest), 0)
        self.assertEqual(dest.read_bytes(), b"abc")

    def test_stale_tail_is_truncated_even_with_no_write_budget(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        dest.parent.mkdir()
        source.write_bytes(b"abc")
        dest.write_bytes(b"abcdef")
        self.assertEqual(append_new_bytes(source, dest, max_bytes=0), 0)
        self.assertEqual(dest.read_bytes(), b"abc")

    def test_rewrites_when_destination_prefix_differs(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        dest.parent.mkdir()
        source.write_bytes(b"abc")
        dest.write_bytes(b"xyzdef")
        self.assertEqual(append_new_bytes(source, dest), 3)
        self.assertEqual(dest.read_bytes(), b"abc")

    def test_max_bytes_limits_one_pass(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        source.write_bytes(b"abcdefghij")
        self.assertEqual(append_new_bytes(source, dest, max_bytes=4), 4)
        self.assertEqual(dest.read_bytes(), b"abcd")
        self.assertEqual(append_new_bytes(source, dest, max_bytes=100), 6)
        self.assertEqual(dest.read_bytes(), b"abcdefghij")

    def test_max_bytes_zero_does_not_create_the_file(self) -> None:
        source = self.root / "src.csv"
        dest = self.root / "usb" / "src.csv"
        source.write_bytes(b"abcdef")
        self.assertEqual(append_new_bytes(source, dest, max_bytes=0), 0)
        self.assertFalse(dest.exists())


class FindVolumeMountTests(unittest.TestCase):
    def test_override_path_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = {"logging": {"usb": {"mount_path": tmp}}}
            self.assertEqual(find_volume_mount(config), Path(tmp))
        missing = {"logging": {"usb": {"mount_path": "/no/such/usb-stick"}}}
        self.assertIsNone(find_volume_mount(missing))

    def test_empty_override_is_ignored(self) -> None:
        self.assertIsNone(find_volume_mount({"logging": {"usb": {"mount_path": ""}}}))


class UsbLogMirrorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.source = self.root / "logs"
        self.usb = self.root / "usb"
        self.source.mkdir()
        self.usb.mkdir()
        self._mount: Path | None = self.usb
        self._unmounts: list[Path] = []
        self._events: list[tuple[str, str]] = []
        self.config = {
            "logging": {
                "directory": str(self.source),
                "usb": {
                    "enabled": True,
                    "volume_label": "SPINELOGS",
                    "destination_subdir": "logs",
                    "interval_s": 0.2,
                },
            }
        }
        self.mirror = UsbLogMirror(
            self.config,
            source_directory=self.source,
            find_mount=lambda: self._mount,
            unmount=self._fake_unmount,
            on_event=lambda event, message: self._events.append((event, message)),
        )

    def _fake_unmount(self, mount: Path) -> tuple[bool, str]:
        self._unmounts.append(mount)
        return True, f"unmounted {mount}"

    def tearDown(self) -> None:
        self.mirror.stop()
        self._tmpdir.cleanup()

    def test_disabled_does_not_start(self) -> None:
        config = {"logging": {"usb": {"enabled": False}}}
        mirror = UsbLogMirror(config, source_directory=self.source)
        self.assertFalse(usb_enabled(config))
        mirror.start()
        self.assertFalse(mirror.is_running)
        self.assertEqual(mirror.status().state, "disabled")

    def test_stick_is_not_written_until_save(self) -> None:
        sensors = self.source / "20260819_140000_sensors.csv"
        sensors.write_text("h\n", encoding="utf-8")
        self.mirror.start()
        self._wait_for(lambda: self.mirror.status().state == STATE_READY)
        dest = self.usb / "logs" / "20260819_140000_sensors.csv"
        self.assertFalse(dest.exists())
        self.assertTrue(self.mirror.status().can_eject)

        sensors.write_text("h\n1\n", encoding="utf-8")
        (self.source / "20260819_140000_status_and_errors.csv").write_text(
            "e\n", encoding="utf-8"
        )
        time.sleep(0.4)
        self.assertFalse(dest.exists())

        self.mirror.request_save()
        self._wait_for(lambda: dest.exists() and self.mirror.status().state == STATE_READY)
        self.assertEqual(dest.read_text(encoding="utf-8"), "h\n1\n")
        self.assertEqual(self._unmounts, [])
        self.assertTrue(self.mirror.status().can_eject)

        sensors.write_text("h\n1\n2\n", encoding="utf-8")
        self.mirror.request_save()
        self._wait_for(lambda: dest.read_text(encoding="utf-8") == "h\n1\n2\n")
        self.assertEqual(self.mirror.status().state, STATE_READY)
        self.assertEqual(self._unmounts, [])

        self.mirror.request_eject()
        self._wait_for(lambda: self.mirror.status().state == STATE_SAFE_TO_REMOVE)
        self.assertEqual(dest.read_text(encoding="utf-8"), "h\n1\n2\n")
        self.assertEqual(
            (self.usb / "logs" / "20260819_140000_status_and_errors.csv").read_text(
                encoding="utf-8"
            ),
            "e\n",
        )
        self.assertEqual(self.mirror.status().message, "Unplug now")
        self.assertEqual(self._unmounts, [self.usb])

    def test_waiting_when_usb_absent(self) -> None:
        self._mount = None
        self.mirror.start()
        time.sleep(0.3)
        self.assertEqual(self.mirror.status().state, STATE_WAITING)
        self.assertFalse(self.mirror.status().can_eject)
        self.assertEqual(self._events, [])

    def test_repeated_usb_failure_is_logged_once(self) -> None:
        (self.usb / "logs").write_text("not a directory", encoding="utf-8")
        (self.source / "sensors.csv").write_text("h\n", encoding="utf-8")
        self.mirror._copy_available(final=False)
        self.mirror._copy_available(final=False)
        self.mirror._emit(
            "usb",
            "USB copy failed: [Errno 5] Input/output error",
            error=True,
        )
        failures = [
            message
            for _event, message in self._events
            if "not writable" in message or "copy failed" in message
        ]
        self.assertEqual(failures, [self._events[0][1]])
        self.assertIn("not writable", failures[0])

    def test_usb_error_stays_once_after_recovery(self) -> None:
        (self.usb / "logs").write_text("not a directory", encoding="utf-8")
        (self.source / "sensors.csv").write_text("h\n", encoding="utf-8")
        self.mirror._copy_available(final=False)
        (self.usb / "logs").unlink()
        self.mirror._copy_available(final=False)
        self.assertEqual(self.mirror.status().state, STATE_MIRRORING)
        shutil.rmtree(self.usb / "logs")
        (self.usb / "logs").write_text("not a directory", encoding="utf-8")
        self.mirror._copy_available(final=False)
        failures = [
            message
            for _event, message in self._events
            if "not writable" in message or "copy failed" in message
        ]
        self.assertEqual(len(failures), 1)
        self.assertTrue(any("Copying to" in message for _event, message in self._events))

    def test_replug_does_not_write_until_save_again(self) -> None:
        (self.source / "a.csv").write_text("one\n", encoding="utf-8")
        self.mirror.start()
        self._wait_for(lambda: self.mirror.status().state == STATE_READY)
        dest = self.usb / "logs" / "a.csv"
        self.assertFalse(dest.exists())
        self.mirror.request_eject()
        self._wait_for(lambda: self.mirror.status().state == STATE_SAFE_TO_REMOVE)
        self.assertEqual(dest.read_text(encoding="utf-8"), "one\n")
        self.assertEqual(self._unmounts, [self.usb])

        (self.source / "a.csv").write_text("one\ntwo\n", encoding="utf-8")
        time.sleep(0.4)
        self.assertEqual(dest.read_text(encoding="utf-8"), "one\n")

        self._mount = None
        time.sleep(0.4)
        self._mount = self.usb
        self._wait_for(lambda: self.mirror.status().state == STATE_READY)
        self.assertEqual(dest.read_text(encoding="utf-8"), "one\n")
        self.mirror.request_eject()
        self._wait_for(lambda: dest.read_text(encoding="utf-8") == "one\ntwo\n")
        self._wait_for(lambda: self.mirror.status().state == STATE_SAFE_TO_REMOVE)

    def test_stop_does_not_write_the_stick(self) -> None:
        source = self.source / "late.csv"
        source.write_text("abc\n", encoding="utf-8")
        self.mirror.start()
        self._wait_for(lambda: self.mirror.status().state == STATE_READY)
        source.write_text("abc\ndef\n", encoding="utf-8")
        self.mirror.stop()
        self.assertFalse((self.usb / "logs").exists())

    def test_volume_label_default(self) -> None:
        self.assertEqual(usb_volume_label({}), "SPINELOGS")

    def test_base_disk_strips_the_partition(self) -> None:
        from usb_log_mirror import _base_disk

        self.assertEqual(_base_disk("sda1"), "sda")
        self.assertEqual(_base_disk("mmcblk0p2"), "mmcblk0")
        self.assertEqual(_base_disk("nvme0n1p1"), "nvme0n1")

    def test_poll_interval_does_not_mean_a_write_interval(self) -> None:
        self.assertGreater(usb_interval_s({}), 0.0)

    def test_io_error_stops_further_writes_until_unplug(self) -> None:
        (self.source / "a.csv").write_text("hello\n", encoding="utf-8")
        calls: list[int] = []

        def boom(source: Path, dest: Path, chunk_size: int = 64 * 1024, max_bytes: int | None = None) -> int:
            calls.append(1)
            raise OSError(errno.EIO, "Input/output error")

        with patch("usb_log_mirror.append_new_bytes", side_effect=boom):
            self.mirror._copy_available(final=False)
            self.mirror._copy_available(final=False)
        self.assertEqual(calls, [1])
        self.assertTrue(self.mirror._writes_paused)
        self.assertEqual(self.mirror.status().state, STATE_ERROR)
        self.assertIn("paused", self.mirror.status().message.casefold())
        self.assertFalse((self.usb / "logs" / "a.csv").exists())

        self._mount = None
        self.mirror._copy_available(final=False)
        self.assertFalse(self.mirror._writes_paused)
        self._mount = self.usb
        self.mirror._copy_available(final=False)
        self.assertEqual((self.usb / "logs" / "a.csv").read_text(encoding="utf-8"), "hello\n")

    def test_almost_full_skips_writes_until_space_returns(self) -> None:
        (self.source / "a.csv").write_text("hello\n", encoding="utf-8")
        with patch("usb_log_mirror.disk_free_bytes", return_value=1024):
            self.mirror._copy_available(final=False)
        self.assertFalse((self.usb / "logs" / "a.csv").exists())
        self.assertEqual(self.mirror.status().state, STATE_ERROR)
        self.assertIn("almost full", self.mirror.status().message.casefold())
        self.assertFalse(self.mirror._writes_paused)

        self.mirror._copy_available(final=False)
        self.assertEqual((self.usb / "logs" / "a.csv").read_text(encoding="utf-8"), "hello\n")
        self.assertEqual(self.mirror.status().state, STATE_MIRRORING)

    def _wait_for(self, predicate, timeout_s: float = 3.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                if predicate():
                    return
            except OSError:
                pass
            time.sleep(0.05)
        self.fail(f"condition not met within {timeout_s}s")


class UnmountVolumeTests(unittest.TestCase):
    def test_does_not_power_off_when_unmount_fails(self) -> None:
        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(list(command))

            class Result:
                returncode = 1
                stderr = "target is busy"
                stdout = ""

            return Result()

        mount = Path("/media/pi/SPINELOGS")
        with (
            patch("usb_log_mirror.subprocess.run", side_effect=fake_run),
            patch(
                "usb_log_mirror._linux_mounts",
                return_value=[(Path("/dev/sdb1"), mount)],
            ),
            patch("usb_log_mirror.sync_mount"),
            patch("usb_log_mirror.sys.platform", "linux"),
        ):
            ok, message = unmount_volume(mount)
        self.assertFalse(ok)
        self.assertIn("busy", message)
        self.assertTrue(any(command[1] == "unmount" for command in calls if command[0] == "udisksctl"))
        self.assertFalse(any(len(command) > 1 and command[1] == "power-off" for command in calls))

    def test_powers_off_only_after_unmount(self) -> None:
        calls: list[list[str]] = []

        def fake_run(command, **kwargs):
            calls.append(list(command))

            class Result:
                returncode = 0
                stderr = ""
                stdout = ""

            return Result()

        mount = Path("/media/pi/SPINELOGS")
        with (
            patch("usb_log_mirror.subprocess.run", side_effect=fake_run),
            patch(
                "usb_log_mirror._linux_mounts",
                return_value=[(Path("/dev/sdb1"), mount)],
            ),
            patch("usb_log_mirror.sync_mount"),
            patch("usb_log_mirror.sys.platform", "linux"),
        ):
            ok, _message = unmount_volume(mount)
        self.assertTrue(ok)
        self.assertEqual(
            [command[1] if command[0] == "udisksctl" else command[0] for command in calls],
            ["unmount", "power-off"],
        )


class UsbStatusUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PyQt6.QtWidgets import QApplication
        except Exception as exc:
            raise unittest.SkipTest(f"PyQt6 unavailable on this host: {exc}") from exc
        cls._app = QApplication.instance() or QApplication([])

    def test_service_tab_eject_button_tracks_status(self) -> None:
        from gui import ServiceTab

        tab = ServiceTab()
        saved = []
        clicked = []
        tab.on_usb_save_callback = lambda: saved.append(True)
        tab.on_usb_eject_callback = lambda: clicked.append(True)
        tab.update_usb_status("waiting", "Insert a stick labeled SPINELOGS", False)
        self.assertFalse(tab.usb_eject_button.isEnabled())
        self.assertEqual(tab.usb_save_button.text(), "Save to USB")
        self.assertEqual(tab.usb_eject_button.text(), "Eject")
        self.assertFalse(tab.usb_save_button.isEnabled())
        tab.update_usb_status(
            "ready",
            "USB ready. Save to USB copies the new logs.",
            True,
        )
        self.assertTrue(tab.usb_save_button.isEnabled())
        self.assertTrue(tab.usb_eject_button.isEnabled())
        self.assertIn("Save to USB", tab.usb_status_label.text())
        tab.usb_save_button.click()
        self.assertEqual(saved, [True])
        tab.update_usb_status("mirroring", "Saving…", False)
        self.assertFalse(tab.usb_save_button.isEnabled())
        self.assertFalse(tab.usb_eject_button.isEnabled())
        self.assertEqual(tab.usb_save_button.text(), "Saving…")
        tab.update_usb_status("ready", "Saved. You can save again.", True)
        tab.usb_eject_button.click()
        self.assertEqual(clicked, [True])
        tab.update_usb_status("ejecting", "Ejecting…", False)
        self.assertFalse(tab.usb_save_button.isEnabled())
        self.assertFalse(tab.usb_eject_button.isEnabled())
        self.assertEqual(tab.usb_eject_button.text(), "Ejecting…")
        tab.update_usb_status("safe_to_remove", "Unplug now", False)
        self.assertFalse(tab.usb_eject_button.isEnabled())

    def test_pressure_log_button_sits_with_save_and_toggles(self) -> None:
        from gui import ServiceTab

        tab = ServiceTab()
        calls = []
        tab.on_pressure_log_toggle_callback = lambda enabled: calls.append(enabled) or True
        self.assertFalse(tab.pressure_log_button.isEnabled())
        self.assertEqual(tab.pressure_log_button.text(), "Pressure log")
        tab.set_pressure_log_available(True)
        self.assertTrue(tab.pressure_log_button.isEnabled())
        tab.pressure_log_button.click()
        self.assertEqual(calls, [True])
        self.assertEqual(tab.pressure_log_button.text(), "Logging pressure")
        tab.pressure_log_button.click()
        self.assertEqual(calls, [True, False])
        self.assertEqual(tab.pressure_log_button.text(), "Pressure log")

        tab.on_pressure_log_toggle_callback = lambda enabled: False
        tab.pressure_log_button.click()
        self.assertFalse(tab.pressure_log_button.isChecked())
        self.assertEqual(tab.pressure_log_button.text(), "Pressure log")

        tab.resize(760, 120)
        tab.show()
        cls_app = self._app
        cls_app.processEvents()
        save_right = tab.usb_save_button.geometry().right()
        eject_left = tab.usb_eject_button.geometry().left()
        eject_right = tab.usb_eject_button.geometry().right()
        pressure_left = tab.pressure_log_button.geometry().left()
        self.assertGreater(eject_left, save_right)
        self.assertGreater(pressure_left, eject_right + 24)


if __name__ == "__main__":
    unittest.main()
