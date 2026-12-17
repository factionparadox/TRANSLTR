# SPDX-License-Identifier: GPL-3.0-or-later
"""A very small WebDAV server, for one purpose: to be the "cloud" Seedvault backs up to.

Seedvault can store its backup on a WebDAV server. TRANSCRIBR runs this one on
the computer, listening only on the loopback address, and has adb forward the
phone's own localhost to it down the USB cable (see appdata.py). Seedvault's
data therefore never touches Wi-Fi or the internet, needs no space on the
phone, and ends up inside the TRANSCRIBR backup file.

It serves one folder, to one user name and password, and implements only what
a backup client needs: OPTIONS, PROPFIND, MKCOL, PUT, GET, HEAD, DELETE, MOVE.
"""

import base64
import hmac
import os
import shutil
import threading
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

COPY = 1024 * 1024  # bytes moved per read when streaming a body


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, which backup clients expect
    server_version = "TRANSCRIBR"

    def log_message(self, *args):
        """Stay quiet; the window reports progress, not a web log."""

    # ------------------------------------------------------------ helpers

    def _allowed(self):
        """Check the user name and password. Sends the refusal itself when they are wrong."""
        given = self.headers.get("Authorization", "")
        want = "Basic " + base64.b64encode(f"{self.server.user}:{self.server.password}".encode()).decode()
        # compare_digest: the time taken must not reveal how much of the password was right.
        if hmac.compare_digest(given.encode(), want.encode()):
            return True
        self._body()  # read and drop whatever was sent, so the connection stays usable
        self._reply(401, headers={"WWW-Authenticate": 'Basic realm="TRANSCRIBR"'})
        return False

    def _local(self, url_path=None):
        """The file or folder a request path names, or None if it would escape the served folder."""
        parts = [
            p for p in unquote(urlsplit(self.path if url_path is None else url_path).path).split("/") if p
        ]
        if any(p in (".", "..") or "\x00" in p or "\\" in p for p in parts):
            return None
        return self.server.root.joinpath(*parts)

    def _reply(self, code, body=b"", content_type=None, headers=None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _body(self, sink=None):
        """Read the request body (plain or chunked) into `sink`, or discard it. Returns its length."""
        total = 0

        def take(n):
            nonlocal total
            while n:
                data = self.rfile.read(min(n, COPY))
                if not data:
                    raise ConnectionError("the phone stopped sending")
                if sink:
                    sink.write(data)
                total += len(data)
                n -= len(data)

        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            # Each chunk: a hex length line, that many bytes, a blank line. Zero length ends it.
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while self.rfile.readline().strip():
                        pass  # optional trailer lines
                    break
                take(size)
                self.rfile.readline()
        else:
            take(int(self.headers.get("Content-Length") or 0))
        return total

    # ------------------------------------------------------------ methods

    def do_OPTIONS(self):
        self._body()
        self._reply(
            200, headers={"DAV": "1", "Allow": "OPTIONS, PROPFIND, MKCOL, PUT, GET, HEAD, DELETE, MOVE"}
        )

    def do_PROPFIND(self):
        """List a folder (Depth: 1) or describe one item (Depth: 0)."""
        self._body()
        if not self._allowed():
            return
        target = self._local()
        if target is None or not target.exists():
            return self._reply(404)
        items = [target]
        if target.is_dir() and self.headers.get("Depth", "1") != "0":
            items += sorted(target.iterdir())
        free = shutil.disk_usage(self.server.root).free
        out = ['<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">']
        for item in items:
            rel = item.relative_to(self.server.root).as_posix()
            href = "/" + quote(rel) + ("/" if item.is_dir() and rel != "." else "")
            href = "/" if rel == "." else href
            st = item.stat()
            kind = "<D:collection/>" if item.is_dir() else ""
            size = "" if item.is_dir() else f"<D:getcontentlength>{st.st_size}</D:getcontentlength>"
            out.append(
                f"<D:response><D:href>{escape(href)}</D:href><D:propstat><D:prop>"
                f"<D:displayname>{escape(item.name)}</D:displayname>"
                f"<D:resourcetype>{kind}</D:resourcetype>{size}"
                f"<D:getlastmodified>{formatdate(st.st_mtime, usegmt=True)}</D:getlastmodified>"
                f"<D:quota-available-bytes>{free}</D:quota-available-bytes>"
                "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
            )
        out.append("</D:multistatus>")
        self._reply(207, "".join(out).encode(), 'application/xml; charset="utf-8"')

    def do_MKCOL(self):
        self._body()
        if not self._allowed():
            return
        target = self._local()
        if target is None:
            return self._reply(403)
        if target.exists():
            return self._reply(405)  # already there
        if not target.parent.is_dir():
            return self._reply(409)  # the folder above must exist first
        target.mkdir(mode=0o700)
        self._reply(201)

    def do_PUT(self):
        """Store a file. It is written under a temporary name and renamed when complete."""
        if not self._allowed():
            return
        target = self._local()
        if target is None or target == self.server.root or target.is_dir():
            self._body()
            return self._reply(403)
        if not target.parent.is_dir():
            self._body()
            return self._reply(409)
        existed = target.exists()
        temp = target.with_name(f".{target.name}.{threading.get_ident()}.part")
        try:
            with open(temp, "wb") as f:
                self._body(f)
            os.replace(temp, target)  # a half-sent file never appears under its real name
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        self.server.wrote()
        self._reply(204 if existed else 201)

    def do_GET(self):
        self._body()
        if not self._allowed():
            return
        target = self._local()
        if target is None or not target.is_file():
            return self._reply(404)
        size = target.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(target, "rb") as f:
            shutil.copyfileobj(f, self.wfile, COPY)

    do_HEAD = do_GET

    def do_DELETE(self):
        self._body()
        if not self._allowed():
            return
        target = self._local()
        if target is None or target == self.server.root:
            return self._reply(403)
        if not target.exists():
            return self._reply(404)
        shutil.rmtree(target) if target.is_dir() else target.unlink()
        self.server.wrote()
        self._reply(204)

    def do_MOVE(self):
        """Rename. Backup clients upload under a temporary name and move it into place."""
        self._body()
        if not self._allowed():
            return
        source = self._local()
        dest = self._local(self.headers.get("Destination", ""))
        if source is None or dest is None or source == self.server.root:
            return self._reply(403)
        if not source.exists():
            return self._reply(404)
        if not dest.parent.is_dir():
            return self._reply(409)
        existed = dest.exists()
        if existed and self.headers.get("Overwrite", "T").upper() == "F":
            return self._reply(412)
        if existed and dest.is_dir():
            shutil.rmtree(dest)
        os.replace(source, dest)
        self.server.wrote()
        self._reply(204 if existed else 201)


class Server:
    """Serve `root` over WebDAV on 127.0.0.1 until `stop()`. `port` 0 picks a free one."""

    def __init__(self, root, user, password, port=0):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Loopback only: nothing else on the network can reach it.
        self._http = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self._http.daemon_threads = True
        self._http.root, self._http.user, self._http.password = self.root, user, password
        self.writes = 0  # how many changes the phone has made; lets the window show activity
        self._http.wrote = self._wrote
        self.port = self._http.server_address[1]
        self._thread = threading.Thread(target=self._http.serve_forever, daemon=True)
        self._thread.start()

    def _wrote(self):
        self.writes += 1

    def stop(self):
        self._http.shutdown()
        self._http.server_close()
        self._thread.join(timeout=5)
