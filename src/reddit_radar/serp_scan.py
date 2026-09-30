"""Read a real SERP through the user's own Chrome, with the AITDK extension on it.

Two defects this fixes, both recorded in
`docs/keyword-hunt-retrospective-2026-09.md`:

**The agent's own SERP reads were blind to tool sites.** Loading google.com from
the sandbox reported "no tool on page one" for `nacs adapter compatibility
chart`; WebSearch then turned up a 102-model interactive checker that had been
there all along. Three directions were misjudged that way. Driving the user's
Chrome removes the sandbox from the path, and its location is the user's real
one rather than the sandbox's (which geo-pinned to Hong Kong despite `gl=us`).

**Keyword Difficulty is broken for this use.** KD scores backlink strength, and
these SERPs are held by many small purpose-built sites rather than a few
authoritative ones, so every competitor looks weak and KD comes back near zero —
`headphone test` reads KD 3 against eight dedicated tools on page one. The AITDK
extension annotates each result with **monthly visits and domain creation date**,
which measures the thing KD cannot see: `digitaldutch.com` registered in 1999
and `unitconverters.net` in 2008 are the actual suppression on `unit converter`.

Driven over the Chrome DevTools Protocol against a browser the user already
runs with `--remote-debugging-port`. The extension's SERP annotator is a content
script that runs on its own, so nothing here clicks a toolbar button — the
sidebar and popup, which do require one, are deliberately out of scope. Nothing
here touches the extension's private API or the obfuscated key in its bundle.

A SERP that could not be read raises. It is never reported as a SERP with no
competitors, which is the specific mistake this module exists to stop repeating.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

#: The AITDK SEO extension. Its SERP annotator injects without being clicked.
AITDK_EXTENSION_ID = "hhfkpjffbhledfpkhhcoidplcebgdgbk"
DEFAULT_CDP_PORT = 9223
#: The annotator calls out to aitdk.com per result; it needs time to come back.
DEFAULT_SETTLE_SECONDS = 11

_VISITS = re.compile(r"Monthly Visits:\s*([\d.]+)\s*([KMB]?)", re.I)
_DURATION = re.compile(r"Avg\. Visit Duration:\s*([\d:]+)", re.I)
_CREATED = re.compile(r"Domain Created:\s*(\d{4}-\d{2}-\d{2})", re.I)
_SUFFIX = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}

# Rows come from result blocks as before; labels are attached separately.
#
# The earlier version took the first label anywhere inside each block, and some
# `div[data-hveid]` blocks wrap several results: on 2026-09-29 a reddit.com row
# carried the next result's 435,990 visits and 2021 creation date, which were
# LightX's. Now a label belongs to a row only when the smallest ancestor of the
# label that contains any row's title contains exactly one — its own. A label
# that cannot be told apart is dropped, never guessed.
_READ_RESULTS = r"""(() => {
  const ANN = '[class*="aitdk"],[id*="aitdk"],plasmo-csui';
  const results = [], heads = [], seen = new Set();
  document.querySelectorAll('div.g, div[data-hveid]').forEach(el => {
    const a = el.querySelector('a[href^="http"]');
    const h = el.querySelector('h3');
    if (!a || !h) return;
    let host; try { host = new URL(a.href).host; } catch (e) { return; }
    const key = host + '|' + h.textContent.trim();
    if (seen.has(key)) return;
    seen.add(key);
    results.push({ title: h.textContent.trim(), url: a.href, host });
    heads.push(h);
  });
  const annotations = [...document.querySelectorAll(ANN)]
    .filter(n => !(n.parentElement && n.parentElement.closest(ANN)))
    .map(n => {
      const text = (n.textContent || '').replace(/\s+/g, ' ').trim();
      let p = n.parentElement, owned = [];
      while (p) {
        owned = [...new Set(heads.filter(h => p.contains(h)))];
        if (owned.length) break;
        p = p.parentElement;
      }
      return { text, owner: owned.length === 1 ? heads.indexOf(owned[0]) : null };
    })
    .filter(x => x.text);
  return { results, annotations };
})()"""


class SerpScanError(RuntimeError):
    """The SERP could not be read. It is not a SERP with no competitors."""


def _http(path: str, port: int, method: str = "GET") -> Any:
    url = f"http://127.0.0.1:{port}{path}"
    request = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise SerpScanError(
            f"no Chrome DevTools endpoint on port {port} ({exc.reason}). "
            f"Start Chrome with --remote-debugging-port={port}."
        ) from exc
    # /json/close answers in plain text ("Target is closing"), not JSON.
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def parse_annotation(text: str | None) -> dict[str, Any]:
    """Pull the numbers out of the extension's per-result label.

    Absent fields stay None. A result the extension did not annotate is an
    unannotated result, not a site with no traffic.
    """
    if not text:
        return {"monthly_visits": None, "avg_visit_duration": None,
                "domain_created": None}
    visits = _VISITS.search(text)
    duration = _DURATION.search(text)
    created = _CREATED.search(text)
    return {
        "monthly_visits": (
            int(float(visits.group(1)) * _SUFFIX[visits.group(2).upper()])
            if visits else None
        ),
        "avg_visit_duration": duration.group(1) if duration else None,
        "domain_created": created.group(1) if created else None,
    }


def pair_annotations(page: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per result, carrying at most the label that belongs to it.

    `page` is what the browser read: `results` in page order and `annotations`,
    each naming the index of the one result it belongs to, or `owner: None`
    when its container held several results. Such a label is dropped — the
    row stays unannotated (null fields), because a wrong site's traffic and age
    are worse than none. A plain list is taken as rows already paired.
    """
    if isinstance(page, list):
        return page
    rows: list[dict[str, Any]] = []
    row_of: dict[int, int] = {}
    first: dict[tuple[str, str], int] = {}
    for index, result in enumerate(page.get("results") or []):
        key = (result.get("host", ""), result.get("title", ""))
        if key not in first:
            first[key] = len(rows)
            rows.append({"title": result.get("title"), "url": result.get("url"),
                         "host": result.get("host"), "annotation": None})
        row_of[index] = first[key]
    for label in page.get("annotations") or []:
        owner, text = label.get("owner"), label.get("text")
        if owner is None or not text or owner not in row_of:
            continue
        row = rows[row_of[owner]]
        if row["annotation"] is None:
            row["annotation"] = text
    return rows


def scan(
    query: str,
    *,
    port: int = DEFAULT_CDP_PORT,
    geo: str = "us",
    language: str = "en",
    results: int = 20,
    settle_seconds: float = DEFAULT_SETTLE_SECONDS,
    evaluator=None,
) -> dict[str, Any]:
    """Open `query` on Google in the user's Chrome and read the annotated page one.

    `evaluator` is injected for tests: it receives the SERP url and returns
    what the browser would — `{"results", "annotations"}` — or rows already
    paired, so the pairing, parsing and verdict logic can be exercised without
    a browser.
    """
    params = urllib.parse.urlencode(
        {"q": query, "gl": geo, "hl": language, "num": results})
    url = f"https://www.google.com/search?{params}"

    if evaluator is not None:
        raw = pair_annotations(evaluator(url))
    else:
        raw = pair_annotations(_scan_live(url, port=port, settle_seconds=settle_seconds))

    if not raw:
        raise SerpScanError(
            f"no results parsed for {query!r} — the page may not have loaded, or "
            f"Google may have served a consent or captcha page. Not recorded as "
            f"an empty SERP."
        )

    rows = []
    for position, row in enumerate(raw, start=1):
        rows.append({"position": position, **row, **parse_annotation(row.get("annotation"))})

    annotated = [r for r in rows if r["monthly_visits"] is not None]
    return {
        "query": query,
        "serp_url": url,
        "geo": geo,
        "results": rows,
        "counts": {
            "results": len(rows),
            "annotated": len(annotated),
            "unannotated": len(rows) - len(annotated),
        },
        "provenance": {
            "read_through": "user Chrome via CDP",
            "annotator": f"AITDK extension {AITDK_EXTENSION_ID}",
            "note": "Location is the user's real one, not the sandbox's. The "
                    "sandbox geo-pinned to Hong Kong despite gl=us, which is why "
                    "its own SERP reads were unreliable.",
        },
    }


def _scan_live(url: str, *, port: int, settle_seconds: float) -> dict[str, Any]:
    """Open the SERP in a BACKGROUND tab and read it.

    `/json/new` also activates the tab it opens, which yanks the focus of a
    person who is using the browser. `Target.createTarget` takes
    `background: true`, so the scan stays out of the way — a scan that
    interrupts its user cannot be run while they work, which is most of when it
    is wanted.
    """
    from websockets.sync.client import connect  # imported late: tests need no browser

    version = _http("/json/version", port)
    browser_ws = version.get("webSocketDebuggerUrl")
    if not browser_ws:
        raise SerpScanError("Chrome did not expose a browser-level debugger URL")

    def call(socket, message_id, method, params):
        socket.send(json.dumps({"id": message_id, "method": method, "params": params}))
        deadline = time.time() + 30
        while time.time() < deadline:
            message = json.loads(socket.recv(timeout=30))
            if message.get("id") != message_id:
                continue
            if "error" in message:
                raise SerpScanError(f"CDP refused {method}: {message['error']}")
            return message.get("result", {})
        raise SerpScanError(f"timed out waiting for {method}")

    with connect(browser_ws, open_timeout=15, max_size=None) as browser:
        target_id = call(browser, 1, "Target.createTarget",
                         {"url": url, "background": True})["targetId"]
        try:
            page_ws = f"ws://127.0.0.1:{port}/devtools/page/{target_id}"
            with connect(page_ws, open_timeout=15, max_size=None) as page:
                time.sleep(settle_seconds)
                result = call(page, 1, "Runtime.evaluate",
                              {"expression": _READ_RESULTS, "returnByValue": True})
            return result["result"].get("value") or {}
        finally:
            try:
                call(browser, 99, "Target.closeTarget", {"targetId": target_id})
            except SerpScanError:
                pass


def suppression(scan_result: dict[str, Any], *, old_before: int = 2015) -> dict[str, Any]:
    """Summarise who holds page one, in the terms KD cannot express.

    Two established sites with a decade of domain age suppress a newcomer more
    than a backlink score suggests, and a page one of many small purpose-built
    sites suppresses it in a way KD reads as *easy*.
    """
    rows = scan_result["results"]
    dated = [r for r in rows if r["domain_created"]]
    old = [r for r in dated if int(r["domain_created"][:4]) < old_before]
    visited = [r for r in rows if r["monthly_visits"] is not None]
    visits = sorted((r["monthly_visits"] for r in visited), reverse=True)
    return {
        "results": len(rows),
        "with_traffic_data": len(visited),
        "median_monthly_visits": visits[len(visits) // 2] if visits else None,
        "max_monthly_visits": visits[0] if visits else None,
        "domains_dated": len(dated),
        f"registered_before_{old_before}": len(old),
        "oldest_domain": min((r["domain_created"] for r in dated), default=None),
    }
