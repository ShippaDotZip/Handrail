"""Handrail Gauntlet: reproducible public benchmark. See GAUNTLET.md."""
import asyncio, os, sys, time
os.environ.setdefault("A11Y_HEADED", "1")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from agent_loop import run_task

TASKS = [
    ("bestbuy-price",
     "Find the price of the Insignia 4-Port USB 3.0 Powered Hub. Open its product page by clicking its ref, then answer with name and price.",
     "https://www.bestbuy.com/site/searchpage.jsp?st=powered+usb+hub"),
    ("wiki-fact", "When was Marie Curie born? Answer with the date.",
     "https://en.wikipedia.org/wiki/Marie_Curie"),
    ("weather", "What is tonight's forecast low temperature? Answer with the temperature.",
     "https://forecast.weather.gov/MapClick.php?lat=28.151&lon=-82.461"),
    ("recipe", "How many servings does this pancake recipe yield? Answer with the number.",
     "https://www.allrecipes.com/recipe/21014/good-old-fashioned-pancakes/"),
    ("flights", "What is the cheapest flight price shown from Tampa to Chicago? Answer with the price.",
     "https://www.google.com/travel/flights?q=flights+from+Tampa+to+Chicago"),
    ("zillow", "What is the cheapest home price shown in Lutz? Answer with the price.",
     "https://www.zillow.com/lutz-fl/"),
    ("rotten-tomatoes", "What is the Rotten Tomatoes audience score for Oppenheimer? Answer with the percent.",
     "https://www.rottentomatoes.com/m/oppenheimer"),
    ("walmart-hub", "Find a powered USB hub and its price. Answer with name and price.",
     "https://www.walmart.com/search?q=powered+usb+hub"),
]

async def main():
    for name, task, url in TASKS:
        t = time.time()
        try:
            r = await run_task(task, url, model=os.environ.get("GAUNTLET_MODEL","hermes3:8b"), max_steps=10)
            print(f"GAUNTLET {name} {r['status']} {round(time.time()-t,1)}s "
                  f"answer={r.get('answer')} reason={r.get('reason')}", flush=True)
        except Exception as e:
            print(f"GAUNTLET {name} ERROR {round(time.time()-t,1)}s {e}", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
