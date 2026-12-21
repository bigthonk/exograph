#!/usr/bin/env python3
"""A smart HTTP server for recording exo_smart's tests (gen/record.sh): each request is
answered by `git http-backend` over CGI, and the response body is framed in a different
way per request, so that the recording covers all three framings of an HTTP/1.1 body:

  GET  .../info/refs       Content-Length
  POST ls-refs             chunked, in 61-byte chunks, with a chunk extension and a trailer
  POST fetch               no length: the body ends when the connection closes

GET /old.git/info/refs?... answers 301 with a relative Location to /repo.git, so that a
redirect is recorded too. One connection per request, as the client sends
`Connection: close`.

Usage: server.py <port> <project root>    (stops after SIGTERM)
"""
import os
import socket
import subprocess
import sys


def read_request(conn):
    data = b''
    while b'\r\n\r\n' not in data:
        chunk = conn.recv(4096)
        if not chunk:
            return None
        data += chunk
    head, body = data.split(b'\r\n\r\n', 1)
    lines = head.decode().split('\r\n')
    method, target, _ = lines[0].split(' ', 2)
    headers = {}
    for line in lines[1:]:
        name, value = line.split(':', 1)
        headers[name.strip().lower()] = value.strip()
    length = int(headers.get('content-length', '0'))
    while len(body) < length:
        body += conn.recv(4096)
    return method, target, headers, body


def backend(root, method, target, headers, body):
    path, _, query = target.partition('?')
    env = {
        'PATH': os.environ['PATH'],
        'GIT_PROJECT_ROOT': root,
        'GIT_HTTP_EXPORT_ALL': '1',
        'REQUEST_METHOD': method,
        'PATH_INFO': path,
        'QUERY_STRING': query,
        'CONTENT_TYPE': headers.get('content-type', ''),
        'CONTENT_LENGTH': str(len(body)),
        'REMOTE_ADDR': '127.0.0.1',
        'GIT_PROTOCOL': headers.get('git-protocol', ''),
        'HOME': root,
        'GIT_CONFIG_NOSYSTEM': '1',
    }
    out = subprocess.run(['git', 'http-backend'], input=body, env=env,
                         capture_output=True, check=True).stdout
    head, payload = out.split(b'\r\n\r\n', 1)
    status = '200 OK'
    kept = []
    for line in head.decode().split('\r\n'):
        name, value = line.split(':', 1)
        if name.lower() == 'status':
            status = value.strip()
        elif name.lower() in ('content-type',):
            kept.append((name, value.strip()))
    return status, kept, payload


def chunked(payload):
    out = b''
    for i in range(0, len(payload), 61):
        part = payload[i:i + 61]
        out += b'%x;ext=1\r\n' % len(part) + part + b'\r\n'
    return out + b'0\r\nX-Trailer: yes\r\n\r\n'


def serve(port, root):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('127.0.0.1', port))
    s.listen(4)
    while True:
        conn, _ = s.accept()
        request = read_request(conn)
        if request is None:
            conn.close()
            continue
        method, target, headers, body = request
        if target.startswith('/old.git/'):
            conn.sendall(b'HTTP/1.1 301 Moved Permanently\r\n'
                         b'Location: /repo.git/info/refs?service=git-upload-pack\r\n'
                         b'Content-Length: 0\r\n\r\n')
            conn.close()
            continue
        status, kept, payload = backend(root, method, target, headers, body)
        head = 'HTTP/1.1 %s\r\n' % status
        for name, value in kept:
            head += '%s: %s\r\n' % (name, value)
        if method == 'GET':
            head += 'Content-Length: %d\r\n\r\n' % len(payload)
            data = payload
        elif b'command=ls-refs' in body:
            head += 'Transfer-Encoding: chunked\r\n\r\n'
            data = chunked(payload)
        else:
            head += 'Connection: close\r\n\r\n'
            data = payload
        conn.sendall(head.encode() + data)
        conn.close()


if __name__ == '__main__':
    serve(int(sys.argv[1]), sys.argv[2])
