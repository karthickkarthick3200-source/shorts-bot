import asyncio, base64, json, os, pathlib, random, re, subprocess, time, urllib.parse
import edge_tts, requests

KIND = os.environ.get("KIND", "short").strip().lower()      # "short" (vertical) or "long" (landscape)
if KIND not in ("short", "long"):
    KIND = "short"
W, H = (1920, 1080) if KIND == "long" else (1080, 1920)
OUT = pathlib.Path("out"); OUT.mkdir(exist_ok=True)
HIST = pathlib.Path("history.json")
TRENDS = pathlib.Path("trends.txt")
TRENDS_AUTO = pathlib.Path("trends_auto.txt")
MUSIC_DIR = pathlib.Path("music")
DEFAULT_NICHE = ("Fun, useful trending content for Indian viewers in Tamil, with Thanglish captions: "
                 "AI tools explained as short skits, game facts and tech news. Original characters and scripts only.")
# CHANNEL_LANG: "en" (default) = simple Indian-friendly English, "ta" = Tamil voice + Thanglish captions.
CHANNEL_LANG = os.environ.get("CHANNEL_LANG", "").strip().lower()
if CHANNEL_LANG not in ("en", "ta"):
    CHANNEL_LANG = "en"
TA = CHANNEL_LANG == "ta"
DEFAULT_NICHE_EN = ("Fun, useful trending content for Indian viewers in simple English: AI tools explained as short skits, "
                    "game facts, tech news, motivation and gym tips. Original characters and scripts only.")
NICHE = os.environ.get("NICHE", "").strip() or (DEFAULT_NICHE if TA else DEFAULT_NICHE_EN)

# ---- Voice: expressive Edge neural voices. A voice variable of the wrong language is ignored on purpose. ----
TAMIL_VOICES = (["ta-IN-PallaviNeural", "ta-IN-ValluvarNeural"] if TA
                else ["en-US-JennyNeural", "en-US-AriaNeural", "en-US-AvaMultilingualNeural"])
_v = os.environ.get("VOICE" if TA else "VOICE_EN", "").strip()
VOICE = _v if _v.startswith("ta-" if TA else "en-") else TAMIL_VOICES[0]
if _v and VOICE != _v:
    print(f"VOICE variable '{_v}' does not match CHANNEL_LANG={CHANNEL_LANG}, using {VOICE} instead")
TTS_RATE = os.environ.get("TTS_RATE", "").strip() or ("+4%" if TA else "+6%")
TTS_PITCH = os.environ.get("TTS_PITCH", "").strip() or ("+0Hz" if TA else "+3Hz")

print(f"VOICE IN USE: {VOICE}  rate={TTS_RATE}  pitch={TTS_PITCH}  (VOICE variable was: {_v or 'not set'})")

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = [m.strip() for m in os.environ.get("GEMINI_FALLBACKS", "gemini-3.5-flash,gemini-3.6-flash,gemini-3.8-flash,gemini-3.1-flash-lite").split(",") if m.strip()]
PEXELS = os.environ.get("PEXELS_API_KEY", "").strip()
PIXABAY = os.environ.get("PIXABAY_API_KEY", "").strip()
VISUALS = os.environ.get("VISUALS", "ai").strip().lower()
POLL_KEY = os.environ.get("POLLINATIONS_KEY", "").strip()
POLL_URL = os.environ.get("POLLINATIONS_URL", "").strip() or "https://image.pollinations.ai/prompt/"
if not POLL_URL.endswith("/"):
    POLL_URL += "/"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://pixabay.com/",
}


def clean_secret(name):
    """First word of a GitHub secret: survives stray spaces, line breaks and a pasted 'Bearer' prefix."""
    raw = os.environ.get(name, "")
    m = re.search(r"[Bb]earer\s+([A-Za-z0-9_\-\.]{16,})", raw)
    if m:
        return m.group(1)
    parts = [x for x in raw.split() if x.lower() not in ("bearer", "authorization:")]
    return parts[0] if parts else ""


CF_ACCOUNT = clean_secret("CLOUDFLARE_ACCOUNT_ID")
CF_TOKEN = clean_secret("CLOUDFLARE_API_TOKEN")
AGNES_KEY = clean_secret("AGNES_API_KEY")
AGNES_BASE = os.environ.get("AGNES_BASE_URL", "https://apihub.agnes-ai.com/v1").strip().rstrip("/")
AGNES_VIDEO_MODEL = os.environ.get("AGNES_VIDEO_MODEL", "agnes-video-v2.0").strip()
AGNES_VIDEO_MODELS = [AGNES_VIDEO_MODEL]
AGNES_MODE = os.environ.get("AGNES_MODE", "ti2vid").strip()          # Agnes requires a mode; ti2vid = text/image to video
AGNES_ROOT = AGNES_BASE[:-3] if AGNES_BASE.endswith("/v1") else AGNES_BASE   # video results are read from {root}/agnesapi
AGNES_IMAGE_MODEL = os.environ.get("AGNES_IMAGE_MODEL", "agnes-image-2.1-flash").strip()
agnes_img_dead = not bool(AGNES_KEY)
agnes_last_submit = 0.0
AGNES_SCENES = os.environ.get("AGNES_SCENES", "0,2").strip().lower()  # default: Scene 1 (hook) & Scene 3 to preserve free quota
STYLE_SUFFIX = os.environ.get("IMAGE_STYLE", "").strip() or (
    "3D Pixar-style cartoon illustration, vibrant saturated colors, expressive characters, "
    "soft cinematic lighting, highly detailed, no text, no letters, no watermark")
CHARACTER = ""
THUMB_SUBJECT = ""
cf_dead = False
cf_fail = 0
agnes_dead = not bool(AGNES_KEY)
used_videos = set()
used_pb = set()
used_photos = set()
pollinations_dead = not bool(POLL_KEY)

# Smooth scene-to-scene transitions (pixelize removed).
# Only blends: slide/wipe/circle transitions show a hard seam that looks like a split-screen glitch.
TRANSITIONS = ["fade", "dissolve", "zoomin"]

# ----------------------------------------------------------------------------------------------
# Caption looks. Colours are ASS &HAABBGGRR.
# ----------------------------------------------------------------------------------------------
YEL, WHT, CYN, MAG, GRN, RED = "&H0000E6FF", "&H00FFFFFF", "&H00FFFF00", "&H00FF00FF", "&H0080FF80", "&H000000FF"
BLK, BOX = "&H00000000", "&HCC080808"
STYLES = {
    # classic six
    "impact":   {"font": "Oswald",           "scale": 1.15, "color": YEL, "upper": True,  "fx": "basic"},
    "clean":    {"font": "Open Sans",        "scale": 1.00, "color": WHT, "upper": True,  "fx": "basic"},
    "modern":   {"font": "Montserrat",       "scale": 0.90, "color": WHT, "upper": True,  "fx": "basic"},
    "friendly": {"font": "Comic Neue",       "scale": 1.10, "color": "&H0080F0FF", "upper": False, "fx": "basic"},
    "serif":    {"font": "Liberation Serif", "scale": 1.10, "color": "&H00E6F5FF", "upper": False, "fx": "basic"},
    "mono":     {"font": "DejaVu Sans Mono", "scale": 0.85, "color": GRN, "upper": False, "fx": "basic"},
    # trending looks
    "kinetic-pop":      {"font": "Oswald",     "scale": 1.25, "color": YEL, "upper": True,  "fx": "kinetic", "chunk": 2},
    "karaoke-pill":     {"font": "Montserrat", "scale": 0.95, "color": YEL, "sec": WHT, "ocol": "&H40201008",
                         "bs": 3, "ow": 16, "sh": 0, "upper": False, "fx": "karaoke"},
    "neon-glow":        {"font": "Montserrat", "scale": 1.00, "color": WHT, "upper": True,  "fx": "neon"},
    "typewriter-hud":   {"font": "DejaVu Sans Mono", "scale": 0.85, "color": GRN, "upper": False, "fx": "typewriter"},
    "glitch-rgb":       {"font": "Oswald",     "scale": 1.15, "color": WHT, "upper": True,  "fx": "glitch"},
    "slide-wipe":       {"font": "Open Sans",  "scale": 1.00, "color": WHT, "upper": True,  "fx": "slide"},
    "blur-focus":       {"font": "Montserrat", "scale": 1.00, "color": WHT, "upper": False, "fx": "blur"},
    "minimal-box":      {"font": "Open Sans",  "scale": 0.85, "color": WHT, "ocol": BOX, "bs": 3, "ow": 18, "sh": 0,
                         "upper": False, "fx": "minimal"},
    "pull-back-reveal": {"font": "Oswald",     "scale": 1.15, "color": WHT, "upper": True,  "fx": "pullback"},
    "tech-widgets":     {"font": "DejaVu Sans Mono", "scale": 0.85, "color": CYN, "upper": True, "fx": "tech"},
}
CUR_NAME = "clean"
CUR_STYLE = STYLES["clean"]
POP = "{\\fscx85\\fscy85\\t(0,120,\\fscx105\\fscy105)\\t(120,220,\\fscx100\\fscy100)\\fad(40,0)}"


def margin_v():
    return 110 if KIND == "long" else 520


def ass_header():
    st = CUR_STYLE
    size = int((72 if KIND == "long" else 96) * st["scale"])
    sec, ocol, back = st.get("sec", "&H000000FF"), st.get("ocol", BLK), st.get("back", "&H64000000")
    bs, ow, sh = st.get("bs", 1), st.get("ow", 9), st.get("sh", 2)
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{st['font']},{size},{st['color']},{sec},{ocol},{back},-1,0,0,0,100,100,0,0,{bs},{ow},{sh},2,60,60,{margin_v()},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def run(cmd):
    subprocess.run(cmd, check=True)


# ----------------------------------------------------------------------------------------------
# Script writing (Gemini)
# ----------------------------------------------------------------------------------------------
FORMATS = [
    "one animal, four surprising facts: a fast, punchy countdown from the least to the most surprising. "
    "The countdown number is shown on screen, so NEVER say 'fact number', 'number four', 'first' or similar: "
    "start each fact scene straight with the fact itself",
    "myth vs fact: start with a common wrong belief about nature or science, then correct it with real facts",
    "mind-blowing scale: compare sizes, distances or speeds with simple everyday things the viewer knows",
    "why does this happen: ask one curious question about nature, the body or space, then answer it step by step",
    "what if: a simple, safe, curious what-if question about nature or space, answered with real science",
    "three facts you did not know about one thing, each fact shown with a different striking picture",
    "weird but true: one strange real fact about an animal or the human body, explained simply",
]

HOOK_STYLES = [
    "SHOCKING FACT STATEMENT: open with a bold, surprising true statement right away—NO question mark in Scene 1 (e.g. 'Octopuses have three hearts, and two stop beating when they swim.')",
    "MYTH-BUSTER STATEMENT: start by calling out a popular false belief as wrong—NO question mark in Scene 1 (e.g. 'Everything you heard about goldfish having a three-second memory is false.')",
    "MIND-BLOWING COMPARISON: compare something extreme to an everyday object in a bold statement—NO question mark in Scene 1 (e.g. 'One bolt of lightning is five times hotter than the surface of the Sun.')",
    "COUNTER-INTUITIVE TWIST: state a surprising contradiction in nature or space—NO question mark in Scene 1 (e.g. 'The hottest planet in our solar system is not the closest one to the Sun.')",
    "PERSONAL STAKE ('YOU'): address 'you' or 'your' in the first 6 words with a real bodily or survival stake (can be a bold statement or a short question)",
    "WHAT-IF SCENARIO: open with a vivid 'What happens if...' or 'Imagine if...' scenario about space, Earth, or the human body",
]

EVERGREEN_IDEAS = [
    "an animal with an unusual body feature (for example how octopuses, giraffes or elephants are built) and why it helps them",
    "how animals survive in extreme places: deep ocean, deserts, polar ice or high mountains",
    "the smartest animals and what they can really do (crows, dolphins, octopuses, elephants)",
    "space facts a beginner can picture: planets, the Moon, the Sun, stars, black holes (only well-known textbook facts)",
    "the human body: one surprising, well-known fact about the heart, brain, bones, eyes or sleep (no medical advice)",
    "the deep ocean: strange creatures and why we have explored so little of it",
    "how animals sense the world: smell, sound, vision, magnetic sense, echolocation",
    "baby animals and how they grow up, with surprising facts a child and a grandparent would both enjoy",
    "record-breaking nature that is universally accepted: tallest tree, fastest animal, biggest animal (only if certain)",
    "weather and planet Earth: lightning, rainbows, volcanoes, why the sky is blue, in simple words",
    "famous ancient wonders or inventions explained simply with only well-documented facts",
    "insects and tiny creatures that do amazing things (ants, bees, butterflies, spiders)",
]

EVERGREEN = ("EVERGREEN IDEA for this video (a timeless, well-established topic; no news, no release dates, no named living people): {idea}")


def read_trends():
    def lines_of(f):
        if not f.exists():
            return []
        return [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    auto = lines_of(TRENDS_AUTO)
    random.shuffle(auto)
    return "\n".join(lines_of(TRENDS) + auto[:12])


RULES_TA = """- Only state facts you are certain are true, or that appear in the TRENDS list. No made-up statistics, no made-up tools, no made-up prices, no made-up release dates. Only name tools that really exist. If you are not sure, teach a general idea instead.
- The title may ONLY promise what the video actually explains. Never use: secret, hack, hidden, shocking, they don't want you to know, or any claim about earning money, getting paid or getting rich.
- No numbers of any kind in the script (no hours, days, percentages, amounts, counts) unless the exact number is written in the TRENDS line. Say 'a day' or 'a few minutes' only as a general suggestion, never as a fact or a result (do not say things like 'urges fade in 24 hours').
- Original characters and original script only. Never copy another creator, show or game character.
- narration_ta is the VOICE text: casual spoken Tamil in Tamil script, short plain sentences the way friends talk, not formal book Tamil. Write English words (tool names, game names) in Tamil script as they sound (for example ChatGPT as சாட்ஜிபிடி) so the Tamil voice can pronounce them. No emojis, no stage directions, no symbols.
- caption is the SAME sentence written in Thanglish (Tamil in English letters, how people text it). It must say the same thing as narration_ta, same order, about the same number of words. Tool and game names are spelled normally in English (ChatGPT, GTA). No emojis.
- Scene 1 is a hook of AT MOST 10 words. It does ONE of: names a mistake the viewer makes right now; rejects common advice; shows the end result first. No greeting, no tool name yet, no 'did you know'. Never invent a number or a source.
- Fitness, gym or health topics: general safe form and habit tips only. No medical claims, no weight-loss or muscle-gain promises, no diet plans, no numbers; beginners start light and stop if something hurts.
- Scene 1 caption and narration must match the title's promise."""

JSON_KEYS_TA = """Return ONLY JSON with keys:
title (max 70 chars, Thanglish with English tool or game names, clear and honest, no clickbait),
description (1-2 sentences in Thanglish plus one plain English sentence for search, no income claims),
hashtags (array of 5 strings, no #),
character (ONE sentence describing a friendly original cartoon main character who appears in most scenes: a person, animal or object with age/colour/clothes, e.g. "a cheeky orange cat wearing round glasses and a yellow hoodie"),
scenes (array of {n} objects with: "narration_ta" (Tamil script voice text), "caption" (the same sentence in Thanglish), "search_queries" (array of exactly 2 DIFFERENT simple 1-2 word English queries for real stock footage/photos that fit the scene, e.g. ["typing laptop", "cooking vegetables"]; common film-able objects and actions only), "image_prompts" (array of exactly 2 picture descriptions in English. Each must show exactly what that scene says: a concrete subject, an action and a setting, featuring the main character whenever it fits. The two must be DIFFERENT moments or camera angles. Never ask for text, letters, logos or screens with readable words in the pictures))."""


RULES_EN = """- Only state facts that are well established and widely documented (textbook or encyclopedia level). If you are not completely sure a fact is true, pick a different fact. Never invent statistics, records, names or sources.
- Numbers are allowed only when they are well-known and certain (for example, an octopus has three hearts). No loose rounding, no 'the most' or 'the fastest' unless it is universally accepted.
- The title must be true and may ONLY promise what the video explains. Never use: secret, hack, hidden, shocking, they don't want you to know, or any claim about earning money.
- Suitable for all ages: nothing violent, gory, scary or adult. No medical advice, no health promises.
- Original script only. Never copy another creator.
- narration is plain spoken English that viewers anywhere can follow: short sentences, simple everyday words, curious and friendly. Write like a real human storyteller talking to a friend—vary sentence rhythm, use natural transitions ("Even crazier,", "And get this—"), and use punctuation like dashes (—) or exclamation marks (!) so the voice sounds excited and expressive, never flat. No emojis, no stage directions, no symbols.
- Use proper plural forms when describing animal species in general (for example, "Octopuses open jars", not "Octopus open jars").
- caption is the SAME sentence as narration, copied exactly.
- No filler phrases anywhere: never 'fact number', 'let me show you', 'here's how', 'now here's the crazy part'. Every line carries a fact.
- When an animal appears in an image_prompt, describe it as a wild animal in its natural habitat with a natural pose and a correct, complete body. Never put collars, straps, harnesses, leashes, tags or any human gear on animals, and never mention such things in a prompt.
- Scene 1 is a punchy spoken hook of AT MOST 15 words (about 5 seconds) following the exact HOOK STYLE specified above. Do NOT start with 'Why' or 'How' unless the chosen HOOK STYLE asks for a question. No greeting, no 'welcome', no channel name, and never give away the main twist in Scene 1.
- Every scene after Scene 1 must directly expand on and explain the exact claim or question in Scene 1 with concrete facts about that specific behavior or trait—never drift into unrelated conservation or habitat-loss filler before the final scene.
- The last scene ends with a short line that loops back to Scene 1, so the video feels like it starts again."""

JSON_KEYS_EN = """Return ONLY JSON with keys:
title (max 70 chars, a curiosity title that is clear and true, no clickbait),
description (2 short sentences: the first states the surprising fact in plain words, the second adds one new detail; never start with Discover or Learn; no income claims),
hashtags (array of 5 strings, no #: 3 specific to this video's topic and 2 broad ones such as facts, amazingfacts, didyouknow),
thumb_subject (1 plain English noun naming the main animal or subject of the whole video, for example "jaguar" or "octopus"; it is used to find the cover photo),
character (ONE sentence describing the main real animal or subject ONLY if the entire video is about ONE single animal/subject; if the video features multiple different animals or subjects, return an empty string ""),
scenes (array of {n} objects with: "narration" (spoken English), "caption" (the same sentence), "search_queries" (array of exactly 2 DIFFERENT simple 1-2 word English queries for stock footage and photos that BOTH include the exact animal or subject name, e.g. ["fruit bat", "bat flying"]; use common everyday nouns that always return stock results, never sci-fi or rare phrases), "image_prompts" (array of exactly 2 picture descriptions in English. Each must show exactly what that scene says: a concrete subject, an action and a setting, featuring the main subject whenever it fits. The two must be DIFFERENT moments or camera angles. Never ask for text, letters, logos or screens with readable words in the pictures. In scene 1, the FIRST image_prompt must show the exact subject the hook names, close up, so the first frame matches the first spoken words (a hook about a heart stopping shows a heart or a chest, not a wide landscape). That first picture is also the video's thumbnail, so when the video is about an animal it must be a bright, sharp, eye-level close-up of that exact animal with its face clearly visible, centred, with a clean simple background))."""

RULES_COMMON = RULES_TA if TA else RULES_EN
JSON_KEYS = JSON_KEYS_TA if TA else JSON_KEYS_EN
SPOKEN = "spoken in Tamil" if TA else "spoken in simple English"
VK = "narration_ta" if TA else "narration"
WS, WL = ("8-13", "18-26") if TA else ("8-11", "26-32")
HOOK_MAX = 15 if not TA else 20
COUNTDOWN = False
CUR_HOOK_STYLE = ""


def vt(sc):
    return sc.get("narration_ta") or sc.get("narration") or ""


CHOSEN = None   # set in main() by hook_gate: {"title","hook","score"}


def build_prompt(hist):
    n_short = (len(CHOSEN["pack"]) + 2) if (CHOSEN and CHOSEN.get("pack")) else 6
    FIXED_HOOK_RULE = (f'- Scene 1 {VK} MUST be exactly this sentence, word for word: "{CHOSEN["hook"]}". '
                       + (f'It rests on this verified fact: "{CHOSEN["fact"]}". ' if CHOSEN.get("fact") else "")
                       + (('Use ONLY these verified facts, one per scene, in this order: ' + " | ".join(f'scene {i + 2} = {f}' for i, f in enumerate(CHOSEN["pack"]))
                           + f'. Reword each into one sentence of 8 to 11 words. Scene {n_short} is a short twist or answer built from these same facts, optionally ending with a short question about the same subject. '
                           + 'Do not add any other fact, number or comparison. ') if CHOSEN.get("pack") else "")
                       + 'Build the whole video on it and keep every fact true.'
                       + (f' The last draft was rejected by the fact-checker. Fix these problems: {CHOSEN["script_feedback"]}' if CHOSEN.get("script_feedback") else "")) if CHOSEN else ""
    recent = json.dumps(hist[-60:], ensure_ascii=False)
    trends = read_trends()
    use_evergreen = (not trends) or random.random() < 0.7
    topic_rule = (EVERGREEN.format(idea=random.choice(EVERGREEN_IDEAS)) if use_evergreen else
                  f"TRENDS (the only news or facts you may use; pick ONE topic from this list that is not covered by the earlier titles; "
                  f"use no detail that is not written here. If a line is only a title or headline, make a short explainer "
                  f"about that topic using only widely known, well-established facts and adding no claims about the news itself):\n{trends}")
    global COUNTDOWN, CUR_HOOK_STYLE
    fmt = random.choice(FORMATS)
    CUR_HOOK_STYLE = random.choice(HOOK_STYLES)
    if CHOSEN:
        CUR_HOOK_STYLE = "FIXED: scene 1 is the exact hook given below"
    COUNTDOWN = fmt.startswith("one animal, four surprising facts") and KIND == "short"
    if KIND == "long":
        return f"""You write fun, useful YouTube videos of about 4 minutes for viewers of all ages around the world, {SPOKEN}. Channel: {NICHE}.
{topic_rule}
Do NOT reuse any of these earlier titles, and do NOT cover the same main subject (the same animal, tree, planet or body part) as any of them: {recent}.
Format for this video: {fmt}.
HOOK STYLE FOR SCENE 1: {CUR_HOOK_STYLE}.
Structure (22 scenes):
- Scene 1: the hook (see rules).
- Scenes 2-3: what this is and who it helps.
- Scenes 4-17: the main part, one clear idea per scene, with jokes from the character.
- Scenes 18-20: three common mistakes and how to avoid them.
- Scenes 21-22: a short recap of the one thing to remember.
Rules:
- Exactly 22 scenes. Each {VK} is {WL} words, ONE idea per scene.
{RULES_COMMON}
{JSON_KEYS.format(n=22)}"""
    return f"""You write fascinating, true YouTube Shorts for viewers of all ages around the world, {SPOKEN}. Channel: {NICHE}.
{topic_rule}
Do NOT reuse any of these earlier titles, and do NOT cover the same main subject (the same animal, tree, planet or body part) as any of them: {recent}.
Format for this video: {fmt}.
HOOK STYLE FOR SCENE 1: {CUR_HOOK_STYLE}.
Rules:
- Exactly {n_short} scenes. Each {VK} is {WS} words, short sentences, ONE idea per scene. Scene 1 is at most {HOOK_MAX} words (the hook rule below). The whole video is about 20 to 28 seconds spoken.
- Scene 2 gives the REASON or a NEW detail. It must NOT repeat any number or fact already stated in the hook. Scenes 2-{n_short - 1} each give ONE true, surprising fact that builds on the hook, in a fast, curious tone, and every scene stays on the hook's one question (no drifting to a new topic). Put the single most surprising fact in scene 3 or 4.
- At least 2 scenes must have image_prompts that SHOW what the words say: a side-by-side comparison, a close-up of the named body part, or the action itself (for example a calf standing up), not the same pose again.
- Scene {n_short} delivers the payoff the hook promised in one vivid line about the SAME subject, then may end with one short easy question about that same subject. Never drift to a new topic, never add a new fact, never a question the viewer cannot answer. Never just repeat the hook.
{FIXED_HOOK_RULE}
{RULES_COMMON}
{JSON_KEYS.format(n=n_short)}"""


def nwords(s):
    return len(str(s).split())


def length_ok(data):
    scenes = data["scenes"]
    words = sum(nwords(vt(sc)) for sc in scenes)
    hook_ok = True if CHOSEN else (nwords(vt(scenes[0])) <= HOOK_MAX and hook_good(vt(scenes[0])))   # the gate's hook replaces scene 1 anyway
    if KIND == "long":
        return 18 <= len(scenes) <= 26 and (380 if TA else 540) <= words <= (700 if TA else 780) and hook_ok
    return 5 <= len(scenes) <= 7 and (45 if TA else 40) <= words <= (85 if TA else 78) and hook_ok


BAD_OPENERS = ("did you know", "ever wonder", "have you ever wondered", "hi ", "hello", "hey ", "welcome", "today we")


def hook_good(text):
    if TA:
        return True
    t = str(text).strip().lower()
    if len(t.split()) < 4 or t.startswith(BAD_OPENERS):
        return False
    if "NO question mark" in CUR_HOOK_STYLE and t.endswith("?"):
        return False
    return True


FILLER = re.compile(r"^\s*(?:(?:fact|number)\s+(?:number\s+)?(?:one|two|three|four|five|\d)\b|"
                    r"(?:first|second|third|fourth|last)\s+fact\b|"
                    r"now here'?s the crazy part|let me show you(?: why)?|here'?s how)\s*[.,:;!\-]*\s*", re.I)


def strip_filler(s):
    out = FILLER.sub("", str(s), count=1).strip()
    return (out[:1].upper() + out[1:]) if out else str(s)


def sane(data):
    sc = data["scenes"]
    return len(sc) >= 3 and all(vt(s) for s in sc)


def plan(hist):
    import hook_gate as _hg
    prompt = build_prompt(hist)
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}}
    best = None
    first = os.environ.get("SCRIPT_MODEL", "").strip() or MODEL     # lite first: the full Flash models only have ~20 free requests a day
    last_err = "no model"
    for model in _hg.lite_first([first] + [m for m in [MODEL] + FALLBACK_MODELS if m != first]):   # every lite model before any full Flash model
        quota_hits = 0
        for attempt in range(4):
            try:
                data = json.loads(_hg.gemini_raw(model, body))
                assert sane(data), "scenes missing narration_ta or caption"
                if length_ok(data):
                    print(f"Script written by {model}")
                    return data
                best = data
                print("Script length or hook off, retrying", attempt + 1)
                time.sleep(2)
            except _hg.ModelError as e:
                last_err = str(e)
                print(f"plan: {model} skipped ({e})")
                break
            except _hg.QuotaError as e:
                last_err = str(e)
                quota_hits += 1
                if e.dead or quota_hits >= 2:
                    if not e.dead:
                        _hg.mark_dead(model, 90)
                    print(f"plan: {model} quota used up ({e}); trying next model")
                    break
                wait = min((e.delay if e.delay is not None else 20) + 1, 60)
                print(f"plan: {model} rate-limited ({e}); waiting {wait:.0f}s once")
                time.sleep(wait)
            except Exception as e:
                last_err = str(e)
                wait = 5 * (2 ** attempt) + random.uniform(0, 3)
                print(f"LLM retry ({model}, attempt {attempt + 1}): {e}; waiting {wait:.0f}s")
                time.sleep(wait)
        print(f"{model} gave no script that passes the checks, trying next model")
    if best:   # every model tried: use the closest script rather than fail the run
        print("No model passed the hook/length checks, using the best attempt")
        return best
    raise _hg.GeminiUnavailable(f"plan() failed on all models ({last_err})")


# ----------------------------------------------------------------------------------------------
# Agnes AI Video 2.5 Flash (/v1/videos async text-to-video)
# ----------------------------------------------------------------------------------------------
def agnes_wanted_for_scene(scene_no):
    if agnes_dead or not AGNES_KEY:
        return False
    if AGNES_SCENES in ("all", "*", "yes", "true"):
        return True
    allowed = {int(x) for x in re.findall(r"\d+", AGNES_SCENES)}
    return scene_no in allowed


def _download_agnes_url(v_url, path):
    vd = requests.get(v_url, timeout=120)
    vd.raise_for_status()
    path.write_bytes(vd.content)
    print(f"agnes video downloaded ({path.stat().st_size // 1024} KB)")
    return True


def _agnes_find_url(d):
    """Find a video URL anywhere in a small JSON answer."""
    if isinstance(d, dict):
        for k in ("video_url", "url"):
            v = d.get(k)
            if isinstance(v, str) and v.startswith("http"):
                return v
        for v in d.values():
            r = _agnes_find_url(v)
            if r:
                return r
    elif isinstance(d, list):
        for v in d:
            r = _agnes_find_url(v)
            if r:
                return r
    return None


def agnes_video_clip(prompt, path):
    """Agnes text-to-video. Docs: POST /v1/videos with model + mode + prompt, then read the result with
    GET /agnesapi?video_id=... (the legacy /v1/videos/{id} is only a fallback). The free plan allows about
    1 video request a minute, so requests are spaced out."""
    global agnes_dead, agnes_last_submit
    if agnes_dead or not AGNES_KEY:
        return False
    headers = {"Authorization": f"Bearer {AGNES_KEY}", "Content-Type": "application/json"}
    full = ((CHARACTER + ", ") if CHARACTER else "") + prompt + ", " + STYLE_SUFFIX
    wait = 62 - (time.time() - agnes_last_submit)
    if agnes_last_submit and wait > 0:
        print(f"agnes: waiting {wait:.0f}s (free plan allows about 1 video request a minute)")
        time.sleep(wait)
    models = list(AGNES_VIDEO_MODELS)
    modes = [AGNES_MODE] + [m for m in ("ti2vid", "text2video") if m != AGNES_MODE]
    payload = {"model": models[0], "mode": modes[0], "prompt": full[:1000],
               "aspect_ratio": "16:9" if KIND == "long" else "9:16"}
    video_id = None
    busy = 0
    try:
        for attempt in range(7):
            r = requests.post(f"{AGNES_BASE}/videos", headers=headers, json=payload, timeout=60)
            if r.status_code in (401, 402, 403):
                print(f"agnes refused ({r.status_code}): {r.text[:200]}; disabling for run")
                agnes_dead = True
                return False
            if r.status_code == 429:
                print("agnes rate/quota limit (429); switching off for this run:", r.text[:160])
                agnes_dead = True
                return False
            if r.ok:
                res = r.json()
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                video_id = res.get("video_id") or data.get("video_id") or res.get("id") or data.get("id") or res.get("task_id")
                if not video_id:
                    print("agnes unexpected create response:", str(res)[:250])
                    return False
                agnes_last_submit = time.time()
                break
            msg = r.text[:300]
            print(f"agnes /videos error ({r.status_code}): {msg}")
            if r.status_code >= 500:
                # Server side problem (for example 'model temporarily unavailable'): not our request. Retry once, then give up for this run.
                busy += 1
                if busy >= 2:
                    print("agnes video model is unavailable right now; skipping Agnes video for the rest of this run")
                    agnes_dead = True
                    return False
                time.sleep(20)
                continue
            try:
                param = str(((r.json().get("error") or r.json()).get("data") or {}).get("param") or "")
            except Exception:
                param = ""
            m = re.search(r"([a-z_]+) is not an allowed", msg.lower())
            if m and m.group(1) in payload and m.group(1) not in ("model", "prompt", "mode"):
                payload.pop(m.group(1), None); print("agnes: removed field", m.group(1)); continue
            if (param == "aspect_ratio" or "aspect_ratio" in msg.lower()) and "aspect_ratio" in payload:
                payload.pop("aspect_ratio", None); continue
            if param == "mode" and len(modes) > 1:
                modes.pop(0); payload["mode"] = modes[0]; print("agnes: trying mode", modes[0]); continue
            return False
        if not video_id:
            return False
        print(f"agnes video task submitted: {video_id} (model {payload['model']}, mode {payload.get('mode')})")
        for _ in range(60):   # poll up to ~5 minutes
            time.sleep(5)
            pr = requests.get(f"{AGNES_ROOT}/agnesapi", headers=headers,
                              params={"video_id": video_id, "model_name": payload["model"]}, timeout=30)
            if pr.status_code == 404:
                pr = requests.get(f"{AGNES_BASE}/videos/{video_id}", headers=headers, timeout=30)   # legacy fallback
            if pr.status_code in (429, 500, 502, 503, 520):
                time.sleep(5)
                continue
            pr.raise_for_status()
            pdata = pr.json()
            inner = pdata.get("data") if isinstance(pdata.get("data"), dict) else pdata
            status = str(inner.get("status") or pdata.get("status") or "").lower()
            if status in ("completed", "succeeded", "success", "done"):
                v_url = _agnes_find_url(pdata)
                if not v_url:
                    print("agnes finished but no video url found:", str(pdata)[:250])
                    return False
                return _download_agnes_url(v_url, path)
            if status in ("failed", "error", "canceled", "cancelled"):
                print("agnes task failed:", str(inner.get("error") or inner.get("message") or status)[:250])
                return False
        print("agnes task timed out after 300s")
    except Exception as e:
        print("agnes video failed:", e)
    return False


def agnes_image(prompt, path):
    """Agnes image model: a second free picture source for when Cloudflare's daily limit is used up."""
    global agnes_img_dead
    if agnes_img_dead or not AGNES_KEY:
        return False
    headers = {"Authorization": f"Bearer {AGNES_KEY}", "Content-Type": "application/json"}
    sizes = (["1024x768"] if KIND == "long" else ["768x1024", None])
    for size in sizes:
        body = {"model": AGNES_IMAGE_MODEL, "prompt": prompt[:1800]}
        if size:
            body["size"] = size
        try:
            r = requests.post(f"{AGNES_BASE}/images/generations", headers=headers, json=body, timeout=120)
            if r.status_code in (401, 402, 403):
                print(f"agnes image refused ({r.status_code}): {r.text[:160]}")
                agnes_img_dead = True
                return False
            if r.status_code == 429:
                time.sleep(6)
                continue
            if not r.ok:
                print(f"agnes image error ({r.status_code}): {r.text[:200]}")
                continue
            item = ((r.json().get("data") or [{}])[0]) or {}
            if item.get("b64_json"):
                path.write_bytes(base64.b64decode(item["b64_json"]))
                return True
            if item.get("url"):
                d = requests.get(item["url"], timeout=90)
                d.raise_for_status()
                path.write_bytes(d.content)
                return True
            print("agnes image: no picture in answer:", str(r.json())[:200])
        except Exception as e:
            print("agnes image failed:", e)
    return False


# ----------------------------------------------------------------------------------------------
# Real stock footage & photos (Pexels / Pixabay)
# ----------------------------------------------------------------------------------------------
PIXABAY_BAD_TAGS = {"sofa", "couch", "living room", "bedroom", "furniture", "interior", "bread", "bakery", "pastry", "sparkler"}


def _pixabay_queries(query):
    """Pixabay treats spaces as OR, so keep queries tight. One-animal videos anchor on the main subject;
    videos about several animals use each scene's own query first, so the picture matches what is said."""
    out = []
    q_clean = str(query or "").strip()
    subj = THUMB_SUBJECT.strip()
    if subj and CHARACTER:
        out.append(subj)
        words = subj.split()
        if len(words) > 1:
            out.append(words[-1])
        if q_clean:
            out.append(q_clean)
    else:
        if q_clean:
            out.append(q_clean)
            if len(q_clean.split()) > 1:
                out.append(q_clean.split()[-1])
        if subj:
            out.append(subj)
    seen, res = set(), []
    for q in out:
        if q and q.lower() not in seen:
            seen.add(q.lower()); res.append(q)
    return res


def _pixabay_hit_ok(h):
    tags = {t.strip().lower() for t in str(h.get("tags", "")).split(",")}
    return not (tags & PIXABAY_BAD_TAGS)


def pexels_clip(query, path):
    if not PEXELS or not query:
        return False
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": PEXELS},
                         params={"query": query, "orientation": "landscape" if KIND == "long" else "portrait", "per_page": 15}, timeout=30)
        r.raise_for_status()
        vids = [v for v in r.json().get("videos", []) if v["id"] not in used_videos and v.get("duration", 0) >= 3]
        random.shuffle(vids)
        for v in vids:
            files = [f for f in v["video_files"] if f.get("width") and f.get("height") and ((f["width"] > f["height"]) if KIND == "long" else (f["height"] > f["width"]))]
            if not files:
                continue
            good = [f for f in files if f["height"] >= (720 if KIND == "long" else 1280)]
            f = min(good, key=lambda x: x["height"]) if good else max(files, key=lambda x: x["height"])
            d = requests.get(f["link"], timeout=120); d.raise_for_status()
            path.write_bytes(d.content)
            used_videos.add(v["id"])
            return True
    except Exception as e:
        print("pexels clip failed:", e)
    return False


def pixabay_clip(query, path):
    if not PIXABAY or not query:
        return False
    tries = _pixabay_queries(query)
    order = ["large", "medium"]

    def fits(h):
        for k in order:
            v = h.get("videos", {}).get(k, {})
            if v.get("width") and v.get("height"):
                return (v["width"] > v["height"]) if KIND == "long" else (v["height"] > v["width"])
        return False

    for q in tries:
        try:
            r = requests.get("https://pixabay.com/api/videos/", headers=BROWSER_HEADERS,
                             params={"key": PIXABAY, "q": q, "per_page": 20, "safesearch": "true"}, timeout=30)
            r.raise_for_status()
            hits = [h for h in r.json().get("hits", [])
                    if h["id"] not in used_pb and h.get("duration", 0) >= 3 and _pixabay_hit_ok(h)]
            random.shuffle(hits)
            hits.sort(key=lambda h: not fits(h))
            for h in hits[:4]:
                v = h.get("videos", {})
                url = next((v[k]["url"] for k in order if v.get(k, {}).get("url")), None)
                if not url:
                    continue
                d = requests.get(url, headers=BROWSER_HEADERS, timeout=180)
                if d.status_code == 429:
                    print("pixabay CDN rate-limited (429), skipping pixabay videos")
                    return False
                d.raise_for_status()
                path.write_bytes(d.content)
                used_pb.add(h["id"])
                time.sleep(1)
                return True
        except Exception as e:
            print("pixabay clip failed:", e)
    return False


def get_stock(queries, dur, scene_no):
    want = 2 if dur >= 4.0 else 1
    got = []
    for k, q in enumerate(queries):
        if len(got) >= want:
            break
        p = OUT / f"{scene_no}_stock{k}.mp4"
        if pexels_clip(q, p) or pixabay_clip(q, p):
            got.append(p)
    return got


def pexels_photo(query, path, track_used=True):
    if not PEXELS or not query:
        return False
    try:
        r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": PEXELS},
                         params={"query": query, "orientation": "landscape" if KIND == "long" else "portrait",
                                 "per_page": 12, "size": "large"}, timeout=30)
        r.raise_for_status()
        photos = [ph for ph in r.json().get("photos", []) if not track_used or f"px_{ph['id']}" not in used_photos][:8]
        random.shuffle(photos)
        for ph in photos:
            d = requests.get(ph["src"].get("large2x") or ph["src"]["large"], timeout=60)
            d.raise_for_status()
            path.write_bytes(d.content)
            if track_used:
                used_photos.add(f"px_{ph['id']}")
            return True
    except Exception as e:
        print("pexels photo failed:", e)
    return False


def pixabay_photo(query, path, track_used=True):
    if not PIXABAY or not query:
        return False
    tries = _pixabay_queries(query)
    for q in tries:
        for orient in (["horizontal"] if KIND == "long" else ["vertical", "all"]):
            try:
                r = requests.get("https://pixabay.com/api/", headers=BROWSER_HEADERS,
                                 params={"key": PIXABAY, "q": q, "image_type": "photo",
                                         "orientation": orient, "per_page": 15, "safesearch": "true"}, timeout=30)
                r.raise_for_status()
                hits = [h for h in r.json().get("hits", [])
                        if (not track_used or f"pb_{h['id']}" not in used_photos) and _pixabay_hit_ok(h)][:8]
                random.shuffle(hits)
                for h in hits:
                    url = h.get("largeImageURL") or h.get("webformatURL")
                    if not url:
                        continue
                    d = requests.get(url, headers=BROWSER_HEADERS, timeout=60)
                    if d.status_code == 429:
                        print("pixabay photo CDN rate-limited (429)")
                        return False
                    d.raise_for_status()
                    path.write_bytes(d.content)
                    if track_used:
                        used_photos.add(f"pb_{h['id']}")
                    time.sleep(0.5)
                    return True
            except Exception as e:
                print("pixabay photo failed:", e)
    return False


# ----------------------------------------------------------------------------------------------
# AI pictures + real photo fallback
# ----------------------------------------------------------------------------------------------
last_good_image = None

PALETTES = [((18, 24, 58), (88, 60, 160)), ((10, 40, 60), (20, 130, 150)), ((40, 16, 50), (190, 70, 110)),
            ((16, 28, 20), (60, 150, 100)), ((30, 30, 30), (200, 120, 40)), ((12, 18, 40), (40, 110, 200))]


def gradient_card(seed_text, path):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
             f"color=c=0x{random.randint(0x101010, 0x444444):06x}:s={W}x{H}", "-frames:v", "1", str(path)])
        return
    rnd = random.Random(seed_text)
    c1, c2 = rnd.choice(PALETTES)
    col = Image.new("RGB", (1, H))
    for y in range(H):
        col.putpixel((0, y), tuple(int(c1[j] + (c2[j] - c1[j]) * y / H) for j in range(3)))
    img = col.resize((W, H)).convert("RGBA")
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for _ in range(5):
        r = rnd.randint(min(W, H) // 6, min(W, H) // 3)
        x, y = rnd.randint(0, W), rnd.randint(0, H)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, rnd.randint(12, 28)))
    Image.alpha_composite(img, overlay).convert("RGB").save(path, quality=92)


def cf_image(prompt, path):
    global cf_dead, cf_fail
    if cf_dead or not (CF_ACCOUNT and CF_TOKEN):
        return False
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    for attempt in range(3):
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {CF_TOKEN}"},
                              json={"prompt": prompt[:1900], "steps": 4}, timeout=120)
            if r.status_code in (401, 403):
                print(f"cloudflare refused ({r.status_code}): check CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN")
                cf_dead = True
                return False
            if r.status_code == 429:
                print("cloudflare daily limit reached; switching off for this run")
                cf_dead = True
                return False
            r.raise_for_status()
            path.write_bytes(base64.b64decode(r.json()["result"]["image"]))
            cf_fail = 0
            return True
        except Exception as e:
            print("cloudflare image retry:", e); time.sleep(5 * (attempt + 1))
    cf_fail += 1
    if cf_fail >= 2:
        print("cloudflare images switched off for this run")
        cf_dead = True
    return False


def make_image(prompt, path, fallback_query=""):
    global last_good_image, pollinations_dead
    full = ((CHARACTER + ", ") if CHARACTER else "") + prompt + ", " + STYLE_SUFFIX
    if cf_image(full, path):
        last_good_image = path
        return True
    if agnes_image(full, path):
        last_good_image = path
        return True
    if not pollinations_dead:
        headers = {"Authorization": f"Bearer {POLL_KEY}"} if POLL_KEY else {}
        for attempt in range(2):
            try:
                u = (POLL_URL + urllib.parse.quote(full)
                     + f"?width={W}&height={H}&nologo=true&seed={random.randint(1, 10**6)}")
                r = requests.get(u, headers=headers, timeout=60)
                if r.status_code in (401, 402, 403):
                    print(f"pollinations refused ({r.status_code}); switching to stock photo fallback")
                    pollinations_dead = True
                    break
                r.raise_for_status()
                if r.headers.get("content-type", "").startswith("image"):
                    path.write_bytes(r.content); last_good_image = path; return True
            except Exception as e:
                print("image retry:", e); time.sleep(3 * (attempt + 1))
    # Free real photo fallback (animated with zoompan) when AI image quotas are exhausted
    q = fallback_query.strip() or THUMB_SUBJECT or " ".join(re.findall(r"[A-Za-z]{3,}", prompt)[:2])
    if pexels_photo(q, path) or pixabay_photo(q, path):
        last_good_image = path
        return True
    return False


def ai_images_available():
    cf_ok = bool(CF_ACCOUNT and CF_TOKEN) and not cf_dead
    return cf_ok or (bool(AGNES_KEY) and not agnes_img_dead) or not pollinations_dead or bool(PEXELS) or bool(PIXABAY)


def duration(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                   "-of", "csv=p=0", str(path)])
    return float(out.decode().strip())


# ----------------------------------------------------------------------------------------------
# Voice (Edge TTS — auto mood selection per video + single-pass continuous storyteller flow)
# ----------------------------------------------------------------------------------------------
def pick_voice_for_script(data):
    """One soft female voice for every video (Jenny by default). Set VOICE_EN / TTS_RATE / TTS_PITCH to change it."""
    return VOICE, TTS_RATE, TTS_PITCH


def clean_text(text):
    text = re.sub(r"[*_`#~<>\[\]{}|\\^=+]", " ", str(text))
    text = re.sub(r"[^\w\s.,!?'\-:;%$&()/—–஀-௿‌‍]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


async def tts(text, path):
    global VOICE
    text = clean_text(text)
    if not text:
        raise SystemExit("TTS failed: empty narration")
    other = next((v for v in TAMIL_VOICES if v != VOICE), TAMIL_VOICES[0]) if TA else "en-US-JennyNeural"
    configs = [(VOICE, "WordBoundary"), (VOICE, "SentenceBoundary"), (other, "WordBoundary"), (other, "SentenceBoundary")]
    for attempt in range(6):
        voice, boundary = configs[min(attempt, len(configs) - 1)]
        try:
            words, got = [], False
            comm = edge_tts.Communicate(text, voice, rate=TTS_RATE, pitch=TTS_PITCH, boundary=boundary)
            with open(path, "wb") as f:
                async for ch in comm.stream():
                    if ch["type"] == "audio":
                        f.write(ch["data"]); got = True
                    elif ch["type"] in ("WordBoundary", "SentenceBoundary"):
                        s = ch["offset"] / 1e7
                        e = (ch["offset"] + ch["duration"]) / 1e7
                        toks = ch["text"].split()
                        if ch["type"] == "WordBoundary" or len(toks) <= 1:
                            words.append((s, e, ch["text"]))
                        else:
                            step = (e - s) / len(toks)
                            words += [(s + i * step, s + (i + 1) * step, t) for i, t in enumerate(toks)]
            if not got or path.stat().st_size == 0:
                raise RuntimeError("empty audio file")
            VOICE = voice
            return words
        except Exception as e:
            print(f"tts retry ({voice}, {boundary}):", e); await asyncio.sleep(3 * (attempt + 1))
    raise SystemExit("TTS failed")


def synth_scenes(texts):
    """Synthesize all scenes in ONE continuous Edge-TTS pass so inflection flows naturally across sentences,
    then slice into per-scene MP3s with local word timings. Falls back to per-scene TTS if boundaries misalign."""
    cleaned = [clean_text(t) for t in texts]
    full_mp3 = OUT / "full_voice.mp3"
    full_text = " ".join(cleaned)
    words = asyncio.run(tts(full_text, full_mp3))
    total_dur = duration(full_mp3)

    scene_word_counts = [len(t.split()) for t in cleaned]
    if len(words) >= sum(scene_word_counts) * 0.7 and len(words) >= len(cleaned):
        total_spoken_tokens = sum(scene_word_counts)
        idx = 0
        results = []
        for s_idx, cnt in enumerate(scene_word_counts):
            if s_idx == len(scene_word_counts) - 1:
                chunk = words[idx:]
            else:
                take = max(1, round(len(words) * cnt / max(1, total_spoken_tokens)))
                chunk = words[idx:idx + take]
                idx += take
            if not chunk:
                results = None
                break
            start_t = 0.0 if s_idx == 0 else max(0.0, chunk[0][0] - 0.04)
            if s_idx == len(scene_word_counts) - 1:
                end_t = total_dur
            else:
                nxt_start = words[idx][0] if idx < len(words) else chunk[-1][1]
                end_t = max(chunk[-1][1] + 0.03, (chunk[-1][1] + nxt_start) / 2.0)
            aud_path = OUT / f"{s_idx}.mp3"
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(full_mp3),
                 "-ss", f"{start_t:.3f}", "-to", f"{end_t:.3f}",
                 "-c:a", "libmp3lame", "-q:a", "2", str(aud_path)])
            local_words = [(max(0.0, ws - start_t), max(0.05, we - start_t), wt) for ws, we, wt in chunk]
            results.append((aud_path, local_words))
        if results and all(p.exists() and p.stat().st_size > 0 for p, _ in results):
            print("Voice synthesized in single continuous pass")
            return results

    print("Falling back to per-scene TTS")
    out = []
    for i, t in enumerate(cleaned):
        aud_path = OUT / f"{i}.mp3"
        w = asyncio.run(tts(t, aud_path))
        out.append((aud_path, w))
    return out


# ----------------------------------------------------------------------------------------------
# Captions with animated looks
# ----------------------------------------------------------------------------------------------
def ts(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def clean_caption(text):
    text = re.sub(r"[{}\\]", "", str(text))
    text = re.sub(r"[^\w\s.,!?'\-:;%$&()/₹—–]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def caption_timings(words, caption, dur):
    toks = caption.split()
    if not toks:
        return []
    t0 = words[0][0] if words else 0.0
    t1 = words[-1][1] if words else dur
    t1 = max(t1, t0 + 0.4)
    weights = [len(t) + 1.5 for t in toks]
    total = sum(weights)
    out, cur = [], t0
    for t, w in zip(toks, weights):
        span = (t1 - t0) * w / total
        out.append((cur, cur + span, t))
        cur += span
    return out


def D(layer, s, e, text):
    return f"Dialogue: {layer},{ts(s)},{ts(e)},Default,,0,0,0,,{text}"


def pos_tag():
    return f"\\an2\\pos({W // 2},{H - margin_v()})"


def fx_basic(ch, s, e):
    return [D(0, s, e, POP + " ".join(w[2] for w in ch))]


def fx_kinetic(ch, s, e):
    rot = random.choice([-5, -3, 3, 5])
    t = f"{{{pos_tag()}\\fscx60\\fscy60\\frz{rot}\\t(0,110,\\fscx118\\fscy118)\\t(110,210,\\fscx100\\fscy100\\frz0)\\fad(25,0)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_pullback(ch, s, e):
    t = f"{{{pos_tag()}\\fscx175\\fscy175\\alpha&HFF&\\t(0,320,\\fscx100\\fscy100\\alpha&H00&)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_blur(ch, s, e):
    t = f"{{{pos_tag()}\\blur14\\fscx108\\fscy108\\alpha&H80&\\t(0,280,\\blur0.6\\fscx100\\fscy100\\alpha&H00&)\\fad(0,60)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_slide(ch, s, e):
    x, y = W // 2, H - margin_v()
    t = f"{{\\an2\\move({x + 650},{y},{x},{y},0,190)\\fad(0,40)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_minimal(ch, s, e):
    t = f"{{{pos_tag()}\\fad(90,60)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_neon(ch, s, e):
    col = random.choice([CYN, MAG, "&H0000FF00", "&H000090FF"])
    text = " ".join(w[2] for w in ch)
    glow = f"{{{pos_tag()}\\1a&HFF&\\3c{col}&\\bord14\\blur16\\fad(60,0)}}"
    main = f"{{{pos_tag()}\\3c{col}&\\bord4\\blur1\\shad0\\fad(60,0)}}"
    return [D(0, s, e, glow + text), D(1, s, e, main + text)]


def fx_glitch(ch, s, e):
    x, y = W // 2, H - margin_v()
    text = " ".join(w[2] for w in ch)
    red = f"{{\\an2\\move({x - 14},{y},{x - 4},{y},0,160)\\1c{RED}&\\3a&HFF&\\bord0\\shad0\\alpha&H30&}}"
    cyan = f"{{\\an2\\move({x + 14},{y},{x + 4},{y},0,160)\\1c{CYN}&\\3a&HFF&\\bord0\\shad0\\alpha&H30&}}"
    main = f"{{{pos_tag()}\\fad(20,0)}}"
    return [D(0, s, e, red + text), D(1, s, e, cyan + text), D(2, s, e, main + text)]


def fx_tech(ch, s, e):
    t = f"{{{pos_tag()}\\1c{WHT}&\\t(0,220,\\1c{CYN}&)\\fad(40,0)}}"
    return [D(0, s, e, t + " ".join(w[2] for w in ch))]


def fx_karaoke(ch, s, e):
    parts = []
    for i, (ws, we, wt) in enumerate(ch):
        nxt = ch[i + 1][0] if i + 1 < len(ch) else e
        cs = max(1, int(round((nxt - ws) * 100)))
        lead = pos_tag() if i == 0 else ""
        parts.append(f"{{{lead}\\k{cs}}}{wt}" + (" " if i + 1 < len(ch) else ""))
    return [D(0, s, e, "".join(parts))]


def fx_typewriter(ch, s, e):
    out = []
    for k in range(len(ch)):
        ws = ch[k][0]
        we = ch[k + 1][0] if k + 1 < len(ch) else e
        shown = " ".join(w[2] for w in ch[:k + 1])
        out.append(D(0, ws, we, f"{{{pos_tag()}}}> {shown}_"))
    return out


FX = {"basic": fx_basic, "kinetic": fx_kinetic, "pullback": fx_pullback, "blur": fx_blur, "slide": fx_slide,
      "minimal": fx_minimal, "neon": fx_neon, "glitch": fx_glitch, "tech": fx_tech, "karaoke": fx_karaoke,
      "typewriter": fx_typewriter}


def badge_line(text, dur):
    size = int((110 if KIND == "long" else 150) * CUR_STYLE["scale"])
    y = 160 if KIND == "long" else 330
    t = (f"{{\\an8\\pos({W // 2},{y})\\fn{CUR_STYLE['font']}\\fs{size}\\1c{YEL}&\\3c{BLK}&\\bord10\\shad3"
         f"\\fscx60\\fscy60\\t(0,160,\\fscx110\\fscy110)\\t(160,260,\\fscx100\\fscy100)}}")
    return D(5, 0, dur + 0.2, t + text)


_WEAK_END = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "from", "with", "through", "by", "and", "or",
             "but", "that", "its", "their", "your", "our", "his", "her", "is", "are", "can", "could", "you", "it",
             "this", "these", "those", "special", "if", "as", "than", "into", "over", "up"}


def phrase_chunks(toks, n):
    """Group caption words into chunks of up to n+1 words that end at a natural break:
    after punctuation, or on a word that can stand at the end of a phrase (never 'the', 'through', 'your'...)."""
    chunks, cur = [], []
    for i, tk in enumerate(toks):
        cur.append(tk)
        w = tk[2].strip().lower().strip(".,!?;:\"'-—")
        punct = tk[2].strip()[-1:] in ".,!?;:—"
        last = i == len(toks) - 1
        if last or punct or (len(cur) >= n and w not in _WEAK_END) or len(cur) >= n + 2:
            chunks.append(cur); cur = []
    if cur:
        chunks.append(cur)
    return chunks


def write_ass(words, caption, dur, path, badge=""):
    toks = caption_timings(words, clean_caption(caption), dur)
    if not toks:
        toks = [(0.0, dur, "...")]
    if CUR_STYLE["upper"]:
        toks = [(a, b, t.upper()) for a, b, t in toks]
    n = CUR_STYLE.get("chunk", 3 if KIND == "long" else 2)
    chunks = phrase_chunks(toks, n)
    fx = FX[CUR_STYLE["fx"]]
    lines = []
    for k, ch in enumerate(chunks):
        start = ch[0][0]
        end = chunks[k + 1][0][0] if k + 1 < len(chunks) else ch[-1][1] + 0.3
        lines += fx(ch, start, max(end, start + 0.2))
    if badge:
        lines.append(badge_line(badge, dur))
    path.write_text(ass_header() + "\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------------------------
# Video building
# ----------------------------------------------------------------------------------------------
def video_size(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                   "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)])
    w, h = out.decode().strip().split(",")[:2]
    return int(w), int(h)


def with_transition(build):
    tr = random.choice(TRANSITIONS)
    try:
        build(tr)
    except subprocess.CalledProcessError:
        if tr == "fade":
            raise
        print("transition", tr, "failed, using fade")
        build("fade")


def build_stock(vids, total, aud, sub, clip):
    n, fade = len(vids), 0.35
    if n == 1:
        fade = 0

    def build(tr):
        d = (total + (n - 1) * fade) / n
        inp, parts = [], []
        for k, v in enumerate(vids):
            inp += ["-stream_loop", "-1", "-t", f"{d + 0.6:.2f}", "-i", str(v)]
            parts.append(f"[{k}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                         f"fps=30,setsar=1,format=yuv420p,trim=duration={d:.3f},setpts=PTS-STARTPTS[v{k}]")
        last = "v0"
        for k in range(1, n):
            off = k * (d - fade)
            parts.append(f"[{last}][v{k}]xfade=transition={tr}:duration={fade}:offset={off:.3f}[x{k}]")
            last = f"x{k}"
        parts.append(f"[{last}]{sub},format=yuv420p[vout]")
        run(["ffmpeg", "-y", "-loglevel", "error", *inp, "-i", str(aud),
             "-filter_complex", ";".join(parts), "-map", "[vout]", "-map", f"{n}:a", "-t", f"{total:.2f}", "-r", "30",
             "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-ar", "44100", "-ac", "2",
             "-shortest", str(clip)])
    with_transition(build) if n > 1 else build("fade")


def gradient_video(seed_text, dur, aud, sub, clip):
    rnd = random.Random(seed_text)
    c1, c2 = rnd.choice(PALETTES)
    mid = tuple(max(0, min(255, (a + b) // 2 + rnd.randint(-20, 50))) for a, b in zip(c1, c2))
    hx = lambda c: "0x%02x%02x%02x" % tuple(c)
    src = (f"gradients=s={W}x{H}:c0={hx(c1)}:c1={hx(mid)}:c2={hx(c2)}:nb_colors=3:"
           f"speed=0.04:rate=30:duration={dur + 0.3:.2f}")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, "-i", str(aud),
         "-vf", f"{sub},format=yuv420p", "-map", "0:v", "-map", "1:a", "-t", f"{dur + 0.2:.2f}", "-r", "30",
         "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-ar", "44100", "-ac", "2",
         "-shortest", str(clip)])


def render_clip(i, sc, dur, ass):
    aud, clip = OUT / f"{i}.mp3", OUT / f"{i}.mp4"
    sub = f"subtitles={ass.as_posix()}"
    prompts = sc.get("image_prompts") or ([sc["image_prompt"]] if sc.get("image_prompt") else [])
    prompts = [p for p in prompts if p][:3] or [sc.get("narration_ta", "abstract background")]
    qs = [q for q in (sc.get("search_queries") or []) if q] or ([sc["search_query"]] if sc.get("search_query") else [])

    def agnes():
        if not agnes_wanted_for_scene(i):
            return False
        vp = OUT / f"{i}_agnes.mp4"
        if agnes_video_clip(prompts[0], vp):
            build_stock([vp], dur + 0.2, aud, sub, clip)
            return True
        return False

    def stock():
        vids = get_stock(qs, dur, i) if qs else []
        if vids:
            build_stock(vids, dur + 0.2, aud, sub, clip)
            return True
        return False

    def ai():
        if not ai_images_available():
            return False
        imgs = []
        for k, p in enumerate(prompts):
            if k > 0 and not ai_images_available():
                break
            ip = OUT / f"{i}_{k}.jpg"
            fb_q = qs[k] if k < len(qs) else (qs[0] if qs else "")
            if make_image(p, ip, fb_q):
                imgs.append(ip)
                time.sleep(0.5)
        if imgs:
            build_shots(imgs, dur + 0.2, aud, sub, clip, i)
            return True
        return False

    order = [agnes, ai, stock] if VISUALS == "ai" else [agnes, stock, ai]
    for step in order:
        try:
            if step():
                return clip
        except Exception as e:
            print(f"{step.__name__} failed for scene {i}:", e)
    # Broad stock video/photo fallback before plain gradient
    try:
        vids = get_stock(["nature", "earth", "ocean"], dur, i)
        if vids:
            build_stock(vids, dur + 0.2, aud, sub, clip)
            return clip
    except Exception as e:
        print("broad stock failed:", e)
    try:
        gradient_video(prompts[0], dur, aud, sub, clip)
    except Exception as e:
        print("gradient video failed, using still card:", e)
        ip = OUT / f"{i}_0.jpg"
        gradient_card(prompts[0], ip)
        build_shots([ip], dur + 0.2, aud, sub, clip, i)
    return clip


MOVES = ["in", "pan_right", "out", "pan_left"]


def zoom_expr(move, frames):
    cx, cy = "x='iw/2-(iw/zoom/2)'", "y='ih/2-(ih/zoom/2)'"
    if move == "in":
        return f"z='min(zoom+0.0012,1.2)':{cx}:{cy}"
    if move == "out":
        return f"z='if(eq(on,1),1.2,max(zoom-0.0012,1.0))':{cx}:{cy}"
    if move == "pan_right":
        return f"z=1.2:x='(iw-iw/zoom)*on/{frames}':{cy}"
    return f"z=1.2:x='(iw-iw/zoom)*(1-on/{frames})':{cy}"


def build_shots(imgs, total, aud, sub, clip, scene_no):
    n, fade = len(imgs), 0.4
    if n == 1:
        fade = 0

    def build(tr):
        d = (total + (n - 1) * fade) / n
        frames = int(d * 30) + 2
        start = scene_no % len(MOVES)
        inp, parts = [], []
        for k, ip in enumerate(imgs):
            inp += ["-loop", "1", "-t", f"{d + 0.5:.2f}", "-i", str(ip)]
            mv = MOVES[(start + k) % len(MOVES)]
            parts.append(f"[{k}:v]scale={int(W * 1.5)}:{int(H * 1.5)}:force_original_aspect_ratio=increase,"
                         f"crop={int(W * 1.5)}:{int(H * 1.5)},"
                         f"zoompan={zoom_expr(mv, frames)}:d={frames}:s={W}x{H}:fps=30,"
                         f"setsar=1,format=yuv420p,trim=duration={d:.3f},setpts=PTS-STARTPTS[v{k}]")
        last = "v0"
        for k in range(1, n):
            off = k * (d - fade)
            parts.append(f"[{last}][v{k}]xfade=transition={tr}:duration={fade}:offset={off:.3f}[x{k}]")
            last = f"x{k}"
        parts.append(f"[{last}]{sub},format=yuv420p[vout]")
        run(["ffmpeg", "-y", "-loglevel", "error", *inp, "-i", str(aud),
             "-filter_complex", ";".join(parts),
             "-map", "[vout]", "-map", f"{n}:a", "-t", f"{total:.2f}", "-r", "30",
             "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-ar", "44100", "-ac", "2",
             "-shortest", str(clip)])
    with_transition(build) if n > 1 else build("fade")


def add_music(video, final):
    tracks = list(MUSIC_DIR.glob("*.mp3")) if MUSIC_DIR.exists() else []
    if not tracks:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
             "-c:v", "copy", "-c:a", "aac", "-ar", "44100", str(final)])
        return
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-stream_loop", "-1", "-i", str(random.choice(tracks)),
         "-filter_complex", "[1:a]volume=0.10[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(final)])


def trim_tail(aud):
    tmp = aud.with_name(aud.stem + "_t.mp3")
    try:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(aud), "-af",
             "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse",
             str(tmp)])
        if tmp.exists() and tmp.stat().st_size > 0 and duration(tmp) > 1:
            tmp.replace(aud)
    except BaseException as e:
        print("trim_tail skipped:", e)


def make_thumb(subject=""):
    try:
        from PIL import Image, ImageOps
        im = None
        ph = OUT / "thumb_photo.jpg"
        q = str(subject).strip()
        if (OUT / "0_0.jpg").exists():
            im = Image.open(OUT / "0_0.jpg").convert("RGB")
            print("cover: first scene picture (clean, no captions)")
        elif q and (pexels_photo(q, ph, track_used=False) or pixabay_photo(q, ph, track_used=False)):
            im = Image.open(ph).convert("RGB")
            print("cover: stock photo of", q)
        else:
            fr = OUT / "thumb_frame.jpg"
            run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(OUT / "final.mp4"),
                 "-frames:v", "1", str(fr)])
            im = Image.open(fr).convert("RGB")
            print("cover: video frame")
        im = ImageOps.fit(im, (W, H), method=Image.LANCZOS)
        for q_val in (92, 85, 75, 65):
            im.save(OUT / "thumb.jpg", "JPEG", quality=q_val)
            if (OUT / "thumb.jpg").stat().st_size < 1_900_000:
                break
    except BaseException as e:
        print("thumbnail skipped:", e)


def main():
    global CUR_STYLE, CUR_NAME, CHARACTER, THUMB_SUBJECT, VOICE, TTS_RATE, TTS_PITCH
    print(f"generate.py v19 ({CHANNEL_LANG}) | visuals {VISUALS or 'stock'} | agnes {'yes' if AGNES_KEY else 'no'} | "
          f"pexels {'yes' if PEXELS else 'no'} pixabay {'yes' if PIXABAY else 'no'} | trends {'yes' if read_trends() else 'no'}")
    hist = json.loads(HIST.read_text()) if HIST.exists() else []
    global CHOSEN
    import hook_gate as _hg
    try:
        if KIND == "short" and not TA and os.environ.get("HOOK_GATE", "1") != "0":
            import hook_gate
            _models = hook_gate.lite_first([MODEL] + [m for m in FALLBACK_MODELS if m != MODEL])
            good = hook_gate.pick_hook(
                hist, EVERGREEN_IDEAS, read_trends(), _models, NICHE,
                min_score=int(os.environ.get("HOOK_MIN", "0")),
                judge_min=float(os.environ.get("HOOK_JUDGE_MIN", "7")),
                rounds=int(os.environ.get("HOOK_ROUNDS", "3")),
                per_round=int(os.environ.get("HOOK_PER_ROUND", "10")), all_good=True) or []
            CHOSEN = None
            for cand in good[:3]:        # best hook first; it must also have 3+ verified supporting facts
                pack = hook_gate.fact_pack(cand["hook"], cand.get("fact", ""), _models)
                if pack:
                    cand["pack"] = pack
                    CHOSEN = cand
                    break
                print(f"no verified fact pack for: {cand['hook']}")
            if not CHOSEN:   # nothing good enough: do NOT post a weak video; the workflow skips upload when out/skip.txt exists
                pathlib.Path("out").mkdir(exist_ok=True)
                pathlib.Path("out/skip.txt").write_text("no hook with a verified fact pack\n")
                print("No hook passed the gate, skipping this run (nothing will be posted).")
                return
            print(f"chosen hook ({CHOSEN['score']}): {CHOSEN['hook']}")
        def _fix_scene1(d):
            d["scenes"][0][VK] = CHOSEN["hook"]
            d["scenes"][0]["caption"] = CHOSEN["hook"]
            d["title"] = CHOSEN["hook"][:95]      # the hook is the title: a curiosity title, not a keyword label
            return d

        if CHOSEN:
            import hook_gate
            ck_models = hook_gate.lite_first([MODEL] + [m for m in FALLBACK_MODELS if m != MODEL])
            data = None
            passed = False
            for attempt in range(1, 3):                       # up to 2 fresh drafts
                data = _fix_scene1(plan(hist))
                last_problems = []
                for fix in range(0, 4):                       # check, then repair only the flagged lines (3 repairs)
                    lines = [sc[VK] for sc in data["scenes"]]
                    ok, problems = hook_gate.check_script(lines, CHOSEN.get("fact", ""), ck_models, pack=CHOSEN.get("pack"))
                    print(f"script fact check (draft {attempt}, repair {fix}): {'PASS' if ok else 'FAIL ' + str(problems)}")
                    if ok:
                        passed = True
                        break
                    last_problems = problems
                    if fix == 3:
                        break
                    new_lines = hook_gate.repair_lines(lines, problems, CHOSEN.get("fact", ""), ck_models, pack=CHOSEN.get("pack"))
                    if not new_lines:
                        print("repair gave no usable answer")
                        break
                    for sc, nl in zip(data["scenes"], new_lines):
                        sc[VK] = nl
                        sc["caption"] = nl
                    data = _fix_scene1(data)
                if passed:
                    break
                if last_problems:
                    CHOSEN["script_feedback"] = "; ".join(last_problems)[:600]
            if not passed:
                pathlib.Path("out").mkdir(exist_ok=True)
                pathlib.Path("out/skip.txt").write_text("script failed the fact check\n")
                print("Script failed the fact check, skipping this run (nothing will be posted).")
                return
        else:
            data = plan(hist)
    except _hg.GeminiUnavailable as e:
        pathlib.Path("out").mkdir(exist_ok=True)
        pathlib.Path("out/skip.txt").write_text("Gemini quota or server error, not a content failure\n")
        print(f"Gemini unavailable ({e}). This is a quota/server problem, not a failed fact check. Skipping this run, try again later.")
        return
    VOICE, TTS_RATE, TTS_PITCH = pick_voice_for_script(data)
    forced = os.environ.get("CAPTION_STYLE", "").strip().lower()
    NO_STYLES = {"typewriter-hud", "tech-widgets", "blur-focus"}   # green terminal / dim blurry captions look off-brand
    pool = [k for k, v in STYLES.items() if v["fx"] != "basic" and k not in NO_STYLES]
    CUR_NAME = forced if forced in STYLES else random.choice(pool)
    CUR_STYLE = STYLES[CUR_NAME]
    CHARACTER = str(data.get("character", "")).strip()[:300]
    THUMB_SUBJECT = str(data.get("thumb_subject", "")).strip()[:60]
    print("auto-selected voice:", VOICE, TTS_RATE, TTS_PITCH)
    print("hook style:", CUR_HOOK_STYLE.split(":")[0])
    print("caption style:", CUR_NAME, "| subject:", THUMB_SUBJECT, "| character:", CHARACTER, "| countdown numbers on screen:", COUNTDOWN)
    print("hook:", vt(data["scenes"][0]), "| hook check passed:", hook_good(vt(data["scenes"][0])))

    voice_texts = []
    captions = []
    for i, sc in enumerate(data["scenes"]):
        v_txt = sc.get("narration_ta") or sc.get("narration", "")
        c_txt = sc.get("caption") or v_txt
        if i > 0 and not TA:
            v_txt, c_txt = strip_filler(v_txt), strip_filler(c_txt)
        voice_texts.append(v_txt)
        captions.append(c_txt)

    scene_audio = synth_scenes(voice_texts)

    clips = []
    total = 0.0
    script_lines = [data["title"], ""]
    n_sc = len(data["scenes"])
    for i, sc in enumerate(data["scenes"]):
        aud, words = scene_audio[i]
        ass = OUT / f"{i}.ass"
        if i == n_sc - 1 and KIND == "short":
            trim_tail(aud)
        dur = duration(aud)
        badge = f"#{n_sc - 1 - i}" if COUNTDOWN and 0 < i < n_sc - 1 else ""
        write_ass(words, captions[i], dur, ass, badge)
        total += dur
        script_lines += [f"Scene {i + 1}", f"  Voice:   {voice_texts[i]}", f"  Caption: {captions[i]}"]
        clips.append(render_clip(i, sc, dur, ass))

    lst = OUT / "list.txt"
    lst.write_text("".join(f"file '{c.name}'\n" for c in clips))
    joined = OUT / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c", "copy", str(joined)])
    add_music(joined, OUT / "final.mp4")
    make_thumb(THUMB_SUBJECT)
    tags = " ".join("#" + t.replace(" ", "") for t in data.get("hashtags", []))
    shorts_tag = " #Shorts" if KIND == "short" else ""
    meta = {"title": data["title"][:95], "description": f"{data['description']}\n\n{tags}{shorts_tag}",
            "caption": f"{data['title']}\n\n{data['description']}\n\n{tags}",
            "tags": data.get("hashtags", [])}
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    script_text = "\n".join(script_lines) + f"\n\ncaption style: {CUR_NAME}\n"
    (OUT / "script.txt").write_text(script_text, encoding="utf-8")
    print("----- SCRIPT -----\n" + script_text + "------------------")
    HIST.write_text(json.dumps((hist + [data["title"]] + ([CHOSEN["subject"]] if CHOSEN and CHOSEN.get("subject") else []))[-120:], ensure_ascii=False), encoding="utf-8")
    print(f"Voice used: {VOICE}  rate {TTS_RATE}  pitch {TTS_PITCH}")
    print(f"Done ({KIND}, {total:.0f}s):", meta["title"])


if __name__ == "__main__":
    main()
