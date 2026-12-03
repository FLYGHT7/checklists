import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path

import receive_release as rr

SHA = "a" * 40
OTHER = "b" * 40


def tar_bytes(entries):
    """entries: list of (name, bytes|None for dir|('symlink', target))."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif isinstance(data, tuple):
                info.type = tarfile.SYMTYPE
                info.linkname = data[1]
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    return buf


class ParseCommandTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(rr.parse_command(f"publish {SHA}"), ("publish", SHA))
        self.assertEqual(rr.parse_command("rollback"), ("rollback", None))
        self.assertEqual(rr.parse_command("status"), ("status", None))

    def test_rejected(self):
        for raw in ["", "probe", "publish", "publish main", f"publish {SHA} x",
                    f"publish {SHA.upper()}", "status; rm -rf /", "bash"]:
            with self.subTest(raw=raw):
                with self.assertRaises(rr.DeployError):
                    rr.parse_command(raw)


class EnvFileTests(unittest.TestCase):
    def test_parse(self):
        env = rr.parse_env_file(
            "# comment\nA=1\nB = 'two'\nC=\"x=y\"\n\nbad line\n1X=no\nALLOWED_HOSTS=a.example,b\n"
        )
        self.assertEqual(env, {"A": "1", "B": "two", "C": "x=y", "ALLOWED_HOSTS": "a.example,b"})


class RedactTests(unittest.TestCase):
    def test_hides_url_passwords(self):
        shown = rr.redact("pg_dump --file=x postgres://checklists:s3cr3t-hex@127.0.0.1:5432/checklists")
        self.assertNotIn("s3cr3t", shown)
        self.assertIn("postgres://checklists:***@127.0.0.1:5432/checklists", shown)
        self.assertEqual(rr.redact("manage.py migrate --noinput"), "manage.py migrate --noinput")


class UnpackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.target = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_extracts_files_and_dirs(self):
        rr.unpack(tar_bytes([("app", None), ("app/manage.py", b"print(1)"), ("README.md", b"x")]), self.target)
        self.assertEqual((self.target / "app/manage.py").read_bytes(), b"print(1)")
        self.assertEqual(oct((self.target / "README.md").stat().st_mode & 0o777), "0o644")

    def test_rejects_traversal(self):
        for name in ["../evil", "/etc/passwd", "a/../../evil"]:
            with self.subTest(name=name):
                with self.assertRaises(rr.DeployError):
                    rr.unpack(tar_bytes([(name, b"x")]), self.target)

    def test_rejects_symlinks(self):
        with self.assertRaises(rr.DeployError):
            rr.unpack(tar_bytes([("link", ("symlink", "/etc/passwd"))]), self.target)

    def test_corrupt_archive(self):
        import gzip
        with self.assertRaises(rr.DeployError):
            rr.unpack(io.BytesIO(gzip.compress(b"not a tarball")), self.target)

    def test_size_limit(self):
        old = rr.MAX_SIZE
        rr.MAX_SIZE = 10
        try:
            with self.assertRaises(rr.DeployError):
                rr.unpack(tar_bytes([("big", b"x" * 11)]), self.target)
        finally:
            rr.MAX_SIZE = old


class PointerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "releases" / SHA).mkdir(parents=True)
        (self.root / "releases" / OTHER).mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_activate_and_read(self):
        rr.activate(self.root, "current", self.root / "releases" / SHA)
        self.assertEqual(rr.pointer(self.root, "current").name, SHA)
        rr.activate(self.root, "current", self.root / "releases" / OTHER)
        self.assertEqual(rr.pointer(self.root, "current").name, OTHER)

    def test_pointer_outside_releases_is_ignored(self):
        (self.root / "current").symlink_to("/etc")
        self.assertIsNone(rr.pointer(self.root, "current"))

    def test_prune_keeps_current_and_previous(self):
        shas = [f"{i:x}" * 40 for i in range(1, 8)]
        for i, sha in enumerate(shas):
            d = self.root / "releases" / sha
            d.mkdir()
            os.utime(d, (1000 + i, 1000 + i))
        os.utime(self.root / "releases" / SHA, (1, 1))  # oldest
        rr.activate(self.root, "current", self.root / "releases" / SHA)
        rr.prune(self.root, keep=2)
        left = {p.name for p in (self.root / "releases").iterdir()}
        self.assertIn(SHA, left)  # protected although oldest
        self.assertEqual(len(left), 3)


if __name__ == "__main__":
    unittest.main()
