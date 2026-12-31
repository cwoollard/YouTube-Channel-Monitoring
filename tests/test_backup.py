import json
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from backup import snapshot
from restore import restore, verify_archive

class BackupTest(unittest.TestCase):
    def test_roundtrip_and_missing_db(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'data').mkdir()
            (root / 'thumbnails').mkdir()
            (root / 'thumbnails' / 'abc.img').write_bytes(b'old-thumbnail')
            db = root / 'data' / 'a.sqlite3'
            with sqlite3.connect(db) as c:
                c.execute('CREATE TABLE observations(video_id TEXT)')
                c.execute("INSERT INTO observations VALUES ('x')")
            (root / 'channels.json').write_text(json.dumps({'channels': [{'id':'a','database':'data/a.sqlite3'}]}))
            archive = snapshot(root / 'channels.json', root / 'backups')
            verify_archive(archive)
            restored = root / 'restored'
            restore(archive, restored)
            self.assertEqual((restored / 'thumbnails' / 'abc.img').read_bytes(), b'old-thumbnail')
            with sqlite3.connect(restored / 'databases' / 'a.sqlite3') as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM observations').fetchone()[0], 1)
            with self.assertRaises(FileExistsError):
                restore(archive, restored)
            db.unlink()
            with self.assertRaises(FileNotFoundError):
                snapshot(root / 'channels.json', root / 'backups')

    def test_wal_databases_leave_no_helper_files_in_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'thumbnails').mkdir()
            ids = ['a', 'b']
            for channel in ids:
                with closing(sqlite3.connect(root / f'{channel}.sqlite3')) as c:
                    self.assertEqual(c.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
                    c.execute('CREATE TABLE observations(video_id TEXT)')
                    c.execute("INSERT INTO observations VALUES ('x')")
                    c.commit()
            (root / 'channels.json').write_text(json.dumps(
                {'channels': [{'id': i, 'database': f'{i}.sqlite3'} for i in ids]}))
            archive = snapshot(root / 'channels.json', root / 'backups')
            with tarfile.open(archive) as tar:
                names = set(tar.getnames())
            self.assertEqual(names, {'channels.json', 'manifest.json',
                                     'databases/a.sqlite3', 'databases/b.sqlite3'})
            # The live databases must stay in WAL mode.
            for channel in ids:
                with closing(sqlite3.connect(root / f'{channel}.sqlite3')) as c:
                    self.assertEqual(c.execute('PRAGMA journal_mode').fetchone()[0], 'wal')

if __name__ == '__main__':
    unittest.main()
