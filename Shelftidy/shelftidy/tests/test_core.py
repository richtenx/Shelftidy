import tempfile
import unittest
from pathlib import Path

from shelftidy import core


def make_book(root: Path, *parts: str) -> Path:
    d = root.joinpath(*parts)
    d.mkdir(parents=True)
    (d / "01.mp3").write_bytes(b"x")
    return d


class ParseTests(unittest.TestCase):
    def test_author_title(self):
        b = core.parse_folder_name("Frank Herbert - Dune")
        self.assertEqual((b.author, b.title, b.series), ("Frank Herbert", "Dune", None))

    def test_junk_and_year_removed(self):
        b = core.parse_folder_name("Frank_Herbert - Dune (Unabridged) [MP3] (1965)")
        self.assertEqual((b.author, b.title, b.year), ("Frank Herbert", "Dune", 1965))

    def test_series(self):
        b = core.parse_folder_name("Frank Herbert - Dune #02 - Dune Messiah")
        self.assertEqual((b.series, b.index, b.title), ("Dune", "2", "Dune Messiah"))

    def test_unreadable(self):
        self.assertIsNone(core.parse_folder_name("Dune"))
        self.assertIsNone(core.parse_folder_name("A - B - C"))

    def test_safe_component(self):
        self.assertEqual(core.safe_component('What? A "Book": Part 1.'), "What A Book Part 1")


class PlanTests(unittest.TestCase):
    def test_plan_and_apply_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_book(root, "Frank Herbert - Dune #1 - Dune (Unabridged)")
            make_book(root, "Frank Herbert - Dune #2 - Dune Messiah")
            make_book(root, "mystery folder")
            actions = core.plan(root)
            by_status = sorted(a.status for a in actions)
            self.assertEqual(by_status, ["move", "move", "review"])

            undo_file = root / "undo.json"
            moved = core.apply(actions, root.resolve(), undo_file)
            self.assertEqual(moved, 2)
            self.assertTrue((root / "Frank Herbert" / "Dune" / "Vol 1 - Dune" / "01.mp3").exists())
            self.assertTrue((root / "Frank Herbert" / "Dune" / "Vol 2 - Dune Messiah" / "01.mp3").exists())

            self.assertEqual(core.undo(undo_file), 2)
            self.assertTrue((root / "Frank Herbert - Dune #1 - Dune (Unabridged)" / "01.mp3").exists())
            self.assertFalse((root / "Frank Herbert").exists())

    def test_standalone_book_clashing_with_series_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_book(root, "Frank Herbert - Dune")
            make_book(root, "Frank Herbert - Dune #2 - Dune Messiah")
            statuses = sorted(a.status for a in core.plan(root))
            self.assertEqual(statuses, ["conflict", "move"])

    def test_conflict_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_book(root, "A Author - Same Title")
            make_book(root, "A Author - Same Title (Unabridged)")
            statuses = sorted(a.status for a in core.plan(root))
            self.assertEqual(statuses, ["conflict", "move"])

    def test_already_organised_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_book(root, "Frank Herbert", "Dune")
            actions = core.plan(root)
            self.assertEqual([a.status for a in actions], ["ok"])


if __name__ == "__main__":
    unittest.main()
