"""PBQuant Desktop shell: a Jupyter server extension.

Serves the shell (Management Center, Help Center, project and app frames) on the same origin as JupyterLab, and
forwards the shell's API calls to the PersonalBB worker that started this server:

    /pbquant/static/<file>       the shell's own files (this package's static/ folder)
    /pbquant/pql/catalog.json    pql's catalogue of data items
    /pbquant/api/<rest>          -> <PERSONALBB_URL>/api/pbq/<rest>   (GET and POST)
    /pbquant/api/assistant       -> <PERSONALBB_URL>/api/ai/pbq       (POST; the answer is passed on as it arrives)
    /pbquant, /pbquant/<page>    static/index.html (a single-page app that routes on location.pathname)

Everything but the static files needs the Jupyter login. POSTs carry Jupyter's XSRF token like any Jupyter API call.
Runs inside the Jupyter server process: it must not import personalbb_worker. Contract: docs/pbquant.md.
"""

import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
PQL_CATALOG = HERE.parent / "pql" / "catalog.json"
API_PREFIX = "/api/pbq/"
PROXY_TIMEOUT = 180.0  # seconds; a snapshot or an import of a large project can take a while
MAX_BODY = 1 << 20  # bytes of a proxied request body: every route takes a small JSON object
_REST = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$")
# Response headers of the worker that are passed on (everything else is this server's business).
_PASS_HEADERS = ("Content-Type", "Retry-After", "Cache-Control")
# Shell API paths that are not /api/pbq/ routes: the assistant (an NDJSON stream) lives with the worker's AI routes.
ALIASES = {"assistant": "/api/ai/pbq", "assistant/forget": "/api/ai/pbq/forget"}
STREAMED = frozenset({"assistant"})
STREAM_TIMEOUT = 900.0  # seconds; an answer with several model calls
POLL_SLICE = 0.25  # seconds between two looks at a kernel socket (patch_kernel_channels)


def worker_url() -> str:
    """Base URL of the worker that started this server; only a loopback http address is accepted."""
    url = (os.environ.get("PERSONALBB_URL") or "").strip().rstrip("/")
    if not re.match(r"^http://(127\.0\.0\.1|localhost):\d{1,5}$", url):
        raise ValueError("PERSONALBB_URL is not a local worker address")
    return url


def target_url(rest: str, query: str = "") -> str:
    """The worker URL for a shell API path, or ValueError when the path is not a plain /api/pbq/ route."""
    if not _REST.match(rest or ""):
        raise ValueError("unknown route")
    if rest in ALIASES:
        return f"{worker_url()}{ALIASES[rest]}" + (f"?{query}" if query else "")
    return f"{worker_url()}{API_PREFIX}{rest}" + (f"?{query}" if query else "")


def patch_kernel_channels(log=None) -> bool:
    """Make the kernel client's wait for a message poll in short slices instead of once, without limit.

    Voilà runs a published notebook with nbclient inside this server. nbclient waits for the kernel's reply with an
    endless poll on the shell socket and, while it waits, sends widget state on that same socket (an Output widget
    that captured a figure does this). In this server on Windows the wake-up for the reply is then sometimes lost: the
    kernel has answered and is idle, the poll never returns and the app page loads forever. Measured with a notebook
    that shows a plotly figure inside an Output widget (jupyter_client 8.10, pyzmq 27.3, nbclient 0.11, ipykernel 7.4):
    5 of 10 renders hung without this, 0 of 16 with it. A sliced poll looks at the socket again every POLL_SLICE
    seconds, so a lost wake-up costs at most that. Same result and same Empty on timeout as the original.

    Returns False (and changes nothing) when jupyter_client's channel no longer looks like the one this was written for.
    """
    import time
    from queue import Empty

    try:
        from jupyter_client.channels import AsyncZMQSocketChannel as Channel
    except ImportError:
        return False
    if getattr(Channel.get_msg, "_pbquant_sliced", False):
        return True
    if not callable(getattr(Channel, "_recv", None)) or "poll" not in getattr(Channel.get_msg, "__code__", type("c", (), {"co_names": ()})).co_names:
        if log is not None:
            log.warning("pbquant_ext | kernel channel not patched: jupyter_client changed (apps may hang on Output widgets)")
        return False

    async def get_msg(self, timeout=None):
        """Gets a message if there is one that is ready (polling in slices; see pbquant_ext.patch_kernel_channels)."""
        assert self.socket is not None
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            left = POLL_SLICE if deadline is None else min(POLL_SLICE, max(0.0, deadline - time.monotonic()))
            if await self.socket.poll(int(left * 1000)):
                return await self._recv()
            if deadline is not None and time.monotonic() >= deadline:
                raise Empty

    get_msg._pbquant_sliced = True
    Channel.get_msg = get_msg
    return True


def _jupyter_server_extension_points():
    return [{"module": "pbquant_ext"}]


def _load_jupyter_server_extension(serverapp):
    import json

    from jupyter_server.base.handlers import JupyterHandler
    from jupyter_server.utils import url_path_join
    from tornado import httpclient, web

    class Shell(JupyterHandler):
        """index.html for every page of the shell; never cached, so an app update shows at the next load."""

        @web.authenticated
        def get(self, _page=None):
            index = STATIC / "index.html"
            if not index.is_file():
                raise web.HTTPError(404, "the PBQuant shell is not installed")
            # jupyter_server sets the _xsrf cookie only when the token is read; the shell needs it for every POST.
            self.xsrf_token  # noqa: B018
            self.set_header("Content-Type", "text/html; charset=utf-8")
            self.set_header("Cache-Control", "no-store")
            self.finish(index.read_bytes())

    class Static(web.StaticFileHandler):
        def set_extra_headers(self, path):
            self.set_header("Cache-Control", "no-cache")  # revalidate with the ETag: files change when the app updates
            self.set_header("X-Content-Type-Options", "nosniff")

    class Catalog(JupyterHandler):
        @web.authenticated
        def get(self):
            if not PQL_CATALOG.is_file():
                raise web.HTTPError(404, "pql catalogue not found")
            self.set_header("Content-Type", "application/json; charset=utf-8")
            self.set_header("Cache-Control", "no-cache")
            self.finish(PQL_CATALOG.read_bytes())

    class Api(JupyterHandler):
        """Forward to the worker. The worker answers JSON (or a PNG for a preview); its status code is passed on."""

        def _fail(self, status: int, message: str):
            self.set_status(status)
            self.set_header("Content-Type", "application/json; charset=utf-8")
            self.finish(json.dumps({"error": message}))

        async def _forward(self, rest: str, method: str):
            try:
                url = target_url(rest, self.request.query)
            except ValueError as e:
                return self._fail(404, str(e))
            body = self.request.body if method == "POST" else None
            if body is not None and len(body) > MAX_BODY:
                return self._fail(413, "request body too large")
            headers = {"Content-Type": "application/json"} if method == "POST" else {}
            if method == "POST" and rest in STREAMED:
                return await self._stream(url, body, headers)
            req = httpclient.HTTPRequest(url, method=method, body=body, headers=headers, request_timeout=PROXY_TIMEOUT,
                                         connect_timeout=5.0, follow_redirects=False, decompress_response=True,
                                         allow_nonstandard_methods=False)
            try:
                resp = await httpclient.AsyncHTTPClient().fetch(req, raise_error=False)
            except Exception as e:  # noqa: BLE001 — connection refused, timeout: the worker is not answering
                return self._fail(502, f"o worker do PersonalBB não respondeu / the PersonalBB worker did not answer ({type(e).__name__})")
            if resp.code == 599:
                return self._fail(502, "o worker do PersonalBB não respondeu / the PersonalBB worker did not answer")
            self.set_status(resp.code)
            for h in _PASS_HEADERS:
                if h in resp.headers:
                    self.set_header(h, resp.headers[h])
            self.finish(resp.body or b"")

        async def _stream(self, url: str, body: bytes, headers: dict):
            """Pass an NDJSON answer on line by line. An error answer (JSON, not a stream) keeps its status."""
            started = False

            def on_header(line: str):
                nonlocal started
                m = re.match(r"HTTP/\d\.\d\s+(\d{3})", line)
                if m:
                    self.set_status(int(m.group(1)))
                    return
                name, _, value = line.partition(":")
                if name.strip().lower() == "content-type":
                    self.set_header("Content-Type", value.strip())

            def on_chunk(chunk: bytes):
                nonlocal started
                if not started:
                    started = True
                    self.set_header("Cache-Control", "no-cache")
                    self.set_header("X-Accel-Buffering", "no")
                self.write(chunk)
                self.flush()

            req = httpclient.HTTPRequest(url, method="POST", body=body, headers=headers, request_timeout=STREAM_TIMEOUT,
                                         connect_timeout=5.0, follow_redirects=False, header_callback=on_header,
                                         streaming_callback=on_chunk)
            try:
                resp = await httpclient.AsyncHTTPClient().fetch(req, raise_error=False)
            except Exception as e:  # noqa: BLE001
                if started:
                    return self.finish(json.dumps({"type": "error", "error": f"connection to the worker lost ({type(e).__name__})"}) + chr(10))
                return self._fail(502, f"o worker do PersonalBB não respondeu / the PersonalBB worker did not answer ({type(e).__name__})")
            if resp.code == 599 and not started:
                return self._fail(502, "o worker do PersonalBB não respondeu / the PersonalBB worker did not answer")
            self.finish()

        @web.authenticated
        async def get(self, rest):
            await self._forward(rest, "GET")

        @web.authenticated
        async def post(self, rest):
            await self._forward(rest, "POST")

    web_app = serverapp.web_app
    base = web_app.settings.get("base_url", "/")
    web_app.add_handlers(".*$", [
        (url_path_join(base, r"/pbquant/static/(.*)"), Static, {"path": str(STATIC)}),
        (url_path_join(base, r"/pbquant/pql/catalog\.json"), Catalog),
        (url_path_join(base, r"/pbquant/api/(.*)"), Api),
        (url_path_join(base, r"/pbquant(/.*)?"), Shell),
    ])
    serverapp.log.info("pbquant_ext | shell at %spbquant/", base)
    patch_kernel_channels(serverapp.log)
