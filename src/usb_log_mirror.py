"""Background incremental copy of session CSVs onto a USB stick.

Local ``logs/`` remains the source of truth. This module never writes from
the 10 Hz / 100 Hz logging threads: a daemon loop finds a USB stick
(any volume name, or an explicit mount path) and appends only the new bytes.

The stick is not written while a test runs. Save to USB copies the new
bytes and leaves the stick mounted, so it can be pressed again. Eject
copies anything still new, then syncs, unmounts, powers the stick off,
and says "Unplug now". A write error stops further copies until the
stick is unplugged. Power-off happens only after the volume is unmounted.
"""

from __future__ import annotations

import errno
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from session_log_paths import (
    log_directory,
    usb_destination_subdir,
    usb_enabled,
    usb_interval_s,
    usb_mount_path_override,
    usb_volume_label,
)

STATE_DISABLED = "disabled"
STATE_WAITING = "waiting"
STATE_READY = "ready"
STATE_MIRRORING = "mirroring"
STATE_CATCHING_UP = "catching_up"
STATE_ERROR = "error"
STATE_EJECTING = "ejecting"
STATE_SAFE_TO_REMOVE = "safe_to_remove"

_CHUNK_SIZE = 64 * 1024
# Full-content compare below this size. Larger files compare the ends only,
# which is enough to tell a stale tail from a different file without reading
# the whole log off the stick on every pass.
_FULL_COMPARE_LIMIT = 1024 * 1024
_PREFIX_CHECK_BYTES = 64 * 1024
# Stay this far from full. A FAT/exFAT update that hits ENOSPC rewrites
# metadata in place and is a common way a stick's filesystem, then the
# controller, gives up.
_FREE_RESERVE_BYTES = 64 * 1024 * 1024
_LINUX_MOUNT_ROOTS = (
    Path("/media"),
    Path("/run/media"),
    Path("/mnt"),
)


@dataclass(frozen=True)
class UsbMirrorStatus:
    state: str
    message: str
    mount_path: Optional[str] = None
    can_eject: bool = False
    bytes_copied: int = 0
    free_bytes: Optional[int] = None


def _unescape_mount(token: str) -> str:
    return (
        token.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _linux_mounts() -> list[tuple[Path, Path]]:
    """Return (device, mountpoint) pairs from /proc/mounts."""
    proc = Path("/proc/mounts")
    if not proc.exists():
        return []
    mounts: list[tuple[Path, Path]] = []
    try:
        text = proc.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        device = Path(_unescape_mount(parts[0]))
        mountpoint = Path(_unescape_mount(parts[1]))
        mounts.append((device, mountpoint))
    return mounts


_VIRTUAL_FSTYPES = frozenset(
    {
        "proc",
        "sysfs",
        "devtmpfs",
        "devpts",
        "tmpfs",
        "cgroup",
        "cgroup2",
        "overlay",
        "squashfs",
        "autofs",
        "bpf",
        "tracefs",
        "securityfs",
        "pstore",
        "configfs",
        "fusectl",
        "mqueue",
        "debugfs",
        "rpc_pipefs",
    }
)
_ROOT_MOUNTS = frozenset({"/", "/boot", "/boot/firmware"})


def _base_disk(device_name: str) -> str:
    """Return the whole-disk name for a partition (``sda1`` -> ``sda``)."""
    if device_name.startswith(("nvme", "mmcblk")):
        head, sep, tail = device_name.rpartition("p")
        if sep and tail.isdigit():
            return head
    stripped = device_name.rstrip("0123456789")
    return stripped or device_name


def _linux_mount_rows() -> list[tuple[str, str, str]]:
    """Return ``(device, mountpoint, fstype)`` rows from ``/proc/mounts``."""
    proc = Path("/proc/mounts")
    if not proc.exists():
        return []
    try:
        text = proc.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        rows.append(
            (
                _unescape_mount(parts[0]),
                _unescape_mount(parts[1]),
                parts[2],
            )
        )
    return rows


def _root_disks(rows: list[tuple[str, str, str]]) -> set[str]:
    disks: set[str] = set()
    for device, mountpoint, _fstype in rows:
        if mountpoint in _ROOT_MOUNTS:
            disks.add(_base_disk(Path(device).name))
    return disks


def _block_is_usb(disk: str) -> bool:
    """True when the block device sits on a USB bus, not the Pi SD card."""
    sysfs = Path("/sys/class/block") / disk / "device"
    try:
        return "/usb" in sysfs.resolve().as_posix()
    except OSError:
        return False


def _linux_usb_mounts() -> list[Path]:
    """Mounted USB filesystems, excluding the disk the Pi boots from."""
    rows = _linux_mount_rows()
    booted = _root_disks(rows)
    found: list[Path] = []
    for device, mountpoint, fstype in rows:
        if mountpoint in _ROOT_MOUNTS or fstype in _VIRTUAL_FSTYPES:
            continue
        if not device.startswith("/dev/"):
            continue
        if not any(
            mountpoint == str(root) or mountpoint.startswith(str(root) + "/")
            for root in _LINUX_MOUNT_ROOTS
        ):
            continue
        disk = _base_disk(Path(device).name)
        if disk in booted or not _block_is_usb(disk):
            continue
        path = Path(mountpoint)
        if path.is_dir():
            found.append(path)
    return sorted(found, key=lambda item: str(item))


def _windows_removable_drive() -> Optional[Path]:
    """First removable drive that has a filesystem. The name is ignored."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
    except ImportError:
        return None
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    drive_removable = 2
    name = ctypes.create_unicode_buffer(256)
    filesystem = ctypes.create_unicode_buffer(256)
    for code in range(ord("C"), ord("Z") + 1):
        root = f"{chr(code)}:\\"
        if not os.path.isdir(root):
            continue
        try:
            kind = int(kernel32.GetDriveTypeW(root))
            ok = kernel32.GetVolumeInformationW(
                root, name, 256, None, None, None, filesystem, 256
            )
        except OSError:
            continue
        if kind == drive_removable and ok and filesystem.value:
            return Path(root)
    return None


def find_volume_mount(config: dict[str, Any] | None) -> Optional[Path]:
    """Return a USB mount root, or None if no stick is present.

    The volume name is not required. ``logging.usb.mount_path`` still wins
    when it is set. The Pi's own boot disk is never chosen.
    """
    override = usb_mount_path_override(config)
    if override:
        path = Path(override)
        if path.is_dir():
            return path
        return None

    mounts = _linux_usb_mounts()
    if mounts:
        label = usb_volume_label(config).casefold()
        for mount in mounts:
            if mount.name.casefold() == label:
                return mount
        return mounts[0]
    return _windows_removable_drive()


def disk_free_bytes(path: Path) -> Optional[int]:
    """Return free bytes on the filesystem that contains ``path``, or None."""
    try:
        return int(shutil.disk_usage(path).free)
    except OSError:
        return None


def _media_errnos() -> frozenset[int]:
    names = (
        "EIO",
        "ENOSPC",
        "EROFS",
        "ENODEV",
        "ENXIO",
        "ETIMEDOUT",
        "EBUSY",
        "EREMOTEIO",
        "EUCLEAN",
        "EBADMSG",
    )
    found: set[int] = set()
    for name in names:
        value = getattr(errno, name, None)
        if isinstance(value, int):
            found.add(value)
    return frozenset(found)


_MEDIA_ERRNOS = _media_errnos()


def _is_media_error(exc: OSError) -> bool:
    """True when retrying the write is likely to damage the stick."""
    return exc.errno in _MEDIA_ERRNOS


def _fsync_parent(path: Path) -> None:
    """Make a new or replaced directory entry durable. Failures are ignored."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(path, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fsync_file(handle: Any) -> None:
    handle.flush()
    os.fsync(handle.fileno())


def _prefix_matches(source: Path, dest: Path, src_size: int) -> bool:
    """True when ``dest`` still starts with the current source bytes."""
    if src_size <= 0:
        return True
    if src_size <= _FULL_COMPARE_LIMIT:
        window = src_size
    else:
        window = min(_PREFIX_CHECK_BYTES, src_size)
    try:
        with source.open("rb") as src, dest.open("rb") as dst:
            if src.read(window) != dst.read(window):
                return False
            if src_size <= window:
                return True
            src.seek(src_size - window)
            dst.seek(src_size - window)
            return src.read(window) == dst.read(window)
    except OSError:
        return False


def append_new_bytes(
    source: Path,
    dest: Path,
    chunk_size: int = _CHUNK_SIZE,
    max_bytes: Optional[int] = None,
) -> int:
    """Copy bytes from ``source`` that are not yet in ``dest``.

    A longer destination is truncated when it still starts with the source,
    instead of rewriting the whole file. ``max_bytes`` caps this pass so the
    filesystem is not filled. Returns the number of bytes written.
    """
    src_size = source.stat().st_size
    dest.parent.mkdir(parents=True, exist_ok=True)
    existed = dest.exists()
    dest_size = dest.stat().st_size if existed else 0
    replaced = False

    if dest_size > src_size:
        if _prefix_matches(source, dest, src_size):
            with dest.open("r+b") as dst:
                dst.truncate(src_size)
                _fsync_file(dst)
            _fsync_parent(dest.parent)
            return 0
        if max_bytes is not None and max_bytes < src_size:
            return 0
        dest_size = 0
        replaced = True

    if dest_size == src_size:
        return 0

    remaining = None if max_bytes is None else max_bytes
    if remaining is not None and remaining <= 0:
        return 0

    copied = 0
    mode = "wb" if dest_size == 0 else "ab"
    with source.open("rb") as src, dest.open(mode) as dst:
        src.seek(dest_size)
        while True:
            want = chunk_size
            if remaining is not None:
                want = min(want, remaining)
                if want <= 0:
                    break
            chunk = src.read(want)
            if not chunk:
                break
            dst.write(chunk)
            copied += len(chunk)
            if remaining is not None:
                remaining -= len(chunk)
        _fsync_file(dst)
    if not existed or replaced:
        _fsync_parent(dest.parent)
    return copied


def sync_mount(mount: Path) -> None:
    """Flush cached writes for ``mount`` before unmount or unplug."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(mount, flags)
    except OSError:
        return
    try:
        syncfs = getattr(os, "syncfs", None)
        if syncfs is not None:
            try:
                syncfs(fd)
            except OSError:
                pass
        try:
            os.fsync(fd)
        except OSError:
            pass
    finally:
        os.close(fd)


def _device_for_mount(mount: Path) -> Optional[Path]:
    try:
        resolved_mount = mount.resolve()
    except OSError:
        resolved_mount = mount
    for mount_device, mountpoint in _linux_mounts():
        try:
            if mountpoint.resolve() == resolved_mount:
                return mount_device
        except OSError:
            if mountpoint == mount:
                return mount_device
    return None


def _run_command(command: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def _command_detail(
    completed: subprocess.CompletedProcess[str] | None,
    command: list[str],
) -> str:
    if completed is None:
        return f"{command[0]}: unavailable"
    return (completed.stderr or completed.stdout or "").strip()


def _unmount_succeeded(
    completed: subprocess.CompletedProcess[str] | None,
    detail: str,
) -> bool:
    if completed is not None and completed.returncode == 0:
        return True
    return "not mounted" in detail.casefold()


def unmount_volume(mount: Path) -> tuple[bool, str]:
    """Sync ``mount``, unmount it, and only then power the device off.

    Powering off a still-mounted stick cuts the controller off mid-write.
    Windows has no unmount from here: the files are synced, then the operator
    uses Safely Remove Hardware.
    """
    sync_mount(mount)

    if sys.platform == "win32":
        return True, (
            f"Synced to {mount}. Use Safely Remove Hardware before unplugging."
        )

    device = _device_for_mount(mount)
    errors: list[str] = []
    commands: list[list[str]] = []
    if device is not None:
        commands.append(["udisksctl", "unmount", "-b", str(device)])
    commands.append(["umount", str(mount)])

    unmounted = False
    for command in commands:
        completed = _run_command(command)
        detail = _command_detail(completed, command)
        if _unmount_succeeded(completed, detail):
            unmounted = True
            break
        if detail:
            errors.append(detail)

    if not unmounted:
        return False, "; ".join(errors) or f"Failed to unmount {mount}"

    # The filesystem is off the stick. Power-off asks the controller to
    # finish its own cache. It must not run while the volume is still mounted.
    if device is not None:
        _run_command(["udisksctl", "power-off", "-b", str(device)])

    return True, f"USB unmounted ({mount})"


class UsbLogMirror:
    """Copy growing session CSVs onto a USB stick from a background thread."""

    def __init__(
        self,
        config: dict[str, Any],
        source_directory: Optional[Path] = None,
        *,
        find_mount: Optional[Callable[[], Optional[Path]]] = None,
        unmount: Optional[Callable[[Path], tuple[bool, str]]] = None,
        on_event: Optional[Callable[[str, str], None]] = None,
        flush_sources: Optional[Callable[[], None]] = None,
    ):
        self._config = config
        self.source_directory = Path(
            source_directory if source_directory is not None else log_directory(config)
        )
        self.destination_subdir = usb_destination_subdir(config)
        self.interval_s = usb_interval_s(config)
        self.enabled = usb_enabled(config)
        self.volume_label = usb_volume_label(config)
        self._find_mount = find_mount or (lambda: find_volume_mount(self._config))
        self._unmount = unmount or unmount_volume
        self._on_event = on_event
        self._flush_sources = flush_sources

        self._stop = threading.Event()
        self._save = threading.Event()
        self._eject = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        # Held across a copy and across unmount so a final flush cannot write
        # while the filesystem is being torn down.
        self._copy_lock = threading.Lock()
        self._bytes_copied = 0
        self._writes_paused = False
        self._pause_message = ""
        self._eject_gate_needs_absence = False
        self._eject_seen_absence = False
        # A failed save is recorded once. Repeating the OSError text was
        # appending a new status-CSV row on almost every attempt.
        self._error_logged = False
        self._last_emitted: Optional[tuple[str, str]] = None
        self._status = UsbMirrorStatus(
            state=STATE_DISABLED if not self.enabled else STATE_WAITING,
            message="USB copy off" if not self.enabled else self._waiting_message(),
        )

    def start(self) -> None:
        if not self.enabled or self.is_running:
            return
        self._stop.clear()
        self._save.clear()
        self._eject.clear()
        self._wake.clear()
        self._eject_gate_needs_absence = False
        self._eject_seen_absence = False
        self._writes_paused = False
        self._pause_message = ""
        self._thread = threading.Thread(
            target=self._run,
            name="usb_log_mirror",
            daemon=True,
        )
        self._thread.start()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> UsbMirrorStatus:
        with self._lock:
            return self._status

    def request_save(self) -> None:
        """Copy new log bytes and leave the stick mounted."""
        if not self.enabled or not self.status().can_eject:
            return
        self._set_status(
            STATE_MIRRORING,
            "Saving…",
            mount_path=self.status().mount_path,
            can_eject=False,
        )
        self._save.set()
        self._wake.set()

    def request_eject(self) -> None:
        """Copy anything still new, then unmount so the stick can be unplugged."""
        if not self.enabled or not self.status().can_eject:
            return
        self._set_status(
            STATE_EJECTING,
            "Ejecting…",
            mount_path=self.status().mount_path,
            can_eject=False,
        )
        self._eject.set()
        self._wake.set()

    def stop(self) -> None:
        """Stop watching the stick. Shutdown does not write to it."""
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=40.0)
        self._thread = None

    def _waiting_message(self) -> str:
        return "Insert a USB stick"

    def _ready_message(self) -> str:
        return "USB ready. Save to USB copies the new logs."

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._eject.is_set():
                self._eject.clear()
                self._save.clear()
                self._handle_eject()
                if self._stop.is_set():
                    break
            elif self._save.is_set():
                self._save.clear()
                self._handle_save()
            else:
                self._watch_mount()
            self._wake.wait(self.interval_s)
            self._wake.clear()

    def _watch_mount(self) -> None:
        """Update the on-screen stick status. Does not write."""
        if self._writes_paused:
            try:
                physical = self._find_mount()
            except Exception:
                physical = None
            if physical is None:
                self._writes_paused = False
                self._pause_message = ""
        mount = self._active_mount()
        if mount is None:
            # Keep "Unplug now" or a failed-save message until it is gone.
            if self._eject_gate_needs_absence and not self._eject_seen_absence:
                return
            if self.status().state == STATE_DISABLED:
                return
            self._set_status(
                STATE_WAITING,
                self._waiting_message(),
                can_eject=False,
            )
            return
        if self._writes_paused:
            return
        self._set_status(
            STATE_READY,
            self._ready_message(),
            mount_path=str(mount),
            can_eject=True,
            free_bytes=disk_free_bytes(mount),
        )

    def _handle_save(self) -> None:
        """One copy. The stick stays mounted so Save can be pressed again."""
        self._copy_available(final=True)
        status = self.status()
        if status.state in (STATE_ERROR, STATE_WAITING, STATE_DISABLED):
            return
        if self._writes_paused:
            return
        mount = self._active_mount()
        if mount is None:
            self._set_status(
                STATE_WAITING,
                self._waiting_message(),
                can_eject=False,
            )
            self._emit("usb", "Save requested but no USB was mounted")
            return
        self._set_status(
            STATE_READY,
            "Saved. You can save again.",
            mount_path=str(mount),
            can_eject=True,
            free_bytes=disk_free_bytes(mount),
        )

    def _handle_eject(self) -> None:
        """One copy, then unmount. The screen says Unplug now only if it worked."""
        self._copy_available(final=True)
        copy_failed = self._writes_paused or self.status().state == STATE_ERROR
        copy_error = self.status().message if copy_failed else ""
        with self._copy_lock:
            mount = self._active_mount()
            if mount is None:
                self._set_status(
                    STATE_WAITING,
                    self._waiting_message(),
                    can_eject=False,
                )
                self._emit("usb", "Save requested but no USB was mounted")
                return
            ok, message = self._unmount(mount)
            # Block another copy before releasing the lock.
            self._eject_gate_needs_absence = True
            self._eject_seen_absence = False
            if not ok:
                self._set_status(
                    STATE_ERROR,
                    f"Could not finish the stick ({message}). Logs stay on the Pi.",
                    mount_path=str(mount),
                    can_eject=True,
                )
                return
            if copy_failed:
                self._set_status(
                    STATE_ERROR,
                    f"{copy_error} You can unplug.",
                    mount_path=str(mount),
                    can_eject=False,
                )
                return
            self._set_status(
                STATE_SAFE_TO_REMOVE,
                "Unplug now",
                mount_path=str(mount),
                can_eject=False,
            )

    def _copy_available(self, *, final: bool) -> None:
        if self._flush_sources is not None:
            try:
                self._flush_sources()
            except Exception:
                pass
        with self._copy_lock:
            self._copy_locked(final=final)

    def _copy_locked(self, *, final: bool) -> None:
        if self._writes_paused and self._release_pause_if_unplugged():
            return
        mount = self._active_mount()
        if mount is None:
            current = self.status().state
            if current == STATE_DISABLED:
                return
            if current == STATE_EJECTING:
                return
            if current == STATE_SAFE_TO_REMOVE and not self._eject_seen_absence:
                return
            self._set_status(
                STATE_WAITING,
                self._waiting_message(),
                can_eject=False,
            )
            return

        dest_root = mount / self.destination_subdir if self.destination_subdir else mount
        try:
            dest_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._fail_copy(mount, exc, not_writable=True)
            return

        free = disk_free_bytes(mount)
        if free is None:
            byte_budget: Optional[int] = None
        else:
            byte_budget = max(0, free - _FREE_RESERVE_BYTES)

        copied_this_pass = 0
        pending = False
        try:
            sources = sorted(self.source_directory.glob("*.csv"))
            for source in sources:
                dest = dest_root / source.name
                added = append_new_bytes(source, dest, max_bytes=byte_budget)
                copied_this_pass += added
                if byte_budget is not None:
                    byte_budget = max(0, byte_budget - added)
                src_size = source.stat().st_size
                dest_size = dest.stat().st_size if dest.exists() else 0
                if dest_size != src_size:
                    pending = True
        except OSError as exc:
            if copied_this_pass:
                with self._lock:
                    self._bytes_copied += copied_this_pass
            self._fail_copy(mount, exc, not_writable=False)
            return

        if copied_this_pass:
            with self._lock:
                self._bytes_copied += copied_this_pass
            sync_mount(mount)

        if (
            pending
            and copied_this_pass == 0
            and free is not None
            and free <= _FREE_RESERVE_BYTES
        ):
            self._set_status(
                STATE_ERROR,
                "USB almost full; copying paused so the stick is not filled",
                mount_path=str(mount),
                can_eject=True,
                free_bytes=free,
            )
            self._emit(
                "usb",
                "USB almost full; copying paused so the stick is not filled",
                error=True,
            )
            return

        # A Save or Eject already in progress keeps the buttons off until
        # that handler finishes. A direct copy from idle still reports ready.
        busy = self.status().state in (STATE_EJECTING, STATE_MIRRORING)
        if self.status().state == STATE_EJECTING:
            state = STATE_EJECTING
            message = "Ejecting…"
        elif busy:
            state = STATE_MIRRORING
            message = "Saving…"
        elif pending and not final:
            state = STATE_CATCHING_UP
            message = f"Catching up on {mount}"
        else:
            state = STATE_MIRRORING
            message = f"Copying to {mount}"
        self._set_status(
            state,
            message,
            mount_path=str(mount),
            can_eject=not busy,
            free_bytes=free,
        )

    def _release_pause_if_unplugged(self) -> bool:
        """Drop a write pause once the stick is really gone.

        Returns True when copies must still not run. A hidden mount after
        eject is not treated as unplugged, and a successful eject keeps its
        "safe to remove" status.
        """
        try:
            physical = self._find_mount()
        except Exception:
            physical = None
        if physical is None:
            self._writes_paused = False
            self._pause_message = ""
            return False
        if self.status().state == STATE_SAFE_TO_REMOVE:
            return True
        self._set_status(
            STATE_ERROR,
            self._pause_message,
            mount_path=str(physical),
            can_eject=True,
        )
        return True

    def _fail_copy(self, mount: Path, exc: OSError, *, not_writable: bool) -> None:
        if _is_media_error(exc):
            reason = exc.strerror or "write error"
            self._writes_paused = True
            self._pause_message = (
                f"USB copy failed ({reason}); copying paused to protect the stick"
            )
            self._set_status(
                STATE_ERROR,
                self._pause_message,
                mount_path=str(mount),
                can_eject=True,
            )
            self._emit("usb", self._pause_message, error=True)
            return
        if not_writable:
            message = f"USB not writable: {exc}"
        else:
            message = f"USB copy failed: {exc}"
        self._set_status(
            STATE_ERROR,
            message,
            mount_path=str(mount),
            can_eject=True,
        )
        self._emit("usb", message, error=True)

    def _active_mount(self) -> Optional[Path]:
        try:
            mount = self._find_mount()
        except Exception:
            mount = None
        if not self._eject_gate_needs_absence:
            return mount
        if mount is None:
            self._eject_seen_absence = True
            return None
        if self._eject_seen_absence:
            self._eject_gate_needs_absence = False
            self._eject_seen_absence = False
            return mount
        return None

    def _set_status(
        self,
        state: str,
        message: str,
        *,
        mount_path: Optional[str] = None,
        can_eject: bool = False,
        free_bytes: Optional[int] = None,
    ) -> None:
        with self._lock:
            previous = self._status.state
            if free_bytes is None and mount_path:
                free_bytes = disk_free_bytes(Path(mount_path))
            self._status = UsbMirrorStatus(
                state=state,
                message=message,
                mount_path=mount_path,
                can_eject=can_eject,
                bytes_copied=self._bytes_copied,
                free_bytes=free_bytes,
            )
            changed = previous != state
        if changed and state in (
            STATE_ERROR,
            STATE_SAFE_TO_REMOVE,
            STATE_MIRRORING,
            STATE_CATCHING_UP,
        ):
            if previous in (
                STATE_WAITING,
                STATE_ERROR,
                STATE_SAFE_TO_REMOVE,
                STATE_EJECTING,
                STATE_DISABLED,
            ) or state in (STATE_ERROR, STATE_SAFE_TO_REMOVE):
                self._emit("usb", message, error=(state == STATE_ERROR))

    def _emit(self, event: str, message: str, *, error: bool = False) -> None:
        if self._on_event is None:
            return
        if error:
            if self._error_logged:
                return
            self._error_logged = True
        key = (event, message)
        if key == self._last_emitted:
            return
        self._last_emitted = key
        try:
            self._on_event(event, message)
        except Exception:
            pass
