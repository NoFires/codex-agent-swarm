#!/usr/bin/env python3
"""Serve a temporary, read-only view of one Swarm board."""

import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import time

import board


def snapshot(path):
    if path.is_symlink():
        raise ValueError('board must not be a symbolic link')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        status = board.run(db, argparse.Namespace(command='status'))
        status['messages'] = [dict(row) for row in db.execute(
            'SELECT * FROM messages ORDER BY seq DESC LIMIT 25')]
        return status


class Dashboard(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Keep private board URLs out of access logs.

    def do_GET(self):
        if self.headers.get('Host') != self.server.host:
            return self.send_error(403)
        if self.path == '/':
            data = self.server.page
            mime = 'text/html'
        elif self.path == '/snapshot' and self.headers.get('X-Swarm') == self.server.token:
            try:
                data = json.dumps(snapshot(self.server.path)).encode()
            except (OSError, ValueError, TypeError, sqlite3.Error):
                return self.send_error(503)
            self.server.last_read = time.monotonic()
            mime = 'application/json'
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'; connect-src 'self'; "
                         "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, type=Path)
    path = parser.parse_args().db.absolute()
    try:
        snapshot(path)
        with ThreadingHTTPServer(('127.0.0.1', 0), Dashboard) as server:
            server.path = path
            server.page = Path(__file__).with_name('dashboard.html').read_bytes()
            server.host = '127.0.0.1:' + str(server.server_port)
            server.token = secrets.token_urlsafe(32)
            server.timeout = 1
            server.last_read = time.monotonic()
            print(f'http://{server.host}/#{server.token}', flush=True)
            while time.monotonic() - server.last_read < 300:
                server.handle_request()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
