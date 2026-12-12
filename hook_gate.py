"""hook_gate.py - write many hooks, keep only the best ones that score HOOK_MIN+ AND pass a fact check.

Flow for one run of generate.py:
  1. ask Gemini for `per_round` candidate hooks (ONE call)
  2. score each with a local rule-based scorer (free, instant; same five properties as hookscore.py)
  3. drop repeats of earlier titles, keep hooks scoring >= min_score
  4. ask Gemini to fact-check the survivors (ONE call); drop any claim that is false or invented
  5. return the best survivor. If none: try another round (up to `rounds`). If still none: return None
     and the caller skips the run instead of posting a weak video.

The scorer is a rough heuristic. It rewards 'you', a real number, stake words and curiosity words.
It can NOT tell a good fact from a bad one, which is why step 4 exists. High score is not a promise.
"""
import json, os, random, re, time
import requests

# ---------------- scorer (adapted from the yt-script skill's hookscore.py) ----------------
FILLER = {"basically","actually","literally","just","really","very","so","kind","sort","like",
          "guys","hey","welcome","today","video","subscribe","channel"}
VAGUE = {"amazing","incredible","insane","crazy","huge","massive","game","changer","secret",
         "powerful","ultimate","best","revolutionary","mind","blowing","unbelievable"}
CONCRETE = re.compile(r"\b(\d[\d,.]*\s?(%|k|m|x|s|m|h)?|\$\d|\d+\s?(second|minute|hour|day|week|month|year)s?)\b", re.I)
YOU = re.compile(r"\b(you|your|you're|youre|yourself)\b", re.I)
STAKE = re.compile(r"\b(lose|lost|wasting|waste|quit|fail|broke|cost|risk|before|stop|never|die|dying|dead)\b", re.I)
CURIOSITY = re.compile(r"\b(why|how|what|which|until|before|but|nobody|almost|except|reason|actually)\b", re.I)


def _words(t): return re.findall(r"[a-z0-9'%$.]+", t.lower())


def _specificity(t):
    w = _words(t)
    if not w: return 0
    nums = len(CONCRETE.findall(t))
    s = 34 + nums * 22 - sum(x in VAGUE for x in w) * 16 - sum(x in FILLER for x in w) * 5
    s += min(18, 6 * sum(1 for x in t.split()[1:] if x[:1].isupper()))
    return max(0, min(100, s))


def _address(t):
    first = 30 if YOU.search(" ".join(t.split()[:6])) else 0
    return max(0, min(100, 26 + len(YOU.findall(t)) * 20 + first))


def _stakes(t):
    return max(0, min(100, 22 + len(STAKE.findall(t)) * 26 + (14 if CONCRETE.search(t) else 0)))


def _curiosity(t):
    q = 18 if t.strip().endswith("?") else 0
    closed = -18 if re.search(r"\b(because|so that|which means)\b", t, re.I) else 0
    return max(0, min(100, 24 + len(CURIOSITY.findall(t)) * 17 + q + closed))


def _brevity(t):
    n = len(_words(t))
    if n == 0: return 0
    if 9 <= n <= 24: return 100
    return max(30, 100 - (9 - n) * 11) if n < 9 else max(10, 100 - (n - 24) * 7)


def score(t):
    parts = [_specificity(t), _address(t), _stakes(t), _curiosity(t), _brevity(t)]
    return round(0.6 * (sum(parts) / 5) + 0.4 * min(parts))


# ---------------- Gemini helper ----------------
def ask_gemini(prompt, models, tries=3):
    key = os.environ["GEMINI_API_KEY"]
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 1.0}}
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        for a in range(tries):
            try:
                r = requests.post(url, json=body, timeout=60)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise RuntimeError(f"HTTP {r.status_code}")
                r.raise_for_status()
                return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            except Exception as e:
                w = 4 * (2 ** a) + random.uniform(0, 2)
                print(f"hook_gate: {model} attempt {a + 1} failed ({e}); waiting {w:.0f}s")
                time.sleep(w)
    return None


# ---------------- helpers ----------------
def _as_list(data, key):
    """Gemini sometimes answers with a bare list, sometimes {"items": [...]}, sometimes another key."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        v = data.get(key)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
        for v in data.values():
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def _stem(w):
    w = w.lower()
    return w[:-1] if w.endswith("s") and len(w) > 3 and not w.endswith("ss") else w


def _subject_seen(subject, hist):
    """True if the head noun of the subject (e.g. 'whale' in 'blue whale') already appears in the last 60 history lines."""
    toks = [t for t in re.findall(r"[a-z]+", str(subject).lower()) if len(t) > 2]
    if not toks:
        return False
    head = _stem(toks[-1])
    seen = {_stem(w) for h in hist[-60:] for w in re.findall(r"[a-z]+", str(h).lower())}
    return head in seen


STOP = {"the", "a", "an", "of", "to", "in", "on", "and", "or", "is", "are", "why", "how", "what", "does", "do",
        "can", "your", "you", "it", "its", "that", "this", "with", "for", "by", "from", "if", "at", "as"}
BAD_OPENERS = ("did you know", "ever wonder", "have you ever wondered", "hi ", "hello", "hey ", "welcome", "today we")


def _bag(s):
    return {w for w in re.findall(r"[a-z]+", s.lower()) if w not in STOP and len(w) > 2}


def _repeats(text, recent):
    a = _bag(text)
    if not a: return False
    for r in recent:
        b = _bag(r)
        common = len(a & b)
        if b and (common >= 3 or (len(b) >= 2 and common / len(b) >= 0.7)):
            return r
    return False


FIX = {0: "add ONE real, well-known number as digits", 1: "say 'you' or 'your' in the first 6 words",
       2: "add a stake word (never, lose, stop, before, die)", 3: "add why/how/but and end with a question",
       4: "keep it 9 to 15 words"}


def _feedback(scored):
    if not scored: return ""
    lines = []
    for s in scored[:3]:
        parts = [_specificity(s["hook"]), _address(s["hook"]), _stakes(s["hook"]), _curiosity(s["hook"]), _brevity(s["hook"])]
        lines.append(f'- "{s["hook"]}" scored {s["score"]}; fix: {FIX[parts.index(min(parts))]}')
    return "\nYour last attempts scored too low. Rewrite in the same spirit but stronger:\n" + "\n".join(lines) + "\n"


def _candidate_prompt(niche, ideas, trends, recent, n, feedback=""):
    menu = "\n".join(f"- {i}" for i in random.sample(ideas, min(6, len(ideas))))
    tr = f"\nTRENDS you may also use (well-known facts only):\n{trends}\n" if trends else ""
    return f"""You write true, fascinating YouTube Shorts. Channel: {niche}.
Write {n} DIFFERENT candidates about {n} DIFFERENT subjects, drawn from these idea areas:
{menu}{tr}
For EACH candidate do two things in this order:
1. "fact": ONE plain, true, widely documented sentence (textbook or NASA level), with one real number only if you are certain of it.
2. "hook": the first spoken line of the Short, built ONLY from that fact. The hook must not claim anything the fact does not say.
Hook rules:
- 10 to 13 words (15 absolute maximum, longer hooks are thrown away), ONE sentence, simple spoken English.
- Open an INFORMATION GAP: name the surprise or the contrast, but HOLD BACK the answer (the reason, the how) for the next lines. A hook that states the complete fact leaves the viewer nothing to wait for and is thrown away. It must contain a question mark or the word "but". No filler opening such as "Your years pass quickly" or "Before you walk past".
- It must read like a sentence a real person would say. Never force 'you' into it.
- use a number ONLY if it is in your fact. Do NOT use 'never', 'always', 'every' or 'all' unless the fact is truly that absolute; prefer 'almost never', 'rarely', 'about'.
- Shapes (shapes only, do NOT reuse the example facts or subjects):
  1. Comparison: "Humans take 9 months to be born, but [animal] takes [true number]. Why?"
  2. Direct curiosity: "Why does [subject] [true surprising thing]?"
  3. Action: "[Subject] can [true surprising ability with a number]. Why?"
No 'did you know', no greeting, no medical advice.
Earlier titles to avoid, and do not reuse their main subject: {json.dumps(recent[-40:], ensure_ascii=False)}{feedback}
Return JSON only: {{"items":[{{"title":"<max 70 chars>","subject":"<the ONE main animal, object or place, 1-2 words, singular, e.g. lightning, blue whale, octopus>","fact":"<the fact>","hook":"<the hook>"}}]}}"""


def _check_prompt(items):
    lines = "\n".join(f'{i}. FACT: {it.get("fact", "(none)")} | HOOK: {it["hook"]}' for i, it in enumerate(items))
    return f"""You are a strict fact-checker AND a short-video hook judge for a science facts channel.
For each item answer two things.
1. ok: true only if (a) the FACT is true and widely documented (textbooks, NASA, encyclopedias), including every number, and (b) the HOOK claims nothing beyond the fact (no exaggeration, no false absolutes), and (c) the HOOK is a sensible sentence a person would say. If unsure, false.
2. score: 1 to 10 for how well the HOOK stops a scrolling viewer. Reward: it opens an information gap (a surprising contrast or a question whose answer is NOT given yet), so the viewer must keep watching to learn the answer; clear, easy for anyone, natural spoken English. Punish hard (score 5 or lower): a hook that states the complete fact or answer (nothing left to wait for), filler openings, forced 'you', vague words, clickbait that promises more than the fact. A good question or contrast hook scores 8 or more; a plain fact statement scores 5 or less.
{lines}
Return JSON only: {{"results":[{{"i":0,"ok":true,"score":8,"reason":"short"}}]}}"""


# ---------------- main entry ----------------
def pick_hook(hist, ideas, trends, models, niche, min_score=0, judge_min=7, rounds=4, per_round=10, ask=ask_gemini, all_good=False):
    """Return {"title","hook","fact","score","judge"} or None.
    A hook is posted only if the fact check passes AND the judge scores it >= judge_min (1-10).
    min_score is the old rule-based score; 0 means it is only logged, not used to reject."""
    seen, avoid, rejected = set(), set(), []
    feedback = ""
    best = 0
    for rnd in range(1, rounds + 1):
        avoid_txt = ("\nThese subjects are ALREADY COVERED, pick completely different ones: " + "; ".join(sorted(avoid)[:12]) + "\n") if avoid else ""
        data = ask(_candidate_prompt(niche, ideas, trends, hist, per_round, feedback + avoid_txt), models)
        items = _as_list(data, "items")
        cands = []
        drop = {"duplicate": 0, "length": 0, "opener": 0, "repeat": 0, "nogap": 0, "subject": 0}
        for it in items:
            h = str(it.get("hook", "")).strip()
            t = str(it.get("title", "")).strip()
            if not h or h.lower() in seen:
                drop["duplicate"] += 1
                continue
            seen.add(h.lower())
            n = len(h.split())
            if not (6 <= n <= 15):
                drop["length"] += 1
                if drop["length"] <= 2:
                    print(f"   too long/short ({n} words): {h}")
                continue
            if h.lower().startswith(BAD_OPENERS):
                drop["opener"] += 1
                continue
            if "?" not in h and " but " not in h.lower():
                drop["nogap"] += 1
                if drop["nogap"] <= 2:
                    print(f"   no information gap (states the whole fact): {h}")
                continue
            subj = str(it.get("subject", "")).strip()
            if subj and _subject_seen(subj, hist):
                avoid.add(subj[:40])
                drop["subject"] += 1
                if drop["subject"] <= 3:
                    print(f"   subject '{subj}' already covered: {h}")
                continue
            rp = _repeats(h + " " + t, hist)
            if rp:
                avoid.add(str(rp)[:60])
                drop["repeat"] += 1
                if drop["repeat"] <= 2:
                    print(f"   repeat of '{rp}': {h}")
                continue
            sc = score(h)
            if sc >= min_score:
                cands.append({"title": t[:70], "subject": subj, "hook": h, "fact": str(it.get("fact", "")).strip(), "score": sc})
        print(f"hook_gate round {rnd}: {len(items)} written, {len(cands)} usable | dropped {drop}")
        if not cands:
            continue
        cands = cands[:10]
        check_models = (models[1:] + models[:1]) if len(models) > 1 else models   # a stronger model judges
        res = _as_list(ask(_check_prompt(cands), check_models), "results")
        verdict = {r.get("i"): r for r in res}
        good = []
        for i, c in enumerate(cands):
            r = verdict.get(i, {})
            ok = r.get("ok") is True
            try:
                js = float(r.get("score", 0))
            except (TypeError, ValueError):
                js = 0.0
            c["judge"] = js
            why = str(r.get("reason", "no verdict"))[:90]
            tag = "PASS" if ok and js >= judge_min else ("REJECT-FACT" if not ok else "WEAK")
            print(f"   {tag} judge {js:g}/10 rule {c['score']}: {c['hook']} -- {why}")
            if ok:
                best = max(best, js)
            if ok and js >= judge_min:
                good.append(c)
            elif not ok:
                rejected.append(f'- "{c["hook"]}" was rejected: {why}')
        if good:
            good.sort(key=lambda c: (-c["judge"], -c["score"]))
            return good if all_good else good[0]
        feedback = ""
        if rejected:
            feedback += "\nThese hooks were REJECTED by the fact-checker. Do not make claims like these:\n" + "\n".join(rejected[-5:]) + "\n"
        feedback += "\nHooks must hit a clear surprise in the first 5 words and sound like natural speech.\n"
    print(f"hook_gate: nothing reached judge {judge_min}/10 with a clean fact check (best judged: {best:g})")
    return None


# ---------------- verified fact pack + whole-script check ----------------
def fact_pack(hook, fact, models, ask=ask_gemini):
    """Write 4 supporting facts for the hook, have a stronger model verify them, return >= 3 verified facts or None."""
    strong = (models[1:] + models[:1]) if len(models) > 1 else models
    prompt = f"""A 20-second science Short opens with this hook: "{hook}"
Core fact: {fact}
Give exactly 4 DIFFERENT facts that explain or deepen it (the how or why behind the hook). Each fact: one sentence of at most 14 words, true and widely documented
(textbook, NASA, encyclopedia level), concrete, no number you are not certain of, none repeating the core fact or each other, none about a different topic.
Return JSON only: {{"facts":["...","...","...","..."]}}"""
    res = ask(prompt, strong)
    facts = res.get("facts") if isinstance(res, dict) else (res if isinstance(res, list) else None)
    if not isinstance(facts, list):
        return None
    facts = [str(f).strip() for f in facts if str(f).strip()][:5]
    if len(facts) < 3:
        return None
    items = [{"fact": f, "hook": f} for f in facts]   # judge each supporting fact on its own
    chk = _as_list(ask(_check_prompt(items), models), "results")
    ok = {r.get("i") for r in chk if r.get("ok") is True}
    good = [f for i, f in enumerate(facts) if i in ok]
    for i, f in enumerate(facts):
        print(f"   pack {'PASS' if i in ok else 'REJECT'}: {f}")
    return good[:4] if len(good) >= 3 else None


def check_script(lines, fact, models, ask=ask_gemini, pack=None):
    """Check every narration line. Only real errors block: false / exaggerated / the same fact repeated. Returns (ok, problems)."""
    numbered = "\n".join(f"{i + 1}. {l}" for i, l in enumerate(lines))
    allowed = ("\nVerified supporting facts (a line that says one of these is acceptable): " + " | ".join(pack)) if pack else ""
    prompt = f"""You are a strict fact-checker for a science facts channel. Below is the narration of a 20-second Short.
Verified core fact: {fact or "(none given)"}{allowed}
{numbered}
Report ONLY these problem types, per line:
- "false": the line states something false, wrong, or not widely documented (including a wrong number or mechanism).
- "exaggerated": the line overstates (false absolutes like always/never/all, 'without any risk').
- "repeat": the line says nearly the same fact as an earlier line.
Do NOT report style, pacing, drifting, wording or the ending. A line that matches a verified fact above is fine. If a line is merely incomplete but true, do not report it.
Return JSON only: {{"problems":[{{"line":3,"type":"false","note":"short reason"}}]}}  (an empty list when everything is fine)"""
    check_models = (models[1:] + models[:1]) if len(models) > 1 else models
    res = ask(prompt, check_models)
    if isinstance(res, list):
        res = {"problems": res}
    if not isinstance(res, dict) or "problems" not in res:
        return False, ["script check gave no usable answer"]
    problems = []
    for p in (res.get("problems") or []):
        if isinstance(p, dict):
            if str(p.get("type", "")).lower() in ("false", "exaggerated", "repeat"):
                problems.append(f"line {p.get('line')}: {p.get('type')}: {str(p.get('note', ''))[:110]}")
        else:
            problems.append(str(p)[:140])
    return (not problems), problems


def repair_lines(lines, problems, fact, models, ask=ask_gemini, pack=None):
    """Fix only the flagged lines. Line 1 (the hook) never changes. Returns a new list of the same length, or None."""
    numbered = "\n".join(f"{i + 1}. {l}" for i, l in enumerate(lines))
    prompt = f"""You edit the narration of a 20-second science Short. Line 1 is the fixed hook and must not change.
Verified core fact: {fact or "(none)"}
Verified supporting facts you may use: {json.dumps(pack or [], ensure_ascii=False)}
Current lines:
{numbered}
A fact-checker found these problems: {json.dumps(problems, ensure_ascii=False)}
Rewrite ONLY the flagged lines (and any line you must change to avoid repeating another). Keep every other line exactly as it is.
Rules: each line is ONE sentence of 8 to 11 words; every claim true and widely documented (do not add new numbers you are not certain of);
stay on the hook's one question; no line repeats another; the last line gives a short answer or twist about the SAME subject and may end with a short question about that same subject, never a new topic.
Return JSON only: {{"lines":["line 1","line 2", "..."]}} with exactly {len(lines)} lines."""
    res = ask(prompt, models)
    new = None
    if isinstance(res, dict):
        new = res.get("lines")
    elif isinstance(res, list) and res and all(isinstance(x, str) for x in res):
        new = res
    if not isinstance(new, list) or len(new) != len(lines) or not all(isinstance(x, str) and x.strip() for x in new):
        return None
    new = [x.strip() for x in new]
    new[0] = lines[0]
    return new
