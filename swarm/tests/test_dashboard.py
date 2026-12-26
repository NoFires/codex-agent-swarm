import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/swarm/scripts'


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, CODEX_HOME=tmp.name, CODEX_THREAD_ID='first')
        manifest = json.loads((ROOT / '.codex-plugin/plugin.json').read_text())
        config = json.loads((ROOT / manifest['mcpServers']).read_text())['mcpServers']['swarm-board']
        self.command = [sys.executable, *config['args']]

    def rpc(self, method, **params):
        request = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})
        reply = subprocess.check_output(self.command, cwd=ROOT, env=self.env,
                                        input=request + '\n', text=True, timeout=10)
        return json.loads(reply)

    def create(self, key):
        db = self.home / (key + ' #.sqlite')
        subprocess.check_output([sys.executable, str(SCRIPTS / 'board.py'), '--db', str(db),
                                 'init', '--title', key])
        before = db.read_bytes()
        subprocess.check_call([*self.command, '--link', str(db)], cwd=ROOT,
                              env=dict(self.env, CODEX_THREAD_ID=key))
        self.assertEqual(before, db.read_bytes())
        return db

    def test_entrypoints_and_resource(self):
        init = self.rpc('initialize', protocolVersion='2025-11-25')['result']
        self.assertEqual(init['serverInfo']['title'], 'Swarm')
        self.assertIn('resources', init['capabilities'])
        tools = self.rpc('tools/list')['result']['tools']
        self.assertEqual([t['_meta']['openai/ui']['entrypoints'][0]['type'] for t in tools[:2]],
                         ['global', 'thread'])
        uri = tools[-1]['_meta']['ui']['resourceUri']
        resource = self.rpc('resources/read', uri=uri)['result']['contents'][0]
        self.assertEqual(resource['mimeType'], 'text/html;profile=mcp-app')
        self.assertIn('ui/initialize', resource['text'])
        self.assertNotIn('fetch(', resource['text'])
        self.assertIn('error', self.rpc('resources/read', uri='file:///other'))

    def test_isolation_selection_and_missing_board(self):
        db = self.create('first')
        self.create('second')
        before = db.read_bytes()
        for name in ('swarm_panel', 'swarm_show'):
            result = self.rpc('tools/call', name=name, _meta={'threadId': 'first'})['result']
            self.assertEqual(result['_meta']['board']['title'], 'first')
            self.assertFalse(result['_meta']['board']['native_live'])
            self.assertNotIn('first', str(result['content']))
            self.assertIsNone(self.rpc('tools/call', name=name)['result']['_meta']['board'])
            self.assertIn('error', self.rpc('tools/call', name=name, arguments={'key': 'second'}))
        self.assertEqual(before, db.read_bytes())
        self.assertIn('error', self.rpc('tools/call', name='swarm_dashboard', arguments={'key': '../x'}))
        data = self.rpc('tools/call', name='swarm_dashboard', arguments={'key': 'second'})['result']['_meta']
        self.assertEqual(data['board']['title'], 'second')
        self.assertEqual(len(data['choices']), 2)
        db.unlink()
        result = self.rpc('tools/call', name='swarm_panel', _meta={'thread_id': 'first'})
        self.assertIsNone(result['result']['_meta']['board'])
        self.assertFalse(db.exists())
