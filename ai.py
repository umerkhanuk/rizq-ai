"""Gemini-powered AI layer for Rizq AI.

Three AI features, all behind one small API wrapper:
  1. parse_post()   - plain-language donor post  ->  structured offer (JSON)
  2. chat_answer()  - organization question      ->  answer grounded in DB offers
  3. advisory()     - short handling note for an offer (NOT a safety certificate)

If GEMINI_API_KEY is not set (or the Gemini call fails) every feature falls back to a
rule-based version, so the demo never stops.
"""
import json, math, os, re, urllib.error, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("RIZQ_TZ", "Asia/Karachi"))   # servers (Render) run in UTC; deadlines are Pakistan local time
MAX_QTY = 100000


def local_now():
    """Current local time (Pakistan), naive, without seconds."""
    return datetime.now(TZ).replace(tzinfo=None, second=0, microsecond=0)

AREAS = ["Latifabad", "Qasimabad", "Hirabad", "Citizen Colony", "Saddar", "Hussainabad"]
CATEGORIES = ["cooked", "bakery", "fruits_veg", "packaged", "other"]
UNITS = ["plates", "kg", "boxes", "packets", "pieces", "loaves", "litres", "meals", "bottles", "bags"]

DISCLAIMER = ("Advisory only. Rizq does not inspect food and does not certify that any food "
              "is medically or legally safe. Check the food yourself before use.")

# Gemini Developer API (key is read only from the server environment)
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"


def llm_enabled():
    """True only when a Gemini API key is configured on the server."""
    return bool(os.environ.get("GEMINI_API_KEY"))


def llm_call(system, user, max_tokens=400):
    """Call Gemini. Raises on errors so feature functions can use their fallback."""
    model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    url = GEMINI_API_URL.format(model=model)

    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        # Gemini 2.5+/3 models can spend part of this budget on internal "thinking",
        # so a tiny limit (e.g. 80) can come back empty. Keep a safe minimum.
        "generationConfig": {"maxOutputTokens": max(max_tokens, 1024), "temperature": 0.2},
    }).encode("utf-8")

    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "x-goog-api-key": os.environ["GEMINI_API_KEY"],
    }, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        # Google's error text goes to the server log only; the key is never printed.
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini API HTTP {exc.code}: {details[:1000]}") from exc

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no response candidates.")
    parts = candidates[0].get("content", {}).get("parts", [])
    answer = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    if not answer:
        raise RuntimeError("Gemini returned an empty text response.")
    return answer


# ----------------------------------------------------------------- validation
def _to_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace(" ", "T")[:16])
    except ValueError:
        return None


def validate(d, now):
    """Clean whatever the AI (or fallback) returned. Returns (clean_dict, warnings)."""
    warnings = []
    out = {"title": str(d.get("title") or "").strip()[:60] or "Food",
           "raw_title_missing": not d.get("title")}
    cat = str(d.get("category") or "other").lower().strip()
    out["category"] = cat if cat in CATEGORIES else "other"

    try:
        q = float(d.get("quantity"))
        if not math.isfinite(q) or q <= 0 or q > MAX_QTY:   # rejects nan, inf, 1e999, 0, negatives
            raise ValueError
        out["quantity"] = int(q) if q == int(q) else round(q, 1)
    except (TypeError, ValueError, OverflowError):
        out["quantity"] = None
        warnings.append("Quantity not found - please enter it.")

    unit = str(d.get("unit") or "").lower().strip()
    out["unit"] = unit if unit in UNITS else (unit or "plates")

    area = None
    for a in AREAS:
        if str(d.get("area") or "").strip().lower() == a.lower():
            area = a
    out["area"] = area
    if not area:
        warnings.append("Area not recognised - choose one of the predefined areas.")

    dl = _to_dt(d.get("deadline"))
    if dl and dl <= now:
        dl = None
        warnings.append("Pickup deadline was in the past - please set a new one.")
    if not dl:
        warnings.append("Pickup deadline not found - please set it.")
    out["deadline"] = dl.strftime("%Y-%m-%dT%H:%M") if dl else None
    out.pop("raw_title_missing")
    return out, warnings


# ------------------------------------------------------ fallback (rule-based)
KEYWORDS = {
    "cooked": ["biryani", "pulao", "rice", "chawal", "daal", "dal", "curry", "karahi", "korma", "qeema",
               "nihari", "haleem", "chicken", "mutton", "salan", "khana"],
    "bakery": ["bread", "roll", "rolls", "naan", "roti", "cake", "bun", "buns", "paratha"],
    "fruits_veg": ["fruit", "fruits", "apple", "apples", "banana", "bananas", "vegetable", "vegetables", "sabzi", "mango"],
    "packaged": ["biscuit", "biscuits", "juice", "chips", "snack", "snacks", "milk", "cereal"],
}
UNIT_ALIASES = {"plate": "plates", "plates": "plates", "kg": "kg", "kgs": "kg", "kilo": "kg",
                "box": "boxes", "boxes": "boxes", "packet": "packets", "packets": "packets",
                "piece": "pieces", "pieces": "pieces", "pcs": "pieces", "loaf": "loaves", "loaves": "loaves",
                "litre": "litres", "litres": "litres", "liter": "litres", "liters": "litres", "ltr": "litres",
                "meal": "meals", "meals": "meals", "bottle": "bottles", "bottles": "bottles",
                "bag": "bags", "bags": "bags"}
AREA_ALIASES = {"heerabad": "Hirabad", "citizen": "Citizen Colony"}


def _parse_deadline(t, now):
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
    if m:
        h, mi, ap = int(m.group(1)) % 12, int(m.group(2) or 0), m.group(3)
        if ap == "pm":
            h += 12
        dl = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        return dl if dl > now else dl + timedelta(days=1)
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*baje", t)
    if m:
        h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
        cands = []
        for hh in (h, h + 12):
            dl = now.replace(hour=hh, minute=mi, second=0, microsecond=0)
            cands.append(dl if dl > now else dl + timedelta(days=1))
        return min(cands)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:ghante|ghanta|hours?|hrs?)\b", t)
    if m:
        return (now + timedelta(hours=float(m.group(1)))).replace(second=0, microsecond=0)
    m = re.search(r"(\d+)\s*(?:minutes?|mins?)\b", t)
    if m:
        return (now + timedelta(minutes=int(m.group(1)))).replace(second=0, microsecond=0)
    return None


def fallback_parse(text, now):
    t = text.lower()
    # quantity + unit
    qty = unit = None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")\b", t)
    if m:
        qty, unit = float(m.group(1)), UNIT_ALIASES[m.group(2)]
    else:  # first number that is not part of a time
        for m in re.finditer(r"\d+", t):
            tail = t[m.end():m.end() + 8]
            if not re.match(r"\s*(?::|am|pm|baje|ghant|hour|hr|min)", tail):
                qty = float(m.group()); break
        um = re.search(r"\b(" + "|".join(sorted(UNIT_ALIASES, key=len, reverse=True)) + r")\b", t)
        if um:
            unit = UNIT_ALIASES[um.group(1)]
    # food keywords (earliest in the text wins the category)
    found = []
    for cat, words in KEYWORDS.items():
        for w in words:
            for mm in re.finditer(r"\b" + w + r"\b", t):
                found.append((mm.start(), cat, w))
    found.sort()
    category = found[0][1] if found else "other"
    names = []
    for _, _, w in found:
        if w.title() not in names and w != "khana":
            names.append(w.title())
    title = ", ".join(names[:2]) or "Food"
    # area
    area = None
    for a in AREAS:
        if a.lower() in t:
            area = a
    for alias, a in AREA_ALIASES.items():
        if alias in t and not area:
            area = a
    dl = _parse_deadline(t, now)
    return {"title": title, "category": category, "quantity": qty, "unit": unit or "plates",
            "area": area, "deadline": dl.strftime("%Y-%m-%dT%H:%M") if dl else None}


# ----------------------------------------------------------------- feature 1
PARSE_SYSTEM = (
    "You extract a surplus-food offer from a donor's message (English, Urdu or Roman Urdu). "
    "Reply with ONE JSON object and nothing else, with keys: "
    "title (short food name), category (one of {cats}), quantity (number or null), "
    "unit (one of {units}), area (one of {areas} or null), "
    "deadline (pickup deadline as local time 'YYYY-MM-DDTHH:MM' or null). "
    "Never invent values: use null when the message does not say. Never say anything about food safety."
).format(cats=CATEGORIES, units=UNITS, areas=AREAS)


def parse_post(text, now=None):
    """Returns (clean_offer, warnings, source) where source is 'llm' or 'fallback'."""
    now = now or local_now()
    if llm_enabled():
        try:
            raw = llm_call(PARSE_SYSTEM, f"Current local time: {now:%Y-%m-%dT%H:%M}\nMessage: {text}")
            js = re.search(r"\{.*\}", raw, re.S)
            clean, warns = validate(json.loads(js.group()), now)
            return clean, warns, "llm"
        except Exception as e:  # network, bad JSON, anything
            print("LLM parse failed, using fallback:", e)
    clean, warns = validate(fallback_parse(text, now), now)
    return clean, warns, "fallback"


# ----------------------------------------------------------------- feature 2
CHAT_SYSTEM = (
    "You are the Rizq assistant for recipient organizations. Answer ONLY from the offer list given. "
    "If nothing matches, say so. Be short (max 4 lines), reply in the same language/script as the question. "
    "Mention offer IDs. Never claim any food is safe or certified."
)


def _n(x):
    return int(x) if float(x) == int(x) else x


def _fallback_chat(question, offers):
    q = question.lower()
    area = next((a for a in AREAS if a.lower() in q), None)
    cat = None
    for c, words in KEYWORDS.items():
        if any(re.search(r"\b" + w + r"\b", q) for w in words):
            cat = c; break
    hits = [o for o in offers if (not area or o["area"] == area) and (not cat or o["category"] == cat)]
    if not hits:
        return "No active offer matches that right now."
    lines = [f"#{o['id']} {o['title']} from {o.get('donor_name', 'a donor')} - {_n(o['remaining'])} {o['unit']} left in {o['area']}, pickup by {o['deadline'][11:16]}"
             for o in hits[:5]]
    return "Matching offers:\n" + "\n".join(lines)


def chat_answer(question, offers):
    """offers: list of dicts with id,title,category,remaining,unit,area,deadline."""
    if llm_enabled():
        try:
            ctx = "\n".join(f"ID {o['id']} | {o['title']} | from {o.get('donor_name', 'a donor')} | {o['category']} | {_n(o['remaining'])} {o['unit']} left | "
                            f"{o['area']} | pickup by {o['deadline'].replace('T', ' ')}" for o in offers) or "(no active offers)"
            return llm_call(CHAT_SYSTEM, f"Active offers:\n{ctx}\n\nQuestion: {question}", 300), "llm"
        except Exception as e:
            print("LLM chat failed, using fallback:", e)
    return _fallback_chat(question, offers), "fallback"


# ----------------------------------------------------------------- feature 3
RULE_ADVICE = {
    "cooked": "Cooked food: collect soon, keep it covered, and avoid leaving it at room temperature for long.",
    "bakery": "Bakery items: best used the same day; check for dryness or mould before use.",
    "fruits_veg": "Fresh produce: wash well before use and set aside anything bruised or soft.",
    "packaged": "Packaged goods: check that the seal is intact and read the printed expiry date.",
    "other": "Check the food yourself before using it.",
}


def advisory(offer):
    if llm_enabled():
        try:
            return llm_call(
                "Write ONE short handling tip (max 25 words) for a recipient collecting this surplus food. "
                "Do not say the food is safe, fresh or certified.",
                f"{offer['title']} ({offer['category']}), pickup deadline {offer['deadline']}", 80)
        except Exception as e:
            print("LLM advisory failed, using rule:", e)
    return RULE_ADVICE.get(offer["category"], RULE_ADVICE["other"])