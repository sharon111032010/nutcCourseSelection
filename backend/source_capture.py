"""Opt-in, incremental source-response archive. No network or database access."""
import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone

from backend import config


FILENAMES = (
    "01-clsno-list.js", "02-1151-day.html", "03-1151-night.html",
    "04-1142-day.html", "05-1142-night.html",
)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")


class CaptureError(Exception):
    pass


def _fsync(fd, context):
    try:
        os.fsync(fd)
    except (Exception, KeyboardInterrupt) as exc:
        raise CaptureError(f"fsync_failed ({context}): {type(exc).__name__}") from exc


def _trusted_directory(fd, *, owned=False):
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid not in ({os.geteuid()} if owned else {0, os.geteuid()}):
        raise CaptureError("directory is not trusted or not owned")
    writable = info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    # A root-owned sticky ancestor, such as /tmp, prevents other users replacing
    # entries owned by us. The capture parent itself must never be writable.
    if writable and not (not owned and info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
        raise CaptureError("directory is writable by others")


def _open_parent(path):
    """Walk absolute components without symlinks, holding each directory fd."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        _trusted_directory(fd)
        parts = path.strip("/").split("/")
        for index, part in enumerate(parts):
            new_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = new_fd
            _trusted_directory(fd, owned=index == len(parts) - 1)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _capture_path(path):
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise CaptureError("invalid capture path")
    parent = os.path.join(config.BASE_DIR, "data", "source-probe-captures")
    relative_prefix = "data/source-probe-captures/"
    absolute_prefix = parent + "/"
    if raw.startswith(relative_prefix):
        name = raw[len(relative_prefix):]
    elif raw.startswith(absolute_prefix):
        name = raw[len(absolute_prefix):]
    else:
        raise CaptureError("capture path must be data/source-probe-captures/<new-name>")
    if not NAME.fullmatch(name):
        raise CaptureError("capture name must be a single safe directory name")
    return parent, name


class SourceCapture:
    def __init__(self, path, entries, gate):
        self.fd = None
        self.counter = 0
        parent, name = _capture_path(path)
        parent_fd = _open_parent(parent)
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
            _fsync(parent_fd, "capture parent")
            self.fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                              dir_fd=parent_fd)
            os.fchmod(self.fd, 0o700)
            _trusted_directory(self.fd, owned=True)
            if stat.S_IMODE(os.fstat(self.fd).st_mode) != 0o700:
                raise CaptureError("capture directory permissions are not 0700")
            self.manifest = {
                "schema_version": 1,
                "capture_created_at": datetime.now(timezone.utc).isoformat(),
                "planned_requests": [
                    {"sequence": e["http_sequence"],
                     "requested_semester": e["requested"]["semester"],
                     "requested_division": e["requested"]["division"],
                     "requested_class": None, "url": e["endpoint"], "http_status": None,
                     "capture_status": "not_started", "validation_status": "not_evaluated",
                     "body_filename": FILENAMES[e["http_sequence"] - 1],
                     "byte_count": None, "sha256": None, "error": None,
                     "limitation": "Capture does not establish source identity."}
                    for e in entries],
                "attempted_requests": [], "total_requests": 0,
                "source_verification_gate": gate, "stopped_reason": None,
                "filesystem": None,
            }
            self._save()
        except BaseException:
            self.close()
            raise
        finally:
            os.close(parent_fd)

    def _save(self):
        try:
            self.counter += 1
            temporary = f".manifest-{self.counter:06d}.tmp"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW |
                         os.O_CLOEXEC, 0o600, dir_fd=self.fd)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(self.manifest, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                _fsync(stream.fileno(), "manifest")
            os.replace(temporary, "manifest.json", src_dir_fd=self.fd, dst_dir_fd=self.fd)
            _fsync(self.fd, "manifest directory")
        except CaptureError:
            raise
        except (Exception, KeyboardInterrupt) as exc:
            raise CaptureError(f"manifest_write_failed: {type(exc).__name__}") from exc

    def _row(self, entry):
        return self.manifest["planned_requests"][entry["http_sequence"] - 1]

    def prepare(self, entry):
        row = self._row(entry)
        row.update(url=entry["endpoint"], requested_class=entry["requested"]["class"])
        self._save()

    def receive(self, entry, url, status, body, count, digest):
        row = self._row(entry)
        if row["url"] != url or status != 200 or row["capture_status"] != "not_started":
            raise CaptureError("unexpected callback context")
        try:
            fd = os.open(row["body_filename"], os.O_RDWR | os.O_CREAT | os.O_EXCL |
                         os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=self.fd)
            with os.fdopen(fd, "w+b") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(body)
                stream.flush()
                _fsync(stream.fileno(), "body")
                stream.seek(0)
                saved = stream.read()
                if len(saved) != count or hashlib.sha256(saved).hexdigest() != digest:
                    raise CaptureError("saved body does not match transport metadata")
            _fsync(self.fd, "body directory")
            row.update(http_status=status, capture_status="complete", byte_count=count, sha256=digest)
            self._mark_attempted(row["sequence"])
            self._save()
        except (Exception, KeyboardInterrupt) as exc:
            detail = str(exc) if isinstance(exc, CaptureError) else f"body_write_failed: {type(exc).__name__}"
            row.update(capture_status="failed", error=f"capture_failed: {detail}")
            if isinstance(exc, CaptureError):
                raise
            raise CaptureError(detail) from exc

    def _mark_attempted(self, sequence):
        attempts = self.manifest["attempted_requests"]
        if sequence not in attempts:
            attempts.append(sequence)
        self.manifest["total_requests"] = len(attempts)

    def finish_request(self, entry, error):
        row = self._row(entry)
        if entry["attempted"]:
            self._mark_attempted(row["sequence"])
            row["http_status"] = entry["response_status"]
            if row["capture_status"] == "not_started":
                row["capture_status"] = "failed"
            if row["capture_status"] == "failed":
                row["byte_count"] = entry["response_byte_count"]
            if error:
                if row["error"] is None:
                    row["error"] = f"{getattr(error, 'code', type(error).__name__)}: request or validation stopped"
                row["validation_status"] = "inconclusive"
        self._save()

    def validated(self, entry, status):
        self._row(entry)["validation_status"] = status
        self._save()

    def finish(self, reason):
        self.manifest["stopped_reason"] = reason
        self._save()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
