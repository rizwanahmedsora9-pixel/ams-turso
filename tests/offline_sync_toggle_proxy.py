"""A switchable "front door" for the real-browser tests of the offline add-on.

The browser talks to THIS (a port on this machine); this forwards every connection to the real ERP
server behind it.  Two things a plain test server cannot do:

    proxy.down()   the port stops answering at once and every open connection is cut, so the
                   browser meets exactly what a person meets when the signal is gone or the
                   server is down: "connection refused".
    proxy.up()     the same port answers again (so the browser's address does not change).

    proxy.drop_next_answer("POST /api/sync")
                   the next request that starts with that text is passed to the ERP and
                   handled in full - then its answer is thrown away and the connection is cut.
                   That is the worst moment for a device to lose the signal: the server SAVED the
                   entry, the device never heard back.

The backend must close its connection after every answer (HTTP/1.0), so one connection = one
request and the first line of the first chunk says what the request is.  ``backend_handler()``
gives such a handler for werkzeug's server.
"""
from __future__ import annotations

import select
import socket
import threading

from werkzeug.serving import WSGIRequestHandler


def backend_handler():
    """A werkzeug request handler that answers HTTP/1.0 (one request per connection)."""

    class OneRequestPerConnection(WSGIRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_request(self, *args, **kwargs):  # the tests do not need the server's access log
            pass

    return OneRequestPerConnection


class ToggleProxy:
    def __init__(self, backend_port: int, host: str = "127.0.0.1"):
        self.host = host
        self.backend = (host, backend_port)
        self.port = None
        self.requests_seen: list = []  # "GET /sw.js", "POST /api/sync", ... in order of arrival
        self.dropped: list = []  # requests whose answers were thrown away
        self._drop_prefixes: list = []
        self._lock = threading.Lock()
        self._listener = None
        self._open: set = set()
        self.up()

    # ---------------------------------------------------------- switching ----
    def up(self):
        with self._lock:
            if self._listener is not None:
                return
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((self.host, self.port or 0))
            listener.listen(64)
            self.port = listener.getsockname()[1]
            self._listener = listener
        threading.Thread(target=self._accept_loop, args=(listener,), daemon=True).start()

    def down(self):
        with self._lock:
            listener, self._listener = self._listener, None
            open_now, self._open = list(self._open), set()
        if listener is not None:
            try:
                listener.shutdown(socket.SHUT_RDWR)  # wakes a blocked accept()
            except OSError:
                pass
            listener.close()
        for sock in open_now:
            for how in (socket.SHUT_RDWR,):
                try:
                    sock.shutdown(how)
                except OSError:
                    pass
            sock.close()

    def stop(self):
        self.down()

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def is_up(self) -> bool:
        return self._listener is not None

    def drop_next_answer(self, request_start: str = "POST /api/sync"):
        with self._lock:
            self._drop_prefixes.append(request_start)

    # ------------------------------------------------------------ plumbing ----
    def _track(self, sock):
        with self._lock:
            self._open.add(sock)

    def _forget(self, sock):
        with self._lock:
            self._open.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self, listener):
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                return  # the listener was closed by down()
            self._track(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _take_drop(self, request: str) -> bool:
        with self._lock:
            for prefix in self._drop_prefixes:
                if request.startswith(prefix):
                    self._drop_prefixes.remove(prefix)
                    return True
        return False

    def _serve(self, client):
        backend = None
        try:
            first = client.recv(65536)
            if not first:
                return
            line = first.split(b"\r\n", 1)[0].decode("latin-1")
            request = " ".join(line.split(" ")[:2])
            with self._lock:
                self.requests_seen.append(request)
            drop = self._take_drop(request)
            backend = socket.create_connection(self.backend, timeout=60)
            self._track(backend)
            backend.sendall(first)
            self._pipe(client, backend, deliver=not drop)
            if drop:
                with self._lock:
                    self.dropped.append(request)
        except OSError:
            pass
        finally:
            self._forget(client)
            if backend is not None:
                self._forget(backend)

    @staticmethod
    def _pipe(client, backend, deliver: bool):
        """Copy both ways until the backend has finished its answer.  With deliver=False the answer is read and dropped."""
        sockets = [client, backend]
        client_open = True
        while True:
            readable, _, _ = select.select(sockets, [], [], 120)
            if not readable:
                return
            for sock in readable:
                data = sock.recv(65536)
                if sock is backend:
                    if not data:
                        return  # the ERP has finished (it closes after every answer)
                    if deliver:
                        client.sendall(data)
                else:
                    if not data:
                        client_open = False
                        sockets.remove(client)
                        try:
                            backend.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        continue
                    backend.sendall(data)
            if not client_open and backend not in sockets:
                return
