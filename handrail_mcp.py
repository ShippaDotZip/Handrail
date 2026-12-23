"""Handrail MCP server: expose the accessibility browser as MCP tools.

Stdio JSON-RPC, no SDK dependency. Tools: goto, observe, click, fill,
extract, handoff. Register in any MCP client:
  {"mcpServers": {"handrail": {"command": "python", "args": ["handrail_mcp.py"]}}}
"""
import asyncio, json, os, sys
os.environ.setdefault("A11Y_HEADED", "1")
from handrail import A11yBrowser

TOOLS = [
    {"name": "goto", "description": "Navigate to a URL, return page snapshot",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}}, "required": ["url"]}},
    {"name": "observe", "description": "Snapshot current page (diff after first)",
     "inputSchema": {"type": "object", "properties": {
         "full": {"type": "boolean"}}}},
    {"name": "click", "description": "Click element by ref from snapshot",
     "inputSchema": {"type": "object", "properties": {
         "ref": {"type": "string"}}, "required": ["ref"]}},
    {"name": "fill", "description": "Type text into element by ref",
     "inputSchema": {"type": "object", "properties": {
         "ref": {"type": "string"}, "text": {"type": "string"}},
         "required": ["ref", "text"]}},
    {"name": "extract", "description": "Extract page text matching keywords",
     "inputSchema": {"type": "object", "properties": {
         "keywords": {"type": "array", "items": {"type": "string"}}},
         "required": ["keywords"]}},
    {"name": "handoff", "description": "Bring browser window to front for human (captcha/login)",
     "inputSchema": {"type": "object", "properties": {}}},
]

def shape(view):
    lines = view.splitlines()
    pin = ("serving","yield","tonight","low","audience","cheapest",
           "born","price","total","$")
    pinned = [l for l in lines if any(w in l.lower() for w in pin)][:30]
    rest = [l for l in lines if l not in pinned]
    return "\n".join(pinned + rest)[:6000]

class Server:
    def __init__(self):
        self.browser = None

    async def ensure(self):
        if self.browser is None:
            self.browser = A11yBrowser()
            await self.browser.start()
        return self.browser

    async def call(self, name, args):
        b = await self.ensure()
        if name == "goto":
            await b.goto(args["url"], timeout=20)
            _, view = await b.observe(full=True)
            return shape(view)
        if name == "observe":
            _, view = await b.observe(full=bool(args.get("full")))
            return shape(view)
        if name == "click":
            ref = args["ref"]
            href = await b.href(ref)
            if href and href.startswith("https://"):
                await b.goto(href, timeout=20)
            else:
                await b.click(ref)
                await asyncio.sleep(1)
            _, view = await b.observe()
            return shape(view)
        if name == "fill":
            await b.fill(args["ref"], str(args["text"])[:500])
            _, view = await b.observe()
            return shape(view)
        if name == "extract":
            return await b.extract(args["keywords"])
        if name == "handoff":
            return f"Window to front: {await b.handoff()}"
        raise ValueError(f"unknown tool {name}")

async def main():
    server = Server()
    loop = asyncio.get_event_loop()
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        try:
            req = json.loads(line)
        except Exception:
            continue
        method, rid = req.get("method"), req.get("id")
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05",
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "handrail", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = req.get("params", {})
            try:
                text = await server.call(params["name"], params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": text[:12000]}]}
            except Exception as e:
                result = {"content": [{"type": "text", "text": f"error: {e}"}],
                          "isError": True}
        elif method and method.startswith("notifications/"):
            continue
        else:
            result = {}
        if rid is not None:
            sys.stdout.write(json.dumps(
                {"jsonrpc": "2.0", "id": rid, "result": result}) + "\n")
            sys.stdout.flush()

if __name__ == "__main__":
    asyncio.run(main())
