"""Filesystem operations for Duplicate Folder Finder on Linux."""

import csv
import ctypes
import errno
import hashlib
import os
import stat
import subprocess
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass


_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW
_RENAME_NOREPLACE = 1
_renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
_renameat2.argtypes = (
    ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint
)
_renameat2.restype = ctypes.c_int


@dataclass(frozen=True)
class Directory:
    path: str
    identity: tuple[int, int, int]

    @property
    def name(self):
        return os.path.basename(self.path)


def identity(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns


@contextmanager
def directory_fd(path, *, readable=False):
    """Open every component without following symlinks."""
    flags = os.O_RDONLY if readable else os.O_PATH
    parts = path.split("/")[1:]
    if not path.startswith("/") or any(part in (".", "..") for part in parts):
        raise ValueError("Se requiere una ruta absoluta y normalizada.")
    parts = [part for part in parts if part]
    fd = os.open("/", _DIRECTORY | (os.O_PATH if parts else flags))
    try:
        for index, part in enumerate(parts, start=1):
            new_fd = os.open(
                part, _DIRECTORY | (flags if index == len(parts) else os.O_PATH),
                dir_fd=fd,
            )
            os.close(fd)
            fd = new_fd
        yield fd
    finally:
        os.close(fd)


def directory_snapshot(path):
    with directory_fd(path) as fd:
        return Directory(path, identity(os.fstat(fd)))


def _require_directory(info, directory, *, unchanged=True):
    expected = directory.identity if unchanged else directory.identity[:2]
    actual = identity(info) if unchanged else identity(info)[:2]
    if not stat.S_ISDIR(info.st_mode) or actual != expected:
        raise ValueError(f"La carpeta cambió. Volvé a buscar o a elegir el destino: {directory.path}")


def _entry_info(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _mount_id(fd):
    with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
        for line in info:
            key, _, value = line.partition(":")
            if key == "mnt_id":
                return int(value)
    raise OSError("No se pudo identificar el punto de montaje.")


@contextmanager
def _child_directory(fd, name, info, *, readable=True):
    flags = os.O_RDONLY if readable else os.O_PATH
    child = os.open(name, _DIRECTORY | flags, dir_fd=fd)
    try:
        if identity(os.fstat(child))[:2] != identity(info)[:2]:
            raise ValueError(f"La carpeta cambió durante la operación: {name}")
        yield child
    finally:
        os.close(child)


def _rename_exclusive(source_fd, source, target_fd, target):
    if _renameat2(
        source_fd, os.fsencode(source), target_fd, os.fsencode(target),
        _RENAME_NOREPLACE,
    ):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)


def _below(path, parent):
    return os.path.commonpath((path, parent)) == parent


def validate_sources(sources, roots):
    if not sources:
        raise ValueError("Seleccione directorios.")
    paths = {source.path for source in sources}
    for source in sources:
        path = source.path
        if any(_below(root, path) for root in roots):
            raise ValueError(f"Ruta protegida: {path}")
        if not any(_below(path, root) for root in roots):
            raise ValueError(f"La carpeta quedó fuera de las raíces seleccionadas: {path}")
        parent = os.path.dirname(path)
        while parent != path:
            if parent in paths:
                raise ValueError("Seleccione una carpeta o sus descendientes por separado.")
            path, parent = parent, os.path.dirname(parent)
        with directory_fd(source.path) as fd:
            _require_directory(os.fstat(fd), source)


def validate_target(sources, target, *, merge):
    with directory_fd(target.path) as fd:
        _require_directory(os.fstat(fd), target, unchanged=False)
        names = set()
        for source in sources:
            if (
                _below(target.path, source.path)
                or (merge and _below(source.path, target.path))
                or source.identity[:2] == target.identity[:2]
            ):
                raise ValueError("Origen y destino deben ser carpetas separadas.")
            if not merge:
                if source.name in names:
                    raise ValueError(f"Varios orígenes tendrían el mismo destino: {source.name}")
                names.add(source.name)
                try:
                    _entry_info(fd, source.name)
                except FileNotFoundError:
                    continue
                raise FileExistsError(f"Ya existe: {os.path.join(target.path, source.name)}")


def _check_target_path(target, *, unchanged=False):
    with directory_fd(target.path) as fd:
        _require_directory(os.fstat(fd), target, unchanged=unchanged)


def trash_directory(source, trash):
    _check_target_path(source, unchanged=True)
    trash(source.path)


def _signature(parent_fd, name):
    """Fingerprint tree metadata before and after a copy across filesystems."""
    digest = hashlib.sha256()
    root_device = _entry_info(parent_fd, name).st_dev
    seen = set()

    def add(path, info):
        if info.st_dev != root_device:
            raise ValueError("La carpeta contiene otro sistema de archivos montado.")
        digest.update(os.fsencode(path) + b"\0")
        data = (info.st_mode, info.st_size, info.st_mtime_ns, identity(info))
        digest.update(repr(data).encode("ascii") + b"\0")

    first = _entry_info(parent_fd, name)
    add(name, first)
    if stat.S_ISDIR(first.st_mode):
        mount = _mount_id(parent_fd)
        for path, directories, files, fd in os.fwalk(
            name, dir_fd=parent_fd, follow_symlinks=False, onerror=_raise_walk_error
        ):
            if _mount_id(fd) != mount:
                raise ValueError("La carpeta contiene un punto de montaje.")
            info = os.fstat(fd)
            key = identity(info)[:2]
            if key in seen:
                raise ValueError("La carpeta contiene rutas montadas repetidas.")
            seen.add(key)
            directories.sort()
            for child in sorted(directories + files):
                add(os.path.join(path, child), _entry_info(fd, child))
    return digest.digest()


def _raise_walk_error(error):
    raise error


def _move_entry(source_fd, name, source_path, info, target_fd, target, trash):
    if identity(_entry_info(source_fd, name)) != identity(info):
        raise ValueError(f"El origen cambió durante la operación: {source_path}")
    try:
        _rename_exclusive(source_fd, name, target_fd, name)
        return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise

    target_path = os.path.join(target.path, name)
    try:
        _entry_info(target_fd, name)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target_path)

    # Publish the copy only after it completes and the source still matches.
    # Sending the original to the trash preserves recovery across devices.
    with tempfile.TemporaryDirectory(prefix=".dff-", dir=f"/proc/self/fd/{target_fd}") as stage:
        before = _signature(source_fd, name)
        copy = subprocess.run(
            ["/usr/bin/cp", "--archive", "--", f"/proc/self/fd/{source_fd}/{name}",
             os.path.join(stage, "copy")],
            pass_fds=(source_fd, target_fd), capture_output=True,
        )
        if copy.returncode:
            reason = os.fsdecode(copy.stderr).strip()
            reason = reason.replace(f"/proc/self/fd/{source_fd}/{name}", source_path)
            reason = reason.replace(os.path.join(stage, "copy"), target_path)
            raise OSError(reason or f"No se pudo copiar el origen: {source_path}")
        if (
            _signature(source_fd, name) != before
            or identity(_entry_info(source_fd, name)) != identity(info)
        ):
            raise ValueError(f"El origen cambió durante la copia: {source_path}")
        _check_target_path(target)
        stage_fd = os.open(stage, _DIRECTORY | os.O_PATH)
        try:
            _rename_exclusive(stage_fd, "copy", target_fd, name)
        finally:
            os.close(stage_fd)
    try:
        with directory_fd(os.path.dirname(source_path)) as current_parent:
            if _signature(current_parent, name) != before:
                raise ValueError("El origen cambió.")
            trash(source_path)
    except Exception as error:
        raise RuntimeError(
            f"Se publicó la copia en {target_path}. El original no se retiró: {error}"
        ) from error


def move_directory(source, target, trash):
    with (
        directory_fd(os.path.dirname(source.path)) as source_fd,
        directory_fd(target.path) as target_fd,
    ):
        _require_directory(os.fstat(target_fd), target, unchanged=False)
        info = _entry_info(source_fd, source.name)
        _require_directory(info, source)
        _move_entry(
            source_fd, source.name, source.path, info, target_fd, target, trash,
        )


def merge_directory(source, target, trash, conflict):
    def combine(parent_fd, name, source_info, target_fd, src_path, dst):
        with _child_directory(parent_fd, name, source_info) as source_fd:
            if _mount_id(source_fd) != _mount_id(parent_fd):
                raise ValueError(f"El origen es un punto de montaje: {src_path}")
            with os.scandir(source_fd) as entries:
                names = sorted(entry.name for entry in entries)
            for child in names:
                src_child = os.path.join(src_path, child)
                dst_child = os.path.join(dst.path, child)
                first = _entry_info(source_fd, child)
                try:
                    _move_entry(
                        source_fd, child, src_child, first, target_fd, dst, trash,
                    )
                    continue
                except FileExistsError:
                    second = _entry_info(target_fd, child)
                if (
                    stat.S_ISDIR(first.st_mode) and stat.S_ISDIR(second.st_mode)
                    and first.st_dev == source_info.st_dev
                    and second.st_dev == dst.identity[0]
                    and identity(first)[:2] != identity(second)[:2]
                ):
                    with _child_directory(target_fd, child, second, readable=False) as next_target:
                        if _mount_id(next_target) != _mount_id(target_fd):
                            conflict(src_child)
                            continue
                        combine(
                            source_fd, child, first, next_target, src_child,
                            Directory(dst_child, identity(second)),
                        )
                else:
                    conflict(src_child)
            if identity(_entry_info(parent_fd, name))[:2] != identity(source_info)[:2]:
                raise ValueError(f"El origen cambió durante la fusión: {src_path}")
            try:
                os.rmdir(name, dir_fd=parent_fd)
            except OSError as error:
                if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise

    with (
        directory_fd(os.path.dirname(source.path)) as source_parent,
        directory_fd(target.path) as target_fd,
    ):
        info = _entry_info(source_parent, source.name)
        _require_directory(info, source)
        _require_directory(os.fstat(target_fd), target, unchanged=False)
        combine(source_parent, source.name, info, target_fd, source.path, target)


def scan_directories(roots, ignore_case, stop, progress):
    """Group immediate child directories from the selected roots by name."""
    groups = defaultdict(list)
    roots = dict.fromkeys(roots)
    scanned = 0
    count_errors = 0

    for root in roots:
        if stop.is_set():
            break
        try:
            with directory_fd(root, readable=True) as fd, os.scandir(fd) as entries:
                for entry in entries:
                    if stop.is_set():
                        break
                    path = os.path.join(root, entry.name)
                    if path in roots:
                        continue
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        count_errors += 1
                        continue
                    if not stat.S_ISDIR(info.st_mode):
                        continue
                    name = entry.name.casefold() if ignore_case else entry.name
                    groups[name].append(Directory(path, identity(info)))
                    scanned += 1
                    if scanned % 250 == 0:
                        progress(scanned)
        except (OSError, ValueError):
            count_errors += 1
    return groups, scanned, count_errors


def display_text(value):
    return value.encode("utf-8", "backslashreplace").decode("utf-8")


def _csv_text(value):
    safe = display_text(value)
    if safe.startswith(("\t", "\r", "\n")) or safe.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + safe
    return safe


def export_csv(path, directories):
    parent, name = os.path.split(path)
    with directory_fd(parent) as fd:
        parent_dir = Directory(parent, identity(os.fstat(fd)))
        try:
            existing = _entry_info(fd, name)
        except FileNotFoundError:
            existing = None
        if existing is not None and not stat.S_ISREG(existing.st_mode):
            raise ValueError("Seleccione un archivo común para guardar el CSV.")

        with tempfile.TemporaryDirectory(prefix=".dff-", dir=f"/proc/self/fd/{fd}") as stage:
            staged = os.path.join(stage, "export")
            with open(staged, "x", newline="", encoding="utf-8-sig") as output:
                writer = csv.writer(output)
                # Keep the existing columns for programs that consume the CSV.
                writer.writerow(["Nombre", "Ruta", "Bytes", "Archivos"])
                for directory in directories:
                    writer.writerow([
                        _csv_text(directory.name), _csv_text(directory.path),
                        "", "",
                    ])
                if existing is not None:
                    os.fchmod(output.fileno(), stat.S_IMODE(existing.st_mode) & 0o777)
            stage_fd = os.open(stage, _DIRECTORY | os.O_PATH)
            try:
                _check_target_path(parent_dir)
                if existing is None:
                    _rename_exclusive(stage_fd, "export", fd, name)
                else:
                    if identity(_entry_info(fd, name)) != identity(existing):
                        raise ValueError("El archivo de destino cambió durante la exportación.")
                    os.replace("export", name, src_dir_fd=stage_fd, dst_dir_fd=fd)
            finally:
                os.close(stage_fd)
