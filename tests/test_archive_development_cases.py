import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from archive_development_cases import write_archive


class ArchiveTests(unittest.TestCase):
    def test_preserves_bytes_and_manifest_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'archive.zip'
            files = {'C01/raw.log': b'line\r\n', 'C03/answer.txt': 'Ответ'.encode()}
            write_archive(output, files, {'schema': 1})
            original = output.read_bytes()
            with zipfile.ZipFile(output) as archive:
                manifest = json.loads(archive.read('archive-manifest.json'))
                for name, data in files.items():
                    self.assertEqual(archive.read(name), data)
                    self.assertEqual(manifest['files_sha256'][name], hashlib.sha256(data).hexdigest())
            with self.assertRaises(FileExistsError):
                write_archive(output, {'new': b'changed'}, {})
            self.assertEqual(original, output.read_bytes())
