"""Nonblocking, cooperative host-local exclusion for course collectors."""
import fcntl
import os
import stat
from pathlib import Path

# All cooperating processes on this host must use this exact path. The parent
# must already exist and be trusted; neither a lock file nor its existence is
# evidence that a worker is running.
LOCK_PATH = Path("/tmp/opencode/nutc-course-selection-collector.lock")


class CollectorBusy(RuntimeError):
    pass


class CollectorLock:
    def __init__(self):
        self._fd = None

    def acquire(self):
        if self._fd is not None:
            raise RuntimeError("collector lock is already held")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(LOCK_PATH, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                raise ValueError("unsafe collector lock file")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise CollectorBusy("another collector holds the host lock") from exc
            # Detect replacement while opening the lock file.
            current = os.stat(LOCK_PATH, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise ValueError("collector lock file was replaced")
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def release(self):
        if self._fd is not None:
            fd, self._fd = self._fd, None
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()
