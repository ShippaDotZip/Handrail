"""Model-in-the-loop runner: local model drives the accessibility browser.

Security shape (audit Dec 23 2026):
- Action allowlist only: goto / click / fill / answer / handoff.
  No eval, no shell, no arbitrary JS from model output.
- Refs validated against the latest snapshot before acting.
- Page text is untrusted; it can inform, never expand the allowlist.
- Captcha/login wall -> handoff: window to front, human solves, resume.
"""
import asyncio, json, os, re, sys, time, urllib.request
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ.setdefault("A11Y_HEADED", "1")
from handrail import A11yBrowser

ALLOWED = {"goto", "click", "fill", "answer", "handoff"}

def ask(model, prompt):
    data = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"temperature": 0, "num_ctx": 8192,
                                   "num_predict": 200}}).encode()
    req = urllib.request.Request("http://127.0.0.1:11434/api/generate",
                                 data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["response"]

def parse_action(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return None
    if obj.get("action") not in ALLOWED:
        return None
    return obj

async def run_task(task, start_url, model="hermes3:8b", max_steps=8):
    b = A11yBrowser(); await b.start()
    history = []
    try:
        await b.goto(start_url, timeout=20)
        for step in range(max_steps):
            snap, view = await b.observe(full=(step == 0))
            # Relevance-rank: task words and prices first, so truncation
            # keeps the lines a small model actually needs.
            task_words = [w for w in re.findall(r"[a-z0-9]+", task.lower())
                          if len(w) > 3]
            lines = view.splitlines()
            lines.sort(key=lambda l: -sum(
                w in l.lower() for w in task_words) - (2 if "$" in l else 0))
            view = "\n".join(lines)
            url = await b.url()
            # Captcha / login wall detection -> human handoff.
            if len(snap["elements"]) < 15 and step > 0:
                print(f"step{step} WALL elements={len(snap['elements'])} url={url}")
                await b.handoff()
                return {"status": "handoff", "reason": "wall", "url": url,
                        "history": history}
            prompt = (
                "You are a browser agent. Reply with ONE JSON object only.\n"
                'Actions: {"action":"goto","url":"https://..."}\n'
                '{"action":"click","ref":"e123abc"}\n'
                '{"action":"fill","ref":"e123abc","text":"..."}\n'
                '{"action":"answer","text":"final answer"}\n'
                '{"action":"handoff","text":"why a human is needed"}\n'
                "RULES: Never invent a URL. To open a product/result, click its ref. "
                "Use goto only for a search URL on the current site. "
                "If the page already shows the answer, use answer.\n"
                f"Task: {task}\nCurrent URL: {url}\n"
                f"History: {json.dumps(history[-4:])}\n"
                f"Page:\n{view[:3500]}\nJSON:")
            t = time.time()
            reply = ask(model, prompt)
            act = parse_action(reply)
            print(f"step{step} model_s={round(time.time()-t,2)} reply={reply.strip()[:160]}",
                  flush=True)
            if act is None:
                history.append({"step": step, "error": "unparseable"})
                continue
            # Loop detection: same action twice -> nudge via history.
            if history and {k: v for k, v in history[-1].items() if k != "step"} == act:
                history.append({"step": step, "error": "repeated action, try click ref or answer"})
                continue
            history.append({"step": step, **act})
            if act["action"] == "answer":
                # Verify: prices, percents, and numbers in the answer must
                # appear on the page. Unverified entities get sent back.
                text = act.get("text", "")
                prices = re.findall(r"\$[\d,]+(?:\.\d{2})?", text)
                percents = re.findall(r"\d+(?:\.\d+)?%", text)
                numbers = re.findall(r"\b\d{2,}(?:\.\d+)?\b", text)
                bad = [p for p in prices + percents if p not in view]
                if bad:
                    history.append({"step": step,
                                    "error": f"{bad} not on page, look again or click a ref"})
                    continue
                if numbers and not any(n in view for n in numbers):
                    history.append({"step": step,
                                    "error": f"numbers {numbers} not on page, look again"})
                    continue
                return {"status": "done", "answer": act.get("text"),
                        "history": history}
            if act["action"] == "handoff":
                await b.handoff()
                return {"status": "handoff", "reason": act.get("text"),
                        "url": url, "history": history}
            if act["action"] == "goto":
                target = act.get("url", "")
                if not target.startswith("https://"):
                    history.append({"step": step, "error": "goto not https"})
                    continue
                # Block invented URLs: goto only to the start/current path
                # (search refinement) or a URL visible on the page.
                from urllib.parse import urlparse
                tp, cp, sp = urlparse(target), urlparse(url), urlparse(start_url)
                allowed = (tp.netloc == cp.netloc and tp.path in (cp.path, sp.path)) \
                    or target in view
                if not allowed:
                    history.append({"step": step,
                                    "error": "goto blocked: invented URL, click a ref instead"})
                    continue
                await b.goto(target, timeout=20)
            elif act["action"] in ("click", "fill"):
                ref = act.get("ref", "")
                if ref not in b._refs:
                    history.append({"step": step, "error": f"bad ref {ref}"})
                    continue
                if act["action"] == "click":
                    href = await b.href(ref)
                    if href and href.startswith("https://"):
                        await b.goto(href, timeout=20)
                    else:
                        await b.click(ref)
                        await asyncio.sleep(1)
                else:
                    await b.fill(ref, str(act.get("text", ""))[:200])
        return {"status": "max_steps", "history": history}
    finally:
        if os.environ.get("A11Y_KEEP_OPEN"):
            await b.handoff()
        await b.stop()

if __name__ == "__main__":
    task = sys.argv[1]
    start = sys.argv[2]
    model = sys.argv[3] if len(sys.argv) > 3 else "hermes3:8b"
    t = time.time()
    result = asyncio.run(run_task(task, start, model))
    print("RESULT", json.dumps(result)[:1000])
    print("total_s", round(time.time() - t, 2))
