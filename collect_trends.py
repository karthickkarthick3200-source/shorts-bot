"""Weekly topic collector: writes trends_auto.txt (one headline per line).
Free: Google News RSS searches, no API key. If anything fails, the old file is kept."""
import re, sys, html, pathlib, urllib.parse
import xml.etree.ElementTree as ET
import requests

OUT = pathlib.Path("trends_auto.txt")
QUERIES = [
    "animal discovery", "wildlife new species", "space discovery", "NASA mission",
    "ocean deep sea discovery", "science breakthrough", "human body research",
    "dinosaur fossil discovery", "nature phenomenon", "archaeology discovery",
]
# keep it suitable for all ages
BLOCK = re.compile(r"\b(kill|killed|dead|death|dies|die|attack|murder|war|shoot|shot|bomb|rape|abuse|"
                   r"suicide|crash|terror|sex|porn|drug|trump|modi|election|vote|politic|army|military)\b", re.I)

def fetch(q):
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:7d") + "&hl=en-IN&gl=IN&ceid=IN:en"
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
                if 25 <= len(t) <= 110 and key not in seen and not BLOCK.search(t):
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
