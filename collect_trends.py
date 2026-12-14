"""Weekly topic collector: writes trends_auto.txt (one headline per line).
Free: Google News RSS searches, no API key. If anything fails, the old file is kept."""
import os, re, sys, html, pathlib, urllib.parse
import xml.etree.ElementTree as ET
import requests

OUT = pathlib.Path("trends_auto.txt")
QUERIES = [
    "new species discovered", "animal behaviour discovery", "wildlife rare animal", "space discovery planet",
    "NASA telescope discovery", "deep sea creature discovery", "human body science discovery",
    "dinosaur fossil discovery", "natural phenomenon explained", "ancient discovery archaeology",
    "meteor shower tonight", "astronomy this week sky", "India wildlife animal news",
]
# keep it suitable for all ages
BLOCK = re.compile(r"\b(kill|killed|dead|death|dies|die|attack|murder|war|shoot|shot|bomb|rape|abuse|"
                   r"suicide|crash|terror|sex|porn|drug|trump|modi|election|vote|politic|army|military|"
                   r"smuggl\w*|arrest\w*|police|crime|jail|seiz\w*|illegal|lawsuit|"
                   r"earthquake\w*|wildfire\w*|storm\w*|flood\w*|"
                   r"AI|OpenAI|DeepMind|chip|chips|semiconductor|lithography|startup|stock|"
                   r"festival|celebrat\w*|webinar|podcast|exclusive|integrity|policy|funding|tax|IRS|dispute|settle\w*|court|bank|loan|price|sale|deal|religio\w*|critic\w*|diamond|gas|oil|"
                   r"expedition \d+|crew|participate)\b", re.I)
# a headline must mention at least one niche word (animals, space, nature, science, body, ancient history)
NICHE = re.compile(r"(species|animal|dinosaur|fossil|planet|space|telescope|galaxy|star|moon|sun|solar|comet|asteroid|meteor|eclipse|"
                   r"cyclone|volcano|ocean|sea|whale|shark|dolphin|bird|snake|insect|mayfly|scorpion|gecko|elephant|tiger|monkey|lion|wildlife|"
                   r"creature|brain|body|gut|bacteria|cell|blood|dna|ancient|archaeolog\w*|roman|nubian|climate|el ni|gravity|nasa|mercury|"
                   r"jupiter|mars|venus|saturn|universe|evolution|nature)", re.I)
# old years such as "Top 10 Discoveries of 2006" make poor topics
OLD_YEAR = re.compile(r"\b20(0\d|1\d|2[0-4])\b")
# category pages such as "Atlantic Ocean - Fisheries, Marine Life, Conservation" are not stories
CATEGORY = re.compile(r"^[^:]{3,40} - [^,]+,[^,]+")

def fetch(q):
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + f" when:{os.environ.get('TREND_DAYS', '7')}d") + "&hl=en-IN&gl=IN&ceid=IN:en"
    r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    root = ET.fromstring(r.content)
    return [html.unescape(i.findtext("title") or "") for i in root.iter("item")]

def clean(t):
    t = re.sub(r"\s+-\s+[^-]{2,40}$", "", t.strip())      # drop the " - Source name" tail
    return re.sub(r"\s+", " ", t)

def main():
    seen, lines = set(), []
    for q in QUERIES:
        try:
            for t in fetch(q)[:6]:
                t = clean(t)
                key = t.lower()
                if 25 <= len(t) <= 110 and key not in seen and not BLOCK.search(t) and NICHE.search(t) and not OLD_YEAR.search(t) and not CATEGORY.search(t):
                    seen.add(key); lines.append(t)
        except Exception as e:
            print(f"query '{q}' failed: {e}")
    if len(lines) < 8:
        print("Too few topics found, keeping the old trends_auto.txt")
        return 0
    OUT.write_text("# auto-collected weekly, headlines only\n" + "\n".join(lines[:60]) + "\n", encoding="utf-8")
    print(f"Wrote {min(len(lines), 60)} topics")
    return 0

if __name__ == "__main__":
    sys.exit(main())
