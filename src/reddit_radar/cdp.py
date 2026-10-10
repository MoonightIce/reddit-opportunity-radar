"""Read a page in the user's own Chrome over the DevTools protocol.

Same arrangement as `serp_scan`: Chrome already runs with
`--remote-debugging-port`, the page opens in a **background** tab so the person
using the browser keeps their focus, and nothing here clicks, types or submits.

One addition over `serp_scan`: X's infinite scroll never fires in a background
tab, because the tab is throttled and reports itself hidden. Emulating focus and
an active lifecycle, then sending wheel events, makes it load more posts without
bringing the tab forward.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_CDP_PORT = 9223


class CdpError(RuntimeError):
    """The page could not be read. That is not a page with nothing on it."""


def _version(port: int) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version",
                                    timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        raise CdpError(
            f"no Chrome DevTools endpoint on port {port} ({exc}). "
            f"Start Chrome with --remote-debugging-port={port}."
        ) from exc


def read(
    url: str,
    expression: str,
    *,
    port: int = DEFAULT_CDP_PORT,
    settle_seconds: float = 8.0,
    scrolls: int = 0,
    collect: bool = False,
) -> Any:
    """Open `url` in a background tab, evaluate `expression`, close the tab.

    With `collect=True` the expression is evaluated after every scroll and the
    lists it returns are concatenated, so items that X unloads as it scrolls
    are still captured. Callers dedupe.
    """
    from websockets.sync.client import connect  # imported late: tests need no browser

    browser_ws = _version(port).get("webSocketDebuggerUrl")
    if not browser_ws:
        raise CdpError("Chrome did not expose a browser-level debugger URL")

    def caller(socket):
        state = {"id": 0}

        def call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            state["id"] += 1
            message_id = state["id"]
            socket.send(json.dumps({"id": message_id, "method": method,
                                    "params": params or {}}))
            deadline = time.time() + 45
            while time.time() < deadline:
                message = json.loads(socket.recv(timeout=45))
                if message.get("id") != message_id:
                    continue
                if "error" in message:
                    raise CdpError(f"CDP refused {method}: {message['error']}")
                return message.get("result", {})
            raise CdpError(f"timed out waiting for {method}")
        return call

    def evaluate(call) -> Any:
        # awaitPromise lets an expression act on the page first (X: switch a
        # translated post back to its original) and resolve with the result.
        result = call("Runtime.evaluate", {"expression": expression,
                                           "returnByValue": True, "awaitPromise": True})
        return result.get("result", {}).get("value")

    with connect(browser_ws, open_timeout=15, max_size=None) as browser:
        browser_call = caller(browser)
        target_id = browser_call("Target.createTarget",
                                 {"url": url, "background": True})["targetId"]
        try:
            page_ws = f"ws://127.0.0.1:{port}/devtools/page/{target_id}"
            with connect(page_ws, open_timeout=15, max_size=None) as page:
                call = caller(page)
                call("Emulation.setFocusEmulationEnabled", {"enabled": True})
                call("Page.setWebLifecycleState", {"state": "active"})
                time.sleep(settle_seconds)
                if not collect:
                    for _ in range(scrolls):
                        _wheel(call)
                    return evaluate(call)
                gathered: list[Any] = []
                for step in range(scrolls + 1):
                    gathered.extend(evaluate(call) or [])
                    if step < scrolls:
                        _wheel(call)
                return gathered
        finally:
            try:
                browser_call("Target.closeTarget", {"targetId": target_id})
            except CdpError:
                pass


def _wheel(call) -> None:
    for _ in range(3):
        call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 640,
                                          "y": 700, "deltaX": 0, "deltaY": 1400})
        time.sleep(0.6)
    time.sleep(2.0)


class PageSession:
    """One background tab kept open for several evaluations.

    `read()` opens and closes a tab per call. Some work needs one page for many
    requests — Trends API calls made from the trends.google.com origin, with the
    browser's own cookies and IP — so this keeps the tab until `close()`.
    """

    def __init__(self, url: str, *, port: int = DEFAULT_CDP_PORT, settle_seconds: float = 6.0):
        self.url, self.port, self.settle_seconds = url, port, settle_seconds
        self._browser = self._page = self._target = None
        self._ids = {"browser": 0, "page": 0}

    def _call(self, which: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        socket = self._browser if which == "browser" else self._page
        self._ids[which] += 1
        message_id = self._ids[which]
        socket.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        deadline = time.time() + 60
        while time.time() < deadline:
            message = json.loads(socket.recv(timeout=60))
            if message.get("id") != message_id:
                continue
            if "error" in message:
                raise CdpError(f"CDP refused {method}: {message['error']}")
            return message.get("result", {})
        raise CdpError(f"timed out waiting for {method}")

    def open(self) -> "PageSession":
        from websockets.sync.client import connect

        browser_ws = _version(self.port).get("webSocketDebuggerUrl")
        if not browser_ws:
            raise CdpError("Chrome did not expose a browser-level debugger URL")
        self._browser = connect(browser_ws, open_timeout=15, max_size=None)
        self._target = self._call("browser", "Target.createTarget",
                                  {"url": self.url, "background": True})["targetId"]
        self._page = connect(f"ws://127.0.0.1:{self.port}/devtools/page/{self._target}",
                             open_timeout=15, max_size=None)
        # Focus and lifecycle only matter for pages that scroll-load (X). Chrome
        # refuses them while a fresh tab is still attaching ("Not attached to an
        # active page"), which on 2026-10-09 aborted a whole watch run.
        for method, params in (("Emulation.setFocusEmulationEnabled", {"enabled": True}),
                               ("Page.setWebLifecycleState", {"state": "active"})):
            try:
                self._call("page", method, params)
            except CdpError:
                pass
        time.sleep(self.settle_seconds)
        return self

    def evaluate(self, expression: str, *, await_promise: bool = False) -> Any:
        if self._page is None:
            self.open()
        result = self._call("page", "Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": await_promise})
        if "exceptionDetails" in result:
            raise CdpError(f"page script failed: {result['exceptionDetails'].get('text')}")
        return result.get("result", {}).get("value")

    def close(self) -> None:
        try:
            if self._browser is not None and self._target is not None:
                self._call("browser", "Target.closeTarget", {"targetId": self._target})
        except (CdpError, OSError):
            pass
        for socket in (self._page, self._browser):
            try:
                if socket is not None:
                    socket.close()
            except OSError:
                pass
        self._browser = self._page = self._target = None

    def __enter__(self) -> "PageSession":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()
