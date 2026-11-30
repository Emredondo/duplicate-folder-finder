import csv
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import folder_operations as dff


class FolderTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def folder(self, path):
        folder = self.root / path
        folder.mkdir(parents=True)
        return folder

    def directory(self, path):
        return dff.directory_snapshot(str(path))

    def test_lists_only_immediate_children_and_skips_links_and_files(self):
        left = self.folder("left")
        right = self.folder("right")
        first = self.folder("left/Fotos")
        second = self.folder("right/fotos")
        self.folder("left/Fotos/Repetida")
        self.folder("right/fotos/Repetida")
        (left / "archivo").touch()
        (left / "enlace").symlink_to(second, target_is_directory=True)
        open_directory = os.scandir
        listed = []

        def record(fd):
            listed.append(os.readlink(f"/proc/self/fd/{fd}"))
            return open_directory(fd)

        roots = [str(left), str(right)]
        with patch.object(dff.os, "scandir", record):
            groups, count, errors = dff.scan_directories(roots, True, threading.Event(), self.fail)
        self.assertEqual(listed, roots)
        self.assertEqual((count, errors), (2, 0))
        self.assertEqual(set(groups), {"fotos"})
        self.assertEqual({directory.path for directory in groups["fotos"]}, {str(first), str(second)})
        groups, _, _ = dff.scan_directories(
            roots, False, threading.Event(), self.fail,
        )
        self.assertEqual(len(groups["Fotos"]), 1)
        self.assertEqual(len(groups["fotos"]), 1)

    def test_overlapping_roots_scan_each_selected_level_once(self):
        parent = self.folder("parent")
        nested = self.folder("parent/nested")
        first = self.folder("parent/Fotos")
        second = self.folder("parent/nested/Fotos")
        groups, count, errors = dff.scan_directories(
            [str(nested), str(parent), str(parent)], False, threading.Event(), self.fail,
        )
        self.assertEqual((count, errors), (2, 0))
        self.assertEqual(set(groups), {"Fotos"})
        self.assertEqual({directory.path for directory in groups["Fotos"]}, {str(first), str(second)})

    def test_cancel_leaves_completed_results(self):
        for index in range(260):
            self.folder(f"folder-{index}")
        stop = threading.Event()
        _, count, errors = dff.scan_directories(
            [str(self.root)], False, stop, lambda _: stop.set()
        )
        self.assertEqual((count, errors), (250, 0))

    def test_protect_roots_nested_selections_and_removed_roots(self):
        parent = self.folder("parent")
        child = self.folder("parent/child")
        other = self.folder("other")
        with self.assertRaisesRegex(ValueError, "protegida"):
            dff.validate_sources([self.directory(parent)], [str(child)])
        with self.assertRaisesRegex(ValueError, "descendientes"):
            dff.validate_sources([self.directory(parent), self.directory(child)], [str(self.root)])
        with self.assertRaisesRegex(ValueError, "fuera"):
            dff.validate_sources([self.directory(child)], [str(other)])

    def test_preflight_rejects_two_sources_for_same_destination(self):
        first = self.folder("left/fotos")
        second = self.folder("right/fotos")
        target = self.folder("target")
        with self.assertRaisesRegex(ValueError, "mismo destino"):
            dff.validate_target(
                [self.directory(first), self.directory(second)],
                self.directory(target), merge=False,
            )
        self.assertTrue(first.is_dir() and second.is_dir() and not list(target.iterdir()))

    def test_move_does_not_enter_a_destination_created_after_preflight(self):
        source = self.folder("source")
        target = self.folder("target")
        (source / "document").write_text("original")
        src, dst = self.directory(source), self.directory(target)
        dff.validate_target([src], dst, merge=False)
        collision = self.folder("target/source")
        with self.assertRaises(FileExistsError):
            dff.move_directory(src, dst, self.fail)
        self.assertEqual((source / "document").read_text(), "original")
        self.assertEqual(list(collision.iterdir()), [])

    def test_move_and_trash_reject_replaced_results(self):
        source = self.folder("source")
        target = self.folder("target")
        original = self.directory(source)
        source.rename(self.root / "old")
        source.mkdir()
        with self.assertRaisesRegex(ValueError, "cambió"):
            dff.move_directory(original, self.directory(target), self.fail)
        with self.assertRaisesRegex(ValueError, "cambió"):
            dff.trash_directory(original, self.fail)
        self.assertTrue(source.exists())

    def test_move_rejects_symlink_in_replaced_destination_path(self):
        source = self.folder("source")
        target = self.folder("folder/target")
        outside = self.folder("outside/target")
        old_target = self.directory(target)
        target.parent.rename(self.root / "previous")
        target.parent.symlink_to(outside.parent, target_is_directory=True)
        with self.assertRaises(OSError):
            dff.move_directory(self.directory(source), old_target, self.fail)
        self.assertTrue(source.is_dir())
        self.assertEqual(list(outside.iterdir()), [])

    def test_merge_preserves_collisions_and_does_not_follow_links(self):
        source = self.folder("source/common")
        target = self.folder("target/common")
        outside = self.folder("outside")
        (source / "same").write_text("keep source")
        (target / "same").write_text("keep target")
        (source / "unique").write_text("move")
        (source / "link").mkdir()
        (source / "link" / "other").touch()
        (target / "link").symlink_to(outside, target_is_directory=True)
        (source.parent / "empty").mkdir()
        conflicts = []
        dff.merge_directory(
            self.directory(source.parent), self.directory(target.parent),
            self.fail, conflicts.append,
        )
        self.assertEqual(conflicts, [str(source / "link"), str(source / "same")])
        self.assertEqual((source / "same").read_text(), "keep source")
        self.assertEqual((target / "same").read_text(), "keep target")
        self.assertEqual((target / "unique").read_text(), "move")
        self.assertFalse((source / "unique").exists())
        self.assertFalse((source.parent / "empty").exists())
        self.assertTrue((source / "link" / "other").exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_export_keeps_original_on_failure_and_blocks_symlink(self):
        target = self.root / "report.csv"
        target.write_bytes(b"original")
        link = self.root / "link.csv"
        link.symlink_to(target)
        source = self.folder("=1+1")
        directory = self.directory(source)

        def interrupted():
            yield directory
            raise OSError("interrupted")

        with self.assertRaises(ValueError):
            dff.export_csv(str(link), [directory])
        with self.assertRaises(OSError):
            dff.export_csv(str(target), interrupted())
        self.assertEqual(target.read_bytes(), b"original")
        self.assertTrue(link.is_symlink())
        dff.export_csv(str(target), [directory])
        self.assertTrue(target.read_bytes().startswith(b"\xef\xbb\xbf"))
        with target.open(encoding="utf-8-sig", newline="") as file:
            self.assertEqual(list(csv.reader(file)), [
                ["Nombre", "Ruta", "Bytes", "Archivos"],
                ["'=1+1", str(source), "", ""],
            ])

    def test_names_with_non_utf8_bytes_remain_operable(self):
        source = self.folder(os.fsdecode(b"odd-\xff"))
        target = self.folder("target")
        groups, _, errors = dff.scan_directories(
            [str(self.root)], False, threading.Event(), lambda _: None
        )
        self.assertEqual(errors, 0)
        directory = groups[source.name][0]
        self.assertEqual(dff.display_text(directory.name), r"odd-\udcff")
        dff.move_directory(directory, self.directory(target), self.fail)
        self.assertTrue((target / source.name).is_dir())

    def cross_filesystems(self):
        for base in ("/dev/shm", os.getcwd()):
            if os.path.isdir(base) and os.stat(base).st_dev != self.root.stat().st_dev:
                folder = tempfile.TemporaryDirectory(dir=base)
                self.addCleanup(folder.cleanup)
                return Path(folder.name).resolve()
        self.skipTest("Se requieren dos sistemas de archivos de prueba.")

    def test_cross_filesystem_checks_copy_before_retiring_original(self):
        source = self.folder("source")
        target = self.cross_filesystems()
        (source / "file").write_text("content")
        (source / "link").symlink_to("file")

        def trash(path):
            self.assertEqual(path, str(source))
            self.assertEqual((target / "source" / "file").read_text(), "content")
            self.assertTrue((target / "source" / "link").is_symlink())
            source.rename(self.root / "trash")

        dff.move_directory(self.directory(source), self.directory(target), trash)
        self.assertFalse(source.exists())
        self.assertTrue((self.root / "trash" / "file").exists())

    def test_cross_filesystem_keeps_original_when_trash_fails(self):
        source = self.folder("source")
        target = self.cross_filesystems()
        (source / "file").write_text("content")

        def trash(_path):
            raise OSError("unavailable")

        with self.assertRaisesRegex(RuntimeError, "original no se retiró"):
            dff.move_directory(self.directory(source), self.directory(target), trash)
        self.assertEqual((source / "file").read_text(), "content")
        self.assertEqual((target / "source" / "file").read_text(), "content")

    def test_cross_filesystem_aborts_if_source_changes_after_copy(self):
        source = self.folder("source")
        target = self.cross_filesystems()
        file = source / "file"
        file.write_text("content")
        run = subprocess.run

        def change_after_copy(*args, **kwargs):
            result = run(*args, **kwargs)
            file.write_text("new content")
            return result

        with patch.object(dff.subprocess, "run", change_after_copy):
            with self.assertRaisesRegex(ValueError, "cambió durante la copia"):
                dff.move_directory(self.directory(source), self.directory(target), self.fail)
        self.assertEqual(file.read_text(), "new content")
        self.assertEqual(list(target.iterdir()), [])

    def test_cross_filesystem_merge_copies_only_non_conflicting_entries(self):
        source = self.folder("source/common")
        target = self.cross_filesystems()
        common = target / "common"
        common.mkdir()
        (source / "same").write_text("source")
        (common / "same").write_text("target")
        (source / "unique").write_text("unique")
        conflicts = []

        def trash(path):
            self.assertEqual(path, str(source / "unique"))
            os.rename(path, self.root / "retired")

        dff.merge_directory(
            self.directory(source.parent), self.directory(target), trash, conflicts.append,
        )
        self.assertEqual(conflicts, [str(source / "same")])
        self.assertEqual((common / "unique").read_text(), "unique")
        self.assertEqual((common / "same").read_text(), "target")
        self.assertTrue((source / "same").exists())
