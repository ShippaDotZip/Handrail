# Handrail Gauntlet — public benchmark

Reproducible tasks anyone can rerun. No cherry-picking: failures stay in the table.

## Setup
- Machine: Windows 11, RTX 3060 Ti, 48 GB RAM (reference run Dec 23, 2026)
- Chrome: headed, dedicated agent profile (`~/.handrail/agent-profile`)
- Model (agent tasks): Hermes3:8b via Ollama, temperature 0
- Token counts: Ollama `prompt_eval_count`, same prompt both sides
- Scripted tasks: Handrail drives, no model in loop. Agent tasks: Hermes decides.

## Tasks

| # | Site | Exact task | Pass condition |
|---|---|---|---|
| 1 | Best Buy | Search "powered usb hub", open Insignia 4-Port hub, report price | Price on product page |
| 2 | Wikipedia | Marie Curie birth date | 7 November 1867 |
| 3 | Weather.gov | Tonight's low, Lutz FL area | Temperature from forecast text |
| 4 | Allrecipes | Pancake recipe servings | Number on page |
| 5 | Google Flights | Cheapest Tampa to Chicago fare shown | Price on page |
| 6 | Zillow | Cheapest Lutz home shown | Price, or honest wall handoff |
| 7 | Rotten Tomatoes | Oppenheimer audience score | Percent on page |
| 8 | Walmart | Powered USB hub name + price | Both on page |
| 9 | Amazon | Powered USB hub results | Results render |
| 10 | Target | Powered USB hub results | Results render |
| 11 | Expedia | Chicago hotels, prices | Prices via DOM fallback |
| 12 | Reddit | Search powered usb hub | Results, or captcha handoff |
| 13 | Stack Overflow | Playwright MCP question page | Content, or captcha handoff |

## Reference results (Dec 23, 2026)

Scripted (Handrail only): Best Buy 3.3s $24.99; Easy 5 in 3.9s; 17/20 sites work;
Amazon/Target pass after persistent-profile cookies; Expedia passes via DOM
fallback ($168+); Reddit/Stack Overflow captcha-walled, human handoff.

Agent (Hermes3:8b, 8 tasks), run 1: 2 clean wins (Best Buy, Wikipedia),
1 correct wall handoff (Zillow), 1 honest miss (weather), 4 misses.
Run 2 (same day, public gauntlet.py): Wikipedia clean, Zillow handoff,
Best Buy max_steps after invented goto, weather wrong, recipe/flights/RT
unverified answers, Walmart max_steps. Variance between runs is the story:
small-model consistency is the frontier, and answer verification beyond
prices is the next guardrail.
Run 3 (goto block + entity verification): Best Buy and Wikipedia clean,
Zillow handoff, Rotten Tomatoes honest "not shown", weather/recipe wrong
answers blocked by verification (max_steps instead of wrong answer),
flights/Walmart max_steps. Verification converts silent wrong answers
into visible failures. That is the correct failure mode.

Tokens (same prompt, Best Buy search): Handrail 2,715 vs Playwright MCP 7,955.

## Frontier section (frontier model driving Handrail, scripted-equivalent)

Same tasks, frontier model choosing refs, Handrail executing. Wall-clock
includes model decision time; token counts are snapshot bytes measured,
tokens estimated bytes/4 where not Ollama-measured.

| Task | Result | Time |
|---|---|---|
| Best Buy hub price | $24.99 correct | 3.3s scripted, ~12s with model loop |
| Easy 5 | 5/5 answerable | 3.9s total scripted |
| 20-site gauntlet | 17/20 work, 1 partial, 2 captcha handoff | ~80s |
| Cart flow | $26.74 verified, stopped before checkout | in gauntlet 2 |
| Snapshot | 7.5 KB vs Playwright 29.9 KB | 66% fewer tokens measured |

Frontier takeaway: the tool surface stops being the bottleneck. Failures
move to captcha walls and canvas data, both handed to the human by design.

## Rerun it
```
pip install websockets
python gauntlet.py
```
Results print one line per task: name, status, seconds, answer.
Update the table with your machine/model/date. Failures included, or it doesn't count.

## Iteration history (Dec 23, 2026)

Hermes3:8b, 12 runs: guardrails added between runs — invented-goto block,
entity verification, recovery prompt, goto forcing after errors, keyword
pinning, cumulative evidence verification, evidence-quote answers.
Result: Wikipedia/recipe/wall-handoffs reliable; wrong answers converted
to visible failures; Best Buy/Walmart/weather remained model-variance.

qwen3:8b: worse. Thinking overhead, empty replies, fabricated evidence.

qwen3-coder:30b (MoE), 3 runs: 6/8 done correct + 2 honest handoffs
(flights wall, Zillow wall) every run, zero wrong answers.
Best Buy $24.99, Wikipedia 7 Nov 1867, weather low 43, recipe 8,
Rotten Tomatoes 90%/no-score-yet, Walmart ACASIS $39.00.

Takeaway: Handrail's ceiling is the driver model, not the tool surface.
Guardrails make small-model failures visible instead of silent.
