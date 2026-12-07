from hashlib import sha256
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_release import RELEASE_FILES, build


class ReleaseTests(unittest.TestCase):
    def test_archive_is_reproducible_and_excludes_unrelated_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            project = Path(__file__).resolve().parents[1]
            for name in RELEASE_FILES:
                target = source / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(project / name, target)
            for name in (".env", "auth.json", "library.sqlite3", "paper.pdf", "AGENTS.md", "verification.log"):
                (source / name).write_text("must not ship", encoding="utf-8")
            first, checksum = build(source, root / "first")
            second, _ = build(source, root / "second")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(checksum.read_text().split()[0], sha256(first.read_bytes()).hexdigest())
            with ZipFile(first) as archive:
                names = set(archive.namelist())
                self.assertEqual(names, {"research-library/" + name for name in (*RELEASE_FILES, "MANIFEST.sha256")})
                manifest = archive.read("research-library/MANIFEST.sha256").decode("utf-8")
                for line in manifest.splitlines():
                    digest, name = line.split("  ", 1)
                    self.assertEqual(digest, sha256(archive.read("research-library/" + name)).hexdigest())

    def test_incomplete_source_does_not_produce_a_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaisesRegex(ValueError, "Missing"):
                build(root, root / "output")
            self.assertFalse((root / "output").exists())


if __name__ == "__main__":
    unittest.main()
