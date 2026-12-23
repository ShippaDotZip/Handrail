# Handrail

![Handrail vs Playwright MCP](handrail.png)

Handrail is a tool — a small program that sits between an AI agent and a web browser.

A normal browser shows a page as pixels for human eyes. An AI can't really "see"
that, so most tools either send screenshots (slow, expensive) or dump the page's
raw code at it (huge, confusing).

Handrail instead reads the page the way a screen reader does for a blind user —
buttons, links, text fields, headings, each with a short ID tag — and hands the AI
that clean list. The AI says "click tag e123" or "type in that box," and Handrail
does it in a real Chrome window, with real mouse and keyboard events.

- **Faster and cheaper** — 66% fewer tokens (2,715 vs 7,955 measured via Ollama
  `prompt_eval_count`, same prompt, same page), tasks in seconds
- **Works on real sites** — persistent profile so bot walls don't trigger,
  DOM fallback for sites that hide data from the accessibility tree
- **Human stays in control** — captcha/login pops the window to front,
  you solve it, the AI resumes
- **Light** — one Python file + Chrome, no framework, no Node, no MCP server
- **Verified answers** — prices in agent answers are checked against the page

It's not a browser you open, and not an app you use directly. It's the rail an AI
holds onto while it browses for you.

> MCP is a transport, not a destination. Handrail is the browser layer agents
> actually want — compact, verified, human-in-the-loop — better than Playwright
> for normal browsing, whatever protocol carries it.
> If an 8B local model can drive it, your frontier model will fly.

## Measured results (Dec 23, 2026, real sites)

|  | Handrail | Playwright MCP / regular |
|---|---|---|
| Best Buy task | 3.3s | ~60s regular browser |
| Easy 5 sites | 3.9s total | minutes, one by one |
| 20-site gauntlet | 17/20 work | bot walls on fresh profile |
| Page snapshot | 7.5 KB | 29.9 KB |
| Prompt tokens (Ollama) | 2,715 | 7,955 |
| No-change update | 11 bytes | full snapshot again |
| Hermes3:8b task | Done, $24.99 correct | Failed twice |

Full comparison: [handrail.pdf](handrail.pdf)

## Quick start

```bash
pip install websockets
A11Y_HEADED=1 python agent_loop.py "Find the price of the Insignia powered USB hub" "https://www.bestbuy.com/site/searchpage.jsp?st=powered+usb+hub"
```

Requires Chrome and a local Ollama model (`hermes3:8b` default) for the agent loop.
The core `handrail.py` works with any model or driver code.

## How it works

- Chrome DevTools Protocol, raw — no Playwright, no Selenium
- `Accessibility.getFullAXTree` merged across iframes, filtered to meaningful
  roles, stable hash refs, priority-capped rendering
- Snapshot diffs: only changes are sent, and only when smaller than full
- Trusted input: real CDP mouse/keyboard events (`isTrusted=True`)
- Tabs, dialogs (confirm dismissed by default), downloads tracked
- Sparse-tree DOM fallback for virtualized/aria-hidden sites (Expedia, finance)
- Agent loop action allowlist: `goto / click / fill / answer / handoff`.
  Page text is untrusted and cannot expand the allowlist.

## Honest limits

- Reddit/Stack Overflow are captcha-walled — human handoff by design
- Canvas chart data is invisible (no pixels, no OCR yet)
- Small-model consistency is the frontier: Hermes3:8b went 2 clean wins,
  1 correct handoff, 5 misses on an 8-task gauntlet. The tool surface works;
  guardrails (answer verification, relevance ranking) are how it improves.

## Disclosure

Yes, coded with AI. The problem, approach, testing, and product decisions are
mine, and I can explain this tool end to end. Chain of custody matters.

## License

MIT — see [LICENSE](LICENSE).
