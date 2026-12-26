from contextlib import closing
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit


SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/swarm/scripts'


class DashboardTests(unittest.TestCase):
    def test_single_private_read_only_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'sample #1.sqlite'
            args = ['--db', str(db)]
            dashboard = [sys.executable, str(SCRIPTS / 'dashboard.py'), *args]
            self.assertNotEqual(subprocess.run(dashboard, capture_output=True, timeout=5).returncode, 0)
            self.assertFalse(db.exists())
            subprocess.check_output([sys.executable, str(SCRIPTS / 'board.py'), *args,
                                     'init', '--title', '<b>Example</b>'])
            original = db.read_bytes()
            with subprocess.Popen(dashboard, stdout=subprocess.PIPE, text=True) as process:
                try:
                    url = urlsplit(process.stdout.readline().strip())
                    self.assertEqual(url.hostname, '127.0.0.1')
                    self.assertTrue(url.fragment)

                    def get(path, **headers):
                        with closing(http.client.HTTPConnection(url.netloc, timeout=5)) as client:
                            client.request('GET', path, headers=headers)
                            response = client.getresponse()
                            return response.status, response.read()

                    auth = {'X-Swarm': url.fragment}
                    self.assertNotIn(b'<b>Example</b>', get('/')[1])
                    self.assertEqual(get('/snapshot')[0], 404)
                    self.assertEqual(get('/snapshot', Host='example.org', **auth)[0], 403)
                    self.assertEqual(get('/snapshot?db=other', **auth)[0], 404)
                    self.assertEqual(json.loads(get('/snapshot', **auth)[1])['title'], '<b>Example</b>')
                    self.assertEqual(original, db.read_bytes())
                    with closing(sqlite3.connect(db)) as conn, conn:
                        conn.executemany("INSERT INTO messages(at,author,recipient,channel,text) "
                                         "VALUES('now','coordinator','all','main',?)",
                                         [(str(i),) for i in range(30)])
                    current = json.loads(get('/snapshot', **auth)[1])
                    self.assertFalse(current['native_live'])
                    self.assertEqual(len(current['messages']), 25)
                    self.assertEqual(current['messages'][0]['text'], '29')
                finally:
                    process.terminate()
