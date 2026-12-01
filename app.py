"""Rizq AI - Surplus food donation platform with an AI/LLM API layer.
Run:  pip install -r requirements.txt   then   python app.py
Optional: set ANTHROPIC_API_KEY to switch the AI features from rule-based fallback to the LLM API."""
import math, os, sqlite3, time
from datetime import datetime
from functools import wraps
from flask import (Flask, g, jsonify, redirect, render_template, request, session, url_for, flash)
from werkzeug.security import check_password_hash, generate_password_hash

import ai, eval_data

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(BASE, "rizq.db"))
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")

RECIPIENTS = ("org", "person")   # organizations and individuals/families can both collect food
PERSON_MAX = 5                    # max quantity per request for an individual (keeps sharing fair)
PERSON_OPEN = 2                   # max open (pending/accepted) requests per individual

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('donor','org','person')), address TEXT, phone TEXT, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS offers(
  id INTEGER PRIMARY KEY AUTOINCREMENT, donor_id INTEGER NOT NULL REFERENCES users(id),
  title TEXT NOT NULL, category TEXT NOT NULL, quantity REAL NOT NULL, remaining REAL NOT NULL,
  unit TEXT NOT NULL, area TEXT NOT NULL, deadline TEXT NOT NULL, raw_text TEXT, advisory TEXT,
  created_at TEXT NOT NULL, pickup_note TEXT);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, offer_id INTEGER NOT NULL REFERENCES offers(id),
  org_id INTEGER NOT NULL REFERENCES users(id), qty REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected','collected')),
  created_at TEXT NOT NULL);
"""


def now():
    return ai.local_now()


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def init_db():
    con = sqlite3.connect(DB_PATH)
    row = con.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()
    if row and "'person'" not in row[0]:          # old database: widen the role check, keep all data
        con.executescript("""
            CREATE TABLE users_new(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, username TEXT UNIQUE NOT NULL,
              password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('donor','org','person')));
            INSERT INTO users_new SELECT id,name,username,password_hash,role FROM users;
            DROP TABLE users; ALTER TABLE users_new RENAME TO users;""")
    con.executescript(SCHEMA)
    for table, col, typ in (("users", "address", "TEXT"), ("users", "phone", "TEXT"), ("users", "lat", "REAL"),
                            ("users", "lng", "REAL"), ("offers", "pickup_note", "TEXT")):
        if col not in [r[1] for r in con.execute(f"PRAGMA table_info({table})")]:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    if not con.execute("SELECT 1 FROM users").fetchone() and os.environ.get("SEED_DEMO_DATA", "true").lower() in ("1", "true", "yes"):  # local demo data
        for name, user, role, addr, ph, la, ln in [("Demo Restaurant", "donor1", "donor", "Shop 12, Main Road, Latifabad Unit 7 (near the bank)", "0300-0000000", 25.4020, 68.3640),
                                                   ("Demo Welfare Trust", "org1", "org", None, None, None, None)]:
            con.execute("INSERT INTO users(name,username,password_hash,role,address,phone,lat,lng) VALUES(?,?,?,?,?,?,?,?)",
                        (name, user, generate_password_hash("demo123"), role, addr, ph, la, ln))
        n = now()
        from datetime import timedelta
        demo = [("Biryani", "cooked", 20, "plates", "Latifabad", 4), ("Bread, Rolls", "bakery", 15, "loaves", "Hirabad", 6),
                ("Fruit", "fruits_veg", 8, "boxes", "Qasimabad", 8)]
        for title, cat, q, unit, area, hrs in demo:
            offer = {"title": title, "category": cat, "deadline": iso(n + timedelta(hours=hrs))}
            con.execute("INSERT INTO offers(donor_id,title,category,quantity,remaining,unit,area,deadline,raw_text,advisory,created_at)"
                        " VALUES(1,?,?,?,?,?,?,?,?,?,?)",
                        (title, cat, q, q, unit, area, offer["deadline"], "(demo data)", ai.RULE_ADVICE[cat], iso(n)))
    # older demo databases: give the synthetic demo donor an address and pin (real donors set their own)
    con.execute("UPDATE users SET address=COALESCE(address,'Shop 12, Main Road, Latifabad Unit 7 (near the bank)'), phone=COALESCE(phone,'0300-0000000'),"
                " lat=COALESCE(lat,25.4020), lng=COALESCE(lng,68.3640) WHERE username='donor1' AND role='donor'")
    con.commit(); con.close()


def login_required(role=None):
    roles = (role,) if isinstance(role, str) else role
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            if "uid" not in session:
                return redirect(url_for("login"))
            if roles and session.get("role") not in roles:
                flash("That page is for " + ("donors" if roles == ("donor",) else "people who collect food") + " only.")
                return redirect(url_for("home"))
            return f(*a, **kw)
        return wrapper
    return deco


def active_offers(area=None, category=None):
    sql = "SELECT offers.*, users.name AS donor_name, users.lat AS lat, users.lng AS lng FROM offers JOIN users ON users.id=offers.donor_id WHERE remaining>0 AND deadline>?"
    args = [iso(now())]
    if area:
        sql += " AND offers.area=?"; args.append(area)
    if category:
        sql += " AND offers.category=?"; args.append(category)
    return [dict(r) for r in db().execute(sql + " ORDER BY offers.deadline ASC", args)]


def parse_pin(form):
    """Map pin from the form -> (lat, lng) or None."""
    try:
        la, ln = float(form.get("lat")), float(form.get("lng"))
    except (TypeError, ValueError):
        return None
    return (la, ln) if -90 <= la <= 90 and -180 <= ln <= 180 else None


def fmt(x):
    return int(x) if float(x) == int(x) else x


app.jinja_env.filters["fmt"] = fmt
app.jinja_env.globals.update(AREAS=ai.AREAS, CATEGORIES=ai.CATEGORIES, UNITS=ai.UNITS,
                             DISCLAIMER=ai.DISCLAIMER, llm_enabled=ai.llm_enabled)


# ------------------------------------------------------------------ auth
@app.route("/")
def home():
    if session.get("role") == "donor":
        return redirect(url_for("donor"))
    if session.get("role") in RECIPIENTS:
        return redirect(url_for("org"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name, user = request.form["name"].strip(), request.form["username"].strip().lower()
        pw, role = request.form["password"], request.form["role"]
        addr, phone = request.form.get("address", "").strip()[:160], request.form.get("phone", "").strip()[:30]
        if not name or not user or len(pw) < 6 or role not in ("donor", "org", "person"):
            flash("Fill all fields; password needs at least 6 characters.")
        elif role == "donor" and (len(addr) < 8 or len(phone) < 7 or not parse_pin(request.form)):
            flash("Donors must enter a pickup address, a phone number and place the pin on the map so recipients can find you.")
        elif db().execute("SELECT 1 FROM users WHERE username=?", (user,)).fetchone():
            flash("That username is taken.")
        else:
            pin = parse_pin(request.form) if role == "donor" else None
            db().execute("INSERT INTO users(name,username,password_hash,role,address,phone,lat,lng) VALUES(?,?,?,?,?,?,?,?)",
                         (name, user, generate_password_hash(pw), role, addr if role == "donor" else None,
                          phone if role == "donor" else None, pin[0] if pin else None, pin[1] if pin else None))
            db().commit()
            flash("Account created. Please log in.")
            return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE username=?", (request.form["username"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password_hash"], request.form["password"]):
            session.clear()
            session.update(uid=u["id"], role=u["role"], name=u["name"])
            return redirect(url_for("home"))
        flash("Wrong username or password.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ------------------------------------------------------------------ donor
@app.route("/donor")
@login_required("donor")
def donor():
    offers = [dict(o) for o in db().execute("SELECT * FROM offers WHERE donor_id=? ORDER BY id DESC", (session["uid"],))]
    n = iso(now())
    for o in offers:
        o["state"] = "expired" if o["deadline"] <= n and o["remaining"] > 0 else ("fully booked" if o["remaining"] <= 0 else "active")
        o["requests"] = [dict(r) for r in db().execute(
            "SELECT r.*, u.name AS org_name, u.role AS org_role FROM requests r JOIN users u ON u.id=r.org_id WHERE offer_id=? ORDER BY r.id DESC", (o["id"],))]
    profile = dict(db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone())
    return render_template("donor.html", offers=offers, profile=profile)


@app.route("/donor/profile", methods=["POST"])
@login_required("donor")
def donor_profile():
    name, addr, phone = (request.form.get(k, "").strip() for k in ("name", "address", "phone"))
    pin = parse_pin(request.form)
    if not name or len(addr) < 8 or len(phone) < 7 or not pin:
        flash("Enter the restaurant/kitchen name, a full pickup address, a phone number and place the pin on the map.")
    else:
        db().execute("UPDATE users SET name=?, address=?, phone=?, lat=?, lng=? WHERE id=?",
                     (name[:80], addr[:160], phone[:30], pin[0], pin[1], session["uid"]))
        db().commit(); session["name"] = name[:80]; flash("Pickup details saved.")
    return redirect(url_for("donor"))


@app.route("/donor/parse", methods=["POST"])
@login_required("donor")
def donor_parse():
    text = (request.get_json(silent=True) or {}).get("text", "").strip()
    if not text:
        return jsonify(error="Write your post first."), 400
    offer, warnings, source = ai.parse_post(text[:500])
    return jsonify(offer=offer, warnings=warnings, source=source)


@app.route("/donor/publish", methods=["POST"])
@login_required("donor")
def donor_publish():
    f = request.form
    clean, warns = ai.validate({"title": f.get("title"), "category": f.get("category"), "quantity": f.get("quantity"),
                                "unit": f.get("unit"), "area": f.get("area"), "deadline": f.get("deadline")}, now())
    if warns:                                    # server-side check: never trust the form or the AI
        flash(" ".join(warns))
        return redirect(url_for("donor"))
    me = db().execute("SELECT address, lat FROM users WHERE id=?", (session["uid"],)).fetchone()
    if not me["address"] or me["lat"] is None:
        flash("Add your pickup address and map pin first (My pickup details), then publish.")
        return redirect(url_for("donor"))
    note = ai.advisory(clean)
    db().execute("INSERT INTO offers(donor_id,title,category,quantity,remaining,unit,area,deadline,raw_text,advisory,created_at,pickup_note)"
                 " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (session["uid"], clean["title"], clean["category"], clean["quantity"], clean["quantity"], clean["unit"],
                  clean["area"], clean["deadline"], f.get("raw_text", "")[:500], note, iso(now()), f.get("pickup_note", "").strip()[:120]))
    db().commit()
    flash("Offer published.")
    return redirect(url_for("donor"))


@app.route("/donor/request/<int:rid>/<action>", methods=["POST"])
@login_required("donor")
def donor_request(rid, action):
    d = db()
    d.execute("BEGIN IMMEDIATE")
    r = d.execute("SELECT r.*, o.donor_id, o.remaining, o.deadline FROM requests r JOIN offers o ON o.id=r.offer_id WHERE r.id=?", (rid,)).fetchone()
    msg = "Not allowed."
    if r and r["donor_id"] == session["uid"]:
        if action == "accept" and r["status"] == "pending":
            if r["deadline"] <= iso(now()):
                msg = "This offer has expired."
            elif r["qty"] > r["remaining"]:
                msg = f"Only {fmt(r['remaining'])} left - cannot accept {fmt(r['qty'])}."
            else:
                d.execute("UPDATE offers SET remaining=remaining-? WHERE id=?", (r["qty"], r["offer_id"]))
                d.execute("UPDATE requests SET status='accepted' WHERE id=?", (rid,)); msg = "Request accepted."
        elif action == "reject" and r["status"] == "pending":
            d.execute("UPDATE requests SET status='rejected' WHERE id=?", (rid,)); msg = "Request rejected."
        elif action == "collected" and r["status"] == "accepted":
            d.execute("UPDATE requests SET status='collected' WHERE id=?", (rid,)); msg = "Marked as collected."
    d.commit()
    flash(msg)
    return redirect(url_for("donor"))


# ------------------------------------------------------------------ organization
@app.route("/org")
@login_required(RECIPIENTS)
def org():
    area, cat = request.args.get("area") or None, request.args.get("category") or None
    mine = [dict(r) for r in db().execute(
        "SELECT r.*, o.title, o.unit, o.area, o.pickup_note, o.deadline, d.name AS donor_name, d.address, d.phone "
        "FROM requests r JOIN offers o ON o.id=r.offer_id JOIN users d ON d.id=o.donor_id WHERE r.org_id=? ORDER BY r.id DESC",
        (session["uid"],))]
    cap = PERSON_MAX if session["role"] == "person" else None
    offers = active_offers(area, cat)
    by_donor = {}                      # one pin per restaurant, listing all its active offers
    for o in offers:
        if o["lat"] is None:
            continue
        pin = by_donor.setdefault(o["donor_id"], {"name": o["donor_name"], "lat": o["lat"], "lng": o["lng"], "offers": []})
        pin["offers"].append({"id": o["id"], "title": o["title"], "left": fmt(o["remaining"]), "unit": o["unit"], "by": o["deadline"][11:16]})
    pins = list(by_donor.values())
    return render_template("org.html", offers=offers, pins=pins, mine=mine, area=area, cat=cat, cap=cap, open_max=PERSON_OPEN)


@app.route("/org/request", methods=["POST"])
@login_required(RECIPIENTS)
def org_request():
    try:
        oid, qty = int(request.form["offer_id"]), float(request.form["qty"])
    except (KeyError, ValueError):
        flash("Enter a valid quantity."); return redirect(url_for("org"))
    if not math.isfinite(qty):
        flash("Enter a valid quantity."); return redirect(url_for("org"))
    o = db().execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()
    if session["role"] == "person":
        open_n = db().execute("SELECT COUNT(*) FROM requests WHERE org_id=? AND status IN ('pending','accepted')",
                              (session["uid"],)).fetchone()[0]
        if qty > PERSON_MAX:
            flash(f"Individuals can request up to {PERSON_MAX} per request so more people can be served."); return redirect(url_for("org"))
        if open_n >= PERSON_OPEN:
            flash(f"You already have {PERSON_OPEN} open requests. Wait for the donor's reply or collect first."); return redirect(url_for("org"))
    if not o or o["deadline"] <= iso(now()):
        flash("That offer is no longer available.")
    elif qty <= 0 or qty > o["remaining"]:
        flash(f"Request must be between 1 and {fmt(o['remaining'])} {o['unit']} (the remaining quantity).")
    else:
        db().execute("INSERT INTO requests(offer_id,org_id,qty,created_at) VALUES(?,?,?,?)", (oid, session["uid"], qty, iso(now())))
        db().commit(); flash("Request sent to the donor.")
    return redirect(url_for("org"))


@app.route("/org/chat", methods=["POST"])
@login_required(RECIPIENTS)
def org_chat():
    q = (request.get_json(silent=True) or {}).get("question", "").strip()[:300]
    if not q:
        return jsonify(error="Ask a question."), 400
    answer, source = ai.chat_answer(q, active_offers())
    return jsonify(answer=answer, source=source)


# ------------------------------------------------------------------ evaluation
_eval_cache = {}


@app.route("/eval")
@login_required()
def evaluation():
    if time.time() - _eval_cache.get("t", 0) > 600:          # cache 10 min: each run = 18 LLM calls when a key is set
        _eval_cache.update(t=time.time(), res=eval_data.run())
    rows, pct, total, source = _eval_cache["res"]
    return render_template("eval.html", rows=rows, pct=pct, total=total, source=source, n=len(rows))


init_db()
if __name__ == "__main__":
    app.run(debug=True)