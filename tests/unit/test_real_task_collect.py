"""Copying a run's results for upload: safe names, readable files, no secrets."""

import os
import socket
import stat
import tempfile
import unittest
from pathlib import Path

from tests.real_tasks import collect, measure

ROOT = Path(__file__).resolve().parents[2]

SLUGS = [
    ("claude-haiku-4-5", "claude-haiku-4-5"),
    ("Claude Haiku/4.5", "claude-haiku-4.5"),
    ("a:b|c*d?e", "a-b-c-d-e"),
    ('q"<x>\r\n', "q-x"),
    ("..hidden", "hidden"),
    ("???", "file"),
    ("", "file"),
]


class SlugTests(unittest.TestCase):
    def test_names_use_only_safe_characters(self):
        for given, expected in SLUGS:
            with self.subTest(given=given):
                self.assertEqual(collect.slug(given), expected)

    def test_the_measure_run_names_its_files_with_the_slug(self):
        self.assertIs(measure.slug, collect.slug)


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name) / "results"
        (self.src / "logs").mkdir(parents=True)
        self.dest = Path(self.tmp.name) / "upload"

    def write(self, name, mode=0o600, text="x"):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, mode)

    def names(self):
        return sorted(str(p.relative_to(self.dest)) for p in self.dest.rglob("*") if p.is_file())

    def test_copies_the_allowed_files_readable_with_safe_names(self):
        self.write("claude-haiku-4-5.json")
        self.write("Pair:A.json")
        self.write("report.md")
        self.write("logs/Run 1.log")
        self.write("logs/deep/two.log")
        self.write("notes.txt")
        self.write("other/x.json")
        self.assertEqual(collect.collect(self.src, self.dest), 5)
        self.assertEqual(
            self.names(),
            ["claude-haiku-4-5.json", "logs/deep/two.log", "logs/run-1.log", "pair-a.json", "report.md"],
        )
        for path in self.dest.rglob("*"):
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(mode, 0o755 if path.is_dir() else 0o644, path)

    def test_never_copies_keys_headers_links_pipes_sockets_or_hidden_files(self):
        self.write("openrouter.key")
        self.write("logs/openrouter.header")
        self.write(".benchmark-abc.json")
        self.write("logs/.hidden.log")
        self.write("ok.json")
        (self.src / "link.json").symlink_to(self.src / "ok.json")
        os.mkfifo(self.src / "logs" / "pipe.log")
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(self.src / "logs" / "s.sock"))
        collect.collect(self.src, self.dest)
        self.assertEqual(self.names(), ["ok.json"])

    def test_names_that_collapse_to_one_do_not_overwrite(self):
        self.write("A.json", text="1")
        self.write("a.json", text="2")
        collect.collect(self.src, self.dest)
        self.assertEqual(self.names(), ["a-2.json", "a.json"])

    def test_the_destination_must_be_fresh(self):
        self.dest.mkdir()
        self.assertEqual(collect.main(["--src", str(self.src), "--dest", str(self.dest)]), 1)

    def test_a_missing_source_fails(self):
        self.assertEqual(collect.main(["--src", str(self.src / "none"), "--dest", str(self.dest)]), 1)


class WorkflowTests(unittest.TestCase):
    def test_each_upload_reads_the_collected_folder_not_the_run_folder(self):
        for name, folder in (
            ("benchmark.yml", "benchmark-upload"),
            ("real-task-set.yml", "real-task-upload"),
        ):
            with self.subTest(workflow=name):
                text = (ROOT / ".github/workflows" / name).read_text()
                self.assertIn("sudo python3 tests/real_tasks/collect.py", text)
                self.assertIn("path: ${{ runner.temp }}/" + folder, text)
                self.assertNotIn("-results/*.json", text)


if __name__ == "__main__":
    unittest.main()
