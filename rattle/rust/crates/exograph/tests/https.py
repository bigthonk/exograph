"""A private HTTPS upstream for git.rs. Use the existing smart HTTP fixture."""
import base64
import os
import ssl
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, sys.argv[1])
from server import backend


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        expected = b"Basic " + base64.b64encode(b"test:fixture")
        if self.headers.get("Authorization") != expected.decode():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="fixture"')
            self.end_headers()
            return
        headers = {k.lower(): v for k, v in self.headers.items()}
        body = self.rfile.read(int(headers.get("content-length", 0)))
        status, kept, payload = backend(os.getcwd(), self.command, self.path, headers, body)
        self.send_response(int(status.split()[0]))
        for key, value in kept:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_POST = do_GET

    def log_message(self, *args):
        pass


server = HTTPServer(("localhost", 0), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain("cert", "key")
server.socket = context.wrap_socket(server.socket, server_side=True)
print(server.server_port, flush=True)
server.serve_forever()
