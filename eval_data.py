"""15 test posts used to measure the parser (shown on the /eval page and in the report).
Reference time for the tests: 2026-12-01 18:00 (so '9 pm' means 21:00 the same day)."""
from datetime import datetime
import ai

NOW = datetime(2026, 12, 1, 18, 0)
# (post, category, quantity, area, (hour, minute))
TESTS = [
    ("20 plates biryani left, available till 11 pm, Latifabad", "cooked", 20, "Latifabad", (23, 0)),
    ("5 kg roti bachi hai Qasimabad mein 9 pm tak", "bakery", 5, "Qasimabad", (21, 0)),
    ("15 loaves bread and rolls, Hirabad, pick up before 8:30 pm", "bakery", 15, "Hirabad", (20, 30)),
    ("wedding hall Latifabad: 40 plates chicken karahi and rice, collect within 2 hours", "cooked", 40, "Latifabad", (20, 0)),
    ("8 boxes of fruit available in Saddar till 10 pm", "fruits_veg", 8, "Saddar", (22, 0)),
    ("30 packets biscuits, Hussainabad, till 7 pm", "packaged", 30, "Hussainabad", (19, 0)),
    ("12 plates daal chawal Citizen Colony 10:30 pm tak", "cooked", 12, "Citizen Colony", (22, 30)),
    ("6 kg mixed vegetables, Latifabad, 9 pm", "fruits_veg", 6, "Latifabad", (21, 0)),
    ("10 meals nihari left at Saddar, 45 minutes only", "cooked", 10, "Saddar", (18, 45)),
    ("25 pieces cake, Hirabad, till 9:30 pm", "bakery", 25, "Hirabad", (21, 30)),
    ("50 plates pulao Qasimabad within 3 hours", "cooked", 50, "Qasimabad", (21, 0)),
    ("10 juice bottles, Latifabad, 8 pm tak", "packaged", 10, "Latifabad", (20, 0)),
    ("haleem 15 plates bacha hai Hussainabad mein raat 11 baje tak", "cooked", 15, "Hussainabad", (23, 0)),
    ("7 kg rice leftover, Saddar, 10 pm tak", "cooked", 7, "Saddar", (22, 0)),
    ("bread 12 packets, Qasimabad, 9 pm", "bakery", 12, "Qasimabad", (21, 0)),
    # harder cases (number in words, deadline without am/pm) - the rule-based fallback is expected to miss some
    ("twenty plates biryani at Latifabad, 9 pm tak", "cooked", 20, "Latifabad", (21, 0)),
    ("10 plates karahi in Qasimabad, aaj raat 11 tak", "cooked", 10, "Qasimabad", (23, 0)),
    ("lots of bread at Hirabad, around 20 loaves, collect before 9", "bakery", 20, "Hirabad", (21, 0)),
]


def run():
    rows, score = [], {"category": 0, "quantity": 0, "area": 0, "deadline": 0}
    source = "fallback"
    for text, cat, qty, area, hm in TESTS:
        got, _, source = ai.parse_post(text, NOW)
        ok = {
            "category": got["category"] == cat,
            "quantity": got["quantity"] == qty,
            "area": got["area"] == area,
            "deadline": bool(got["deadline"]) and (int(got["deadline"][11:13]), int(got["deadline"][14:16])) == hm,
        }
        for k, v in ok.items():
            score[k] += v
        rows.append({"text": text, "got": got, "ok": ok})
    n = len(TESTS)
    pct = {k: round(100 * v / n) for k, v in score.items()}
    total = round(100 * sum(score.values()) / (4 * n))
    return rows, pct, total, source


if __name__ == "__main__":
    rows, pct, total, source = run()
    print("parser source:", source)
    for r in rows:
        print(("OK  " if all(r["ok"].values()) else "MISS"), r["text"], "->", r["got"])
    print("per-field accuracy %:", pct, "| overall %:", total)
