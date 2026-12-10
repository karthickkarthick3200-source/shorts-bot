import json, os, sys, time, requests

tok = os.environ.get("IG_ACCESS_TOKEN"); uid = os.environ.get("IG_USER_ID")
if not tok or not uid:
    print("Instagram not configured, skipping."); sys.exit(0)
meta = json.load(open("out/meta.json"))
G = "https://graph.facebook.com/v25.0"


def wait_ready(cid, what):
    for _ in range(60):
        s = requests.get(f"{G}/{cid}", params={"fields": "status_code", "access_token": tok}, timeout=30).json()
        if s.get("status_code") == "FINISHED":
            return
        if s.get("status_code") == "ERROR":
            raise RuntimeError(f"IG {what} processing error: {s}")
        time.sleep(10)
    raise RuntimeError(f"IG {what} processing timed out")


# ---- 1. The Reel (also shown in the feed grid) ----
data = {"media_type": "REELS", "video_url": os.environ["VIDEO_URL"],
        "caption": meta["caption"], "share_to_feed": "true", "access_token": tok}
if os.environ.get("COVER_URL"):   # cover = the animal picture (JPEG)
    data["cover_url"] = os.environ["COVER_URL"]
AI_LABEL = os.environ.get("AI_LABEL", "true").lower() != "false"
if AI_LABEL:
    data["is_ai_generated"] = "true"    # Instagram "AI info" label, set at publish time
r = requests.post(f"{G}/{uid}/media", data=data, timeout=60)
if not r.ok and "is_ai_generated" in data:
    print("Instagram rejected the AI label parameter, retrying without it:", r.text[:200])
    data.pop("is_ai_generated"); AI_LABEL = False
    r = requests.post(f"{G}/{uid}/media", data=data, timeout=60)
if not r.ok: raise SystemExit(r.text)
cid = r.json()["id"]
try:
    wait_ready(cid, "reel")
except RuntimeError as e:
    raise SystemExit(str(e))
p = requests.post(f"{G}/{uid}/media_publish", data={"creation_id": cid, "access_token": tok}, timeout=60)
if not p.ok: raise SystemExit(p.text)
print("Instagram Reel published:", p.json())

# ---- 2. The same video as a Story. A failure here never fails the run: the Reel is already live. ----
try:
    sdata = {"media_type": "STORIES", "video_url": os.environ["VIDEO_URL"], "access_token": tok}
    if AI_LABEL:
        sdata["is_ai_generated"] = "true"
    sr = requests.post(f"{G}/{uid}/media", data=sdata, timeout=60)
    if not sr.ok:
        raise RuntimeError(sr.text)
    sid = sr.json()["id"]
    wait_ready(sid, "story")
    sp = requests.post(f"{G}/{uid}/media_publish", data={"creation_id": sid, "access_token": tok}, timeout=60)
    if not sp.ok:
        raise RuntimeError(sp.text)
    print("Instagram Story published:", sp.json())
except Exception as e:
    print("Instagram Story skipped:", e)
