import tempfile
import unittest
from pathlib import Path

from tools.dev.semantic_vector_store import read_index, write_index

META = {"model": "synthetic", "revision": "v1", "dimension": 2, "fixture_sha256": "a" * 64}


class VectorStoreTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vectors.sqlite"
            docs = {"a": (1.0, 0.0), "b": (0.0, 1.0)}
            write_index(path, META, docs)
            self.assertEqual(read_index(path, META), docs)
            with self.assertRaises(FileExistsError):
                write_index(path, META, docs)
            with self.assertRaises(ValueError):
                read_index(path, {**META, "revision": "different"})

    def test_invalid_vectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vectors.sqlite"
            for vector in ((1.0,), (float("nan"), 0), (0, 0)):
                with self.assertRaises(ValueError):
                    write_index(path, META, {"a": vector})
                self.assertFalse(path.exists())

    def test_detects_changed_payload(self):
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vectors.sqlite"
            write_index(path, META, {"a": (1.0, 0.0)})
            original = path.read_bytes()
            read_index(path, META)
            self.assertEqual(original, path.read_bytes())
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("UPDATE docs SET vec = ?", (b"\0" * 16,))
            with self.assertRaises(ValueError):
                read_index(path, META)
