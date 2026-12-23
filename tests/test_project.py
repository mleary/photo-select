import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import Project


class ProjectTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.photos = self.root / "album"
        self.state = self.root / ".photo-select"
        self.exports = self.root / "selected"
        (self.photos / "A").mkdir(parents=True)
        (self.photos / "A/B.jpg").write_bytes(b"nested")
        (self.photos / "A - B.jpg").write_bytes(b"top level")
        self.project = self.open_album()

    def open_album(self):
        return Project(self.photos, self.state, self.exports)

    def test_marks_are_exclusive_and_persist(self):
        self.project.mark(0, 0, "keep")
        self.project.mark(0, 0, "maybe")
        saved = self.open_album().snapshot()["rounds"][0]
        self.assertEqual(saved["keep"], [])
        self.assertEqual(saved["maybe"], [0])

    def test_same_filename_in_another_album(self):
        self.project.mark(0, 0, "keep")
        other = self.root / "other"
        other.mkdir()
        (other / "A - B.jpg").write_bytes(b"another photo")
        project = Project(other, self.state, self.exports)
        self.assertEqual(project.rounds[0]["keep"], [])
        self.assertNotEqual(project.preview_dir, self.project.preview_dir)

    def test_earlier_edits_hide_and_restore_later_picks(self):
        project = self.project
        project.mark(0, 0, "keep")
        project.new_round()
        project.mark(1, 0, "keep")
        project.mark(0, 0, None)
        self.assertEqual(project.snapshot()["rounds"][1]["keep"], [])
        with self.assertRaises(ValueError):
            project.new_round()
        project.mark(0, 0, "maybe")
        self.assertEqual(project.snapshot()["rounds"][1]["keep"], [0])

    def test_export_preserves_both_colliding_names_and_originals(self):
        def originals():
            return {p: p.read_bytes() for p in self.photos.rglob("*") if p.is_file()}

        before = originals()
        self.project.mark(0, 0, "keep")
        self.project.mark(0, 1, "maybe")
        first, count = self.project.export(0, True)
        second, _ = self.project.export(0, True)
        self.assertNotEqual(first, second)
        self.assertEqual(count, 2)
        self.assertCountEqual([p.read_bytes() for p in first.iterdir()], before.values())
        self.assertEqual(originals(), before)

    def test_reject_output_inside_album_before_writing(self):
        unsafe = self.photos / "output"
        with self.assertRaises(ValueError):
            Project(self.photos, unsafe, self.exports)
        with self.assertRaises(ValueError):
            Project(self.photos, self.state, unsafe)
        self.assertFalse(unsafe.exists())

    def test_save_failure_preserves_previous_marks(self):
        self.project.mark(0, 0, "keep")
        with patch("app.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.project.mark(0, 0, "maybe")
        self.assertEqual(self.project.rounds, self.open_album().rounds)

    def test_preview_changes_with_source(self):
        def preview(src, out, size):
            out.write_bytes(src.read_bytes())
            return True

        with patch("app.make_preview", preview):
            first = self.project.preview(0, "thumb")
            (self.photos / "A - B.jpg").write_bytes(b"changed image")
            second = self.project.preview(0, "thumb")
        self.assertNotEqual(first, second)
        self.assertEqual(second.read_bytes(), b"changed image")
