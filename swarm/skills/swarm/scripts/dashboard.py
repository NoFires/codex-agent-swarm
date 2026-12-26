#!/usr/bin/env python3
"""Local stdio MCP App for explicitly linked Swarm boards."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from urllib.parse import quote

import board


ROOT = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'swarm' / 'boards'
URI = 'ui://swarm/board'
MIME = 'text/html;profile=mcp-app'
RESOURCE = {'name': 'Swarm', 'uri': URI, 'mimeType': MIME}
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="black" stroke-width="1.7"><path d="M12 2 17 5v6l-5 3-5-3V5z'
        'M7 11l-5 3v6l5 3 5-3v-6m5-3 5 3v6l-5 3-5-3"/></svg>')
INFO = {'name': 'swarm-board', 'title': 'Swarm', 'version': '0.2.1',
        'icons': [{'src': 'data:image/svg+xml,' + quote(ICON), 'mimeType': 'image/svg+xml'}]}
TOOLS = {'swarm_dashboard': 'global', 'swarm_panel': 'thread', 'swarm_show': 'inline'}


def snapshot(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('expected an existing board file')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        status = board.run(db, argparse.Namespace(command='status'))
        status['messages'] = [dict(row) for row in db.execute(
            'SELECT * FROM messages ORDER BY seq DESC LIMIT 25')]
        return status


def thread_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', value):
        raise ValueError('missing or invalid thread ID')
    return value


def link(path):
    key = thread_key(os.environ.get('CODEX_THREAD_ID'))
    path = path.absolute()
    status = snapshot(path)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=ROOT, delete=False) as tmp:
        json.dump({'path': str(path), 'title': status['title']}, tmp)
    os.replace(tmp.name, ROOT / (key + '.json'))


def tool(name, view):
    meta = {'ui': {'resourceUri': URI}, 'openai/iconStyle': 'monochrome',
            'openai/ui': {'preferredModelDisplayMode': 'inline'}}
    schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}
    if view != 'inline':
        meta['ui']['visibility'] = ['app']
        meta['openai/ui']['entrypoints'] = [{'type': view}]
    if view == 'global':
        schema['properties']['key'] = {'type': 'string'}
    return {'name': name, 'title': 'Swarm', 'description': 'Show recorded Swarm progress.',
            'inputSchema': schema, '_meta': meta,
            'annotations': {'readOnlyHint': True, 'openWorldHint': False}}


def display(params):
    view = TOOLS[params['name']]
    args = params.get('arguments', {})
    meta = params.get('_meta', {})
    choices = []
    if view == 'global':
        for item in sorted(ROOT.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            if not item.is_symlink():
                choices.append({'key': item.stem, 'title': json.loads(item.read_text())['title']})
        key = args.get('key') or (choices[0]['key'] if choices else None)
    else:
        if args:
            raise ValueError('thread view takes no arguments')
        key = meta.get('threadId') or meta.get('thread_id')
    status = None
    if key:
        entry = ROOT / (thread_key(key) + '.json')
        if entry.is_file() and not entry.is_symlink():
            record = json.loads(entry.read_text())
            try:
                status = snapshot(Path(record['path']))
            except (ValueError, OSError, sqlite3.Error):
                status = None
    # Board contents stay in app-only metadata, outside the model context.
    return {'content': [{'type': 'text', 'text': 'Swarm board' if status else 'No linked board available.'}],
            '_meta': {'view': view, 'choices': choices, 'key': key, 'board': status}}


def dispatch(method, params):
    if method == 'initialize':
        version = params['protocolVersion']
        if version not in ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'):
            version = '2025-11-25'
        return {'protocolVersion': version, 'serverInfo': INFO,
                'capabilities': {'tools': {}, 'resources': {}}}
    if method == 'ping':
        return {}
    if method == 'tools/list':
        return {'tools': [tool(name, view) for name, view in TOOLS.items()]}
    if method == 'tools/call':
        return display(params)
    if method == 'resources/list':
        return {'resources': [RESOURCE]}
    if method == 'resources/templates/list':
        return {'resourceTemplates': []}
    if method == 'resources/read':
        if params['uri'] != URI:
            raise ValueError('unknown resource')
        html = Path(__file__).with_name('dashboard.html').read_text(encoding='utf-8-sig')
        return {'contents': [{'uri': URI, 'mimeType': MIME, 'text': html,
                              '_meta': {'openai/ui': {'availableDisplayModes': ['inline', 'fullscreen']}}}]}
    raise NotImplementedError


def serve():
    for line in sys.stdin.buffer:
        response = {'jsonrpc': '2.0', 'id': None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                raise ValueError('invalid request')
            if 'id' not in request:
                continue
            response['id'] = request['id']
            response['result'] = dispatch(request['method'], request.get('params', {}))
        except NotImplementedError:
            response['error'] = {'code': -32601, 'message': 'Method not found'}
        except (AttributeError, KeyError, TypeError, ValueError, OSError, sqlite3.Error):
            response['error'] = {'code': -32602, 'message': 'Invalid request or unavailable board'}
        print(json.dumps(response), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--link', type=Path, help='Associate an existing board with this Codex thread')
    args = parser.parse_args()
    if args.link:
        try:
            link(args.link)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
    else:
        serve()
