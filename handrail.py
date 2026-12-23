#!/usr/bin/env python3
"""
Accessibility-tree browser translation layer (prototype).

Idea (Brandon, Dec 23 2026): instead of feeding an agent screenshots or raw
DOM, read the browser's accessibility tree -- the structured list screen
readers use: role + name + state for every meaningful element -- compress it,
give each element a stable ref, diff snapshots so the agent only sees what
changed, and act (click/fill) by ref.

Implementation: raw Chrome DevTools Protocol over websocket, headless Chrome.
No Playwright/Selenium dependency. Only third-party dep: `websockets`.
"""
import asyncio, hashlib, json, subprocess, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / ".deps"))
import websockets  # noqa: E402

def _find_chrome():
    import glob, os
    if os.environ.get("A11Y_CHROME"):
        return os.environ["A11Y_CHROME"]
    hits = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux64/chrome")))
    if hits:
        return hits[-1]
    for cand in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
    ):
        if Path(cand).exists():
            return cand
    return "chromium"  # hope it's on PATH


CHROME = _find_chrome()

# Roles an agent usually cares about. Everything else (generic, none,
# InlineTextBox, ...) is layout noise and gets dropped.
INTERESTING = {
    "link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio",
    "switch", "slider", "spinbutton", "menuitem", "menuitemcheckbox",
    "menuitemradio", "tab", "option", "heading", "img", "listitem",
    "navigation", "main", "banner", "contentinfo", "form", "dialog",
    "alert", "status", "progressbar", "table", "row", "cell", "columnheader",
    "treeitem", "article", "region",
}
ACTIONABLE = {
    "link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio",
    "switch", "slider", "spinbutton", "menuitem", "tab", "option",
}
STATE_PROPS = ("checked", "selected", "expanded", "disabled", "required",
               "readonly", "pressed", "focused", "invalid")


def _val(v):
    if isinstance(v, dict):
        return v.get("value")
    return v


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self._id = 0
        self._pending = {}
        self._events = asyncio.Queue()
        self._handlers = []
        self._reader = asyncio.create_task(self._read())

    def on_event(self, handler):
        self._handlers.append(handler)

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self._pending:
                self._pending.pop(msg["id"]).set_result(msg)
            else:
                for h in self._handlers:
                    try:
                        h(msg)
                    except Exception:
                        pass
                await self._events.put(msg)

    async def call(self, method, params=None, session=None):
        self._id += 1
        mid = self._id
        fut = asyncio.get_event_loop().create_future()
        self._pending[mid] = fut
        payload = {"id": mid, "method": method, "params": params or {}}
        if session:
            payload["sessionId"] = session
        await self.ws.send(json.dumps(payload))
        msg = await asyncio.wait_for(fut, timeout=30)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg.get("result", {})

    async def wait_event(self, method, session=None, timeout=15):
        deadline = time.time() + timeout
        stash = []
        try:
            while time.time() < deadline:
                msg = await asyncio.wait_for(self._events.get(),
                                             timeout=max(0.1, deadline - time.time()))
                if msg.get("method") == method and (session is None or msg.get("sessionId") == session):
                    return msg
                stash.append(msg)
            raise TimeoutError(method)
        finally:
            for m in stash:
                await self._events.put(m)


class A11yBrowser:
    def __init__(self, port=9333):
        self.port = port
        self.proc = None
        self.cdp = None
        self.session = None
        self._refs = {}          # ref -> backendDOMNodeId (latest snapshot)
        self._last_snapshot = None
        self._tabs = {}          # targetId -> sessionId
        self._current_target = None
        self.dialog_policy = "dismiss"  # confirm/prompt dismissed; alerts accepted
        self.last_dialog = None
        self.downloads = []      # {guid, url, filename, state}

    async def start(self):
        import os
        headless = [] if os.environ.get("A11Y_HEADED") else ["--headless=new"]
        self.proc = subprocess.Popen(
            [CHROME] + headless + ["--disable-gpu"] + (["--no-sandbox"] if os.environ.get("A11Y_NO_SANDBOX") else []) + [
             f"--remote-debugging-port={self.port}",
             "--user-data-dir=" + os.environ.get(
                 "A11Y_PROFILE",
                 str(Path.home() / ".handrail" / "agent-profile")),
             "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws_url = None
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=1) as r:
                    ws_url = json.load(r)["webSocketDebuggerUrl"]
                break
            except Exception:
                await asyncio.sleep(0.2)
        if not ws_url:
            raise RuntimeError("Chrome did not start")
        ws = await websockets.connect(ws_url, max_size=64 * 1024 * 1024)
        self.cdp = CDP(ws)
        self.cdp.on_event(self._on_event)
        # Downloads land in a known folder, tracked by event.
        import os
        dl_dir = os.environ.get(
            "A11Y_DOWNLOADS",
            str(Path.home() / "accessibility-browser-prototype" / "downloads"))
        Path(dl_dir).mkdir(parents=True, exist_ok=True)
        self.download_dir = dl_dir
        try:
            await self.cdp.call("Browser.setDownloadBehavior",
                                {"behavior": "allow", "downloadPath": dl_dir,
                                 "eventsEnabled": True})
        except Exception:
            pass
        await self._open_tab("about:blank")
        await self._close_stale_tabs()
        return self

    async def _close_stale_tabs(self):
        """Close tabs left by previous runs; save their URLs so the
        previous session can be restored if results weren't viewed."""
        import os
        if os.environ.get("A11Y_KEEP_TABS"):
            return
        tabs = await self.list_tabs()
        stale = [t for t in tabs if not t["current"] and t["url"] != "about:blank"]
        if stale:
            session_file = (Path.home() / "accessibility-browser-prototype"
                            / "previous-session.json")
            try:
                session_file.write_text(json.dumps(
                    {"saved_at": time.time(),
                     "tabs": [{"title": t["title"], "url": t["url"]}
                              for t in stale]}, indent=2))
            except Exception:
                pass
        for t in tabs:
            if not t["current"]:
                try:
                    await self.cdp.call("Target.closeTarget",
                                        {"targetId": t["target_id"]})
                except Exception:
                    pass

    async def restore_previous_session(self):
        session_file = (Path.home() / "accessibility-browser-prototype"
                        / "previous-session.json")
        if not session_file.exists():
            return []
        data = json.loads(session_file.read_text())
        opened = []
        for t in data.get("tabs", []):
            tid, _ = await self.new_tab(t["url"])
            opened.append(t["url"])
        return opened

    def _on_event(self, msg):
        method = msg.get("method", "")
        params = msg.get("params", {})
        if method == "Page.javascriptDialogOpening":
            self.last_dialog = {"type": params.get("type"),
                                "message": params.get("message"),
                                "session": msg.get("sessionId")}
            asyncio.create_task(self._handle_dialog(msg.get("sessionId"), params.get("type")))
        elif method == "Page.downloadWillBegin":
            self.downloads.append({"guid": params.get("guid"),
                                    "url": params.get("url"),
                                    "filename": params.get("suggestedFilename"),
                                    "state": "started"})
        elif method == "Page.downloadProgress":
            for d in self.downloads:
                if d["guid"] == params.get("guid"):
                    d["state"] = params.get("state")
                    d["received"] = params.get("receivedBytes")
                    d["total"] = params.get("totalBytes")

    async def _handle_dialog(self, session, dtype=None):
        try:
            await self.cdp.call("Page.handleJavaScriptDialog",
                                {"accept": dtype == "alert" or self.dialog_policy == "accept"},
                                session=session)
        except Exception:
            pass

    # ---- tabs -----------------------------------------------------------
    async def _open_tab(self, url):
        target = await self.cdp.call("Target.createTarget", {"url": url})
        tid = target["targetId"]
        attach = await self.cdp.call("Target.attachToTarget",
                                     {"targetId": tid, "flatten": True})
        session = attach["sessionId"]
        for domain in ("Page", "DOM", "Accessibility", "Runtime"):
            await self.cdp.call(f"{domain}.enable", session=session)
        self._tabs[tid] = session
        self._current_target = tid
        self.session = session
        return tid

    async def new_tab(self, url="about:blank", wait_text=None, timeout=15):
        tid = await self._open_tab(url)
        if url != "about:blank":
            return tid, await self.wait_for(wait_text=wait_text, timeout=timeout)
        return tid, None

    async def list_tabs(self):
        res = await self.cdp.call("Target.getTargets")
        tabs = []
        for t in res.get("targetInfos", []):
            if t["type"] == "page":
                tabs.append({"target_id": t["targetId"], "title": t["title"],
                             "url": t["url"],
                             "current": t["targetId"] == self._current_target})
        return tabs

    async def switch_tab(self, target_id):
        if target_id not in self._tabs:
            attach = await self.cdp.call("Target.attachToTarget",
                                         {"targetId": target_id, "flatten": True})
            self._tabs[target_id] = attach["sessionId"]
            for domain in ("Page", "DOM", "Accessibility", "Runtime"):
                await self.cdp.call(f"{domain}.enable",
                                    session=self._tabs[target_id])
        self._current_target = target_id
        self.session = self._tabs[target_id]
        await self.cdp.call("Page.bringToFront", session=self.session)
        return await self.snapshot()

    async def close_tab(self, target_id=None):
        tid = target_id or self._current_target
        await self.cdp.call("Target.closeTarget", {"targetId": tid})
        self._tabs.pop(tid, None)
        if tid == self._current_target and self._tabs:
            return await self.switch_tab(next(iter(self._tabs)))
        return None

    async def wait_download(self, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            done = [d for d in self.downloads if d["state"] == "completed"]
            if done:
                return done[-1]
            await asyncio.sleep(0.3)
        return None

    async def handoff(self):
        """Bring the current page to front and leave the window open
        for the human (result viewing, captcha solving)."""
        try:
            await self.cdp.call("Page.bringToFront", session=self.session)
        except Exception:
            pass
        return await self.url()

    async def stop(self):
        import os
        if os.environ.get("A11Y_KEEP_OPEN"):
            await self.handoff()
            return
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    async def goto(self, url, wait_text=None, timeout=15):
        """Navigate, then poll the AX tree until meaningful content appears.

        v1.1: do NOT wait for Page.loadEventFired -- Best Buy (and many
        retail sites) never fire it cleanly, which burned ~30s. Content
        in the accessibility tree is the real readiness signal.
        Returns the first snapshot that satisfied the wait.
        """
        await self.cdp.call("Page.navigate", {"url": url}, session=self.session)
        return await self.wait_for(wait_text=wait_text, timeout=timeout)

    async def wait_for(self, wait_text=None, min_elements=20, timeout=15):
        deadline = time.time() + timeout
        snap = None
        while time.time() < deadline:
            try:
                snap = await self.snapshot()
            except Exception:
                await asyncio.sleep(0.25)
                continue
            els = snap["elements"]
            matched = (any(wait_text.lower() in e["name"].lower() for e in els)
                       if wait_text else len(els) >= min_elements)
            if matched:
                # Settle: too-fast grabs miss late-rendered prices/stats.
                # Wait until element count is stable across two polls.
                last = len(els)
                for _ in range(8):
                    await asyncio.sleep(0.4)
                    snap = await self.snapshot()
                    if abs(len(snap["elements"]) - last) <= 2:
                        return snap
                    last = len(snap["elements"])
                return snap
            await asyncio.sleep(0.25)
        return snap

    # ---- snapshot -------------------------------------------------------
    async def _frame_ids(self):
        try:
            ft = await self.cdp.call("Page.getFrameTree", session=self.session)
            ids = []
            def walk(node):
                ids.append(node["frame"]["id"])
                for c in node.get("childFrames", []):
                    walk(c)
            walk(ft["frameTree"])
            return ids
        except Exception:
            return [None]

    async def snapshot(self):
        """Return list of element dicts: ref, role, name, states, value.
        Merges AX trees from all frames (iframe traversal)."""
        nodes = []
        for fi, fid in enumerate(await self._frame_ids()):
            try:
                params = {"frameId": fid} if fid else {}
                tree = await self.cdp.call("Accessibility.getFullAXTree",
                                           params, session=self.session)
                for n in tree.get("nodes", []):
                    n = dict(n)
                    n["nodeId"] = f"{fi}:{n['nodeId']}"
                    n["childIds"] = [f"{fi}:{c}" for c in n.get("childIds", [])]
                    nodes.append(n)
            except Exception:
                continue
        if not nodes:
            tree = await self.cdp.call("Accessibility.getFullAXTree", session=self.session)
            nodes = tree.get("nodes", [])
        by_id = {n["nodeId"]: n for n in nodes}

        def descendant_text(node, depth=0):
            parts = []
            for cid in node.get("childIds", []):
                child = by_id.get(cid)
                if not child:
                    continue
                if (_val(child.get("role")) == "StaticText"):
                    parts.append((_val(child.get("name")) or "").strip())
                elif depth < 3:
                    parts.append(descendant_text(child, depth + 1))
            return " ".join(p for p in parts if p)

        elements, seen = [], {}
        for node in nodes:
            role = _val(node.get("role")) or ""
            name = (_val(node.get("name")) or "").strip()
            # Price-bearing static text is task-critical (Best Buy $24.99
            # lives in StaticText, not a heading/link).
            if role == "StaticText" and any(c.isdigit() for c in name):
                role = "text"
            if role not in INTERESTING and role != "text":
                continue
            if node.get("ignored"):
                continue
            if role in ("status", "alert", "listitem", "cell", "row"):
                # Message/content is child text, not the name.
                text = descendant_text(node)
                if text:
                    name = text
            if not name and role not in ACTIONABLE:
                continue
            props = {}
            for p in node.get("properties", []):
                if p["name"] in STATE_PROPS:
                    v = _val(p.get("value"))
                    if v not in (None, False, "false"):
                        props[p["name"]] = v
            # Stable ref: hash of role+name, disambiguated by occurrence order.
            # Same page re-snapshotted -> same refs, so diffs and cached
            # action plans stay valid.
            key = f"{role}\x00{name}"
            seen[key] = seen.get(key, 0) + 1
            digest = hashlib.sha1(key.encode()).hexdigest()[:6]
            ref = f"e{digest}" if seen[key] == 1 else f"e{digest}-{seen[key]}"
            el = {"ref": ref, "role": role, "name": name[:120],
                  "states": props,
                  "value": _val(node.get("value")),
                  "backend_id": node.get("backendDOMNodeId")}
            elements.append(el)
        self._refs = {e["ref"]: e["backend_id"] for e in elements}
        snap = {"elements": elements, "taken_at": time.time()}
        return snap

    @staticmethod
    def render(snap, limit=400):
        """Compact text an agent can read in one glance.

        Priority-capped: headings/text/controls first, links last, so a
        Wikipedia-scale page cannot flood the agent with 1,800 elements.
        """
        prio = {"heading": 0, "text": 1, "button": 2, "textbox": 2,
                "searchbox": 2, "combobox": 2, "checkbox": 2, "radio": 2,
                "listitem": 3, "cell": 3, "link": 5}
        els = sorted(snap["elements"], key=lambda e: prio.get(e["role"], 4))[:limit]
        lines = []
        for e in els:
            states = " ".join(f"{k}={v}" for k, v in e["states"].items())
            val = f' value="{e["value"]}"' if e["value"] not in (None, "") else ""
            lines.append(f'[{e["ref"]}] {e["role"]} "{e["name"]}"'
                         + (f" ({states})" if states else "") + val)
        return "\n".join(lines)

    @staticmethod
    def _line(e):
        states = " ".join(f"{k}={v}" for k, v in e["states"].items())
        val = f' value="{e["value"]}"' if e["value"] not in (None, "") else ""
        return (f'[{e["ref"]}] {e["role"]} "{e["name"]}"'
                + (f" ({states})" if states else "") + val)

    async def observe(self, full=False):
        """Agent-facing view: full snapshot first time, diff after.
        Returns (snap, text). Diff lines prefixed + added, - removed,
        ~ changed. This is the token saver for multi-step tasks."""
        prev = self._last_snapshot
        snap = await self.snapshot()
        self._last_snapshot = snap
        if full or prev is None:
            return snap, self.render(snap)
        d = self.diff(prev, snap)
        lines = []
        for e in d["added"]:
            lines.append("+ " + self._line(e))
        for e in d["removed"]:
            lines.append("- " + self._line(e))
        for o, n in d["changed"]:
            lines.append("~ " + self._line(n))
        if not lines:
            lines.append("(no change)")
        diff_text = "\n".join(lines[:400])
        full_text = self.render(snap)
        # Navigation diffs (added+removed) can exceed a full snapshot.
        if len(diff_text) > len(full_text):
            return snap, full_text
        return snap, diff_text

    @staticmethod
    def diff(old, new):
        """What changed between two snapshots, by stable ref."""
        o = {e["ref"]: e for e in old["elements"]}
        n = {e["ref"]: e for e in new["elements"]}
        added = [n[r] for r in n.keys() - o.keys()]
        removed = [o[r] for r in o.keys() - n.keys()]
        changed = []
        for r in o.keys() & n.keys():
            if o[r]["states"] != n[r]["states"] or o[r]["value"] != n[r]["value"]:
                changed.append((o[r], n[r]))
        return {"added": added, "removed": removed, "changed": changed}

    # ---- actions --------------------------------------------------------
    async def _object_id(self, ref):
        backend_id = self._refs.get(ref)
        if backend_id is None:
            raise KeyError(f"unknown ref {ref} (snapshot first)")
        res = await self.cdp.call("DOM.resolveNode", {"backendNodeId": backend_id},
                                  session=self.session)
        return res["object"]["objectId"]

    async def _call_on(self, ref, fn, args=None):
        oid = await self._object_id(ref)
        return await self.cdp.call(
            "Runtime.callFunctionOn",
            {"objectId": oid, "functionDeclaration": fn,
             "arguments": [{"value": a} for a in (args or [])],
             "returnByValue": True},
            session=self.session)

    async def href(self, ref):
        res = await self._call_on(
            ref, "function(){return this.href || this.closest('a')?.href || null;}")
        return res.get("result", {}).get("value")

    async def click(self, ref):
        """Trusted CDP mouse events at element center; JS click fallback."""
        try:
            await self._call_on(ref, "function(){this.scrollIntoView({block:'center'});}")
            await asyncio.sleep(0.15)
            backend_id = self._refs.get(ref)
            box = await self.cdp.call("DOM.getBoxModel",
                                      {"backendNodeId": backend_id},
                                      session=self.session)
            quad = box["model"]["content"]
            x = (quad[0] + quad[2] + quad[4] + quad[6]) / 4
            y = (quad[1] + quad[3] + quad[5] + quad[7]) / 4
            for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
                await self.cdp.call("Input.dispatchMouseEvent",
                                    {"type": typ, "x": x, "y": y,
                                     "button": "left", "clickCount": 1},
                                    session=self.session)
        except Exception:
            await self._call_on(ref, "function(){this.scrollIntoView({block:'center'}); this.click();}")
        await asyncio.sleep(0.4)

    async def fill(self, ref, text):
        await self._call_on(ref, "function(){this.scrollIntoView({block:'center'}); this.focus(); this.select && this.select();}")
        for ch in text:
            await self.cdp.call("Input.dispatchKeyEvent",
                                {"type": "char", "text": ch}, session=self.session)
        await asyncio.sleep(0.2)

    async def url(self):
        res = await self.cdp.call(
            "Runtime.evaluate",
            {"expression": "location.href", "returnByValue": True},
            session=self.session)
        return res["result"].get("value")

    def find(self, snap, role=None, name_contains=None):
        for e in snap["elements"]:
            if role and e["role"] != role:
                continue
            if name_contains and name_contains.lower() not in e["name"].lower():
                continue
            return e
        return None

    async def dom_lines(self, keywords, limit=20):
        """Hybrid fallback: targeted DOM innerText lines.

        For content the AX tree excludes (e.g. Yahoo's aria-hidden live
        price). Accessibility first, DOM second, OCR/vision last.
        """
        import json as _json
        expr = ("(() => { const kw = %s; const lines = document.body.innerText"
                ".split('\\n').map(s => s.trim()).filter(Boolean);"
                " const out = [];"
                " lines.forEach((s, i) => { if (kw.some(k => s.toLowerCase().includes(k)))"
                " { out.push(s); if (lines[i+1]) out.push(lines[i+1]); } });"
                " return out.slice(0, %d).join('\\n'); })()") % (_json.dumps([k.lower() for k in keywords]), limit)
        res = await self.cdp.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True},
            session=self.session)
        return res["result"].get("value") or ""

    async def extract(self, keywords):
        """AX snapshot text, with automatic DOM fallback when the tree
        is sparse or missing the answer (Expedia: 6 AX elements, prices
        only in DOM). General rule for virtualized/aria-hidden sites."""
        snap = await self.snapshot()
        txt = self.render(snap)
        sparse = len(snap["elements"]) < 20
        missing = not any(k.lower() in txt.lower() for k in keywords)
        if sparse or missing:
            dom = await self.dom_lines(keywords, limit=30)
            if dom:
                txt += "\n-- DOM fallback --\n" + dom
        return snap, txt

    # ---- benchmark helpers ----------------------------------------------
    async def dom_html_bytes(self):
        res = await self.cdp.call(
            "Runtime.evaluate",
            {"expression": "document.documentElement.outerHTML.length",
             "returnByValue": True}, session=self.session)
        return res["result"]["value"]

    async def screenshot_bytes(self):
        res = await self.cdp.call("Page.captureScreenshot", {"format": "png"},
                                  session=self.session)
        return len(res["data"]) * 3 // 4  # base64 -> bytes approx
