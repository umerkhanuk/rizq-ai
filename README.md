# Rizq AI - Surplus Food Assistant (Artificial Intelligence course project)

Donors post surplus food in plain language; an LLM API turns the post into a structured offer.
Recipients (organizations, or individuals/families) browse offers, ask a chatbot, and request quantities.

## Run
    pip install -r requirements.txt
    python app.py            # open http://127.0.0.1:5000
Demo logins: `donor1` / `demo123` (donor), `org1` / `demo123` (organization).

### Turn on the real LLM API (optional)
    set ANTHROPIC_API_KEY=your-key        (Windows)   |   export ANTHROPIC_API_KEY=your-key   (Linux/Mac)
    # optional: RIZQ_MODEL=claude-haiku-5-5
Without a key, or if the API call fails, every AI feature uses a rule-based fallback, so the demo never stops.
The key is read on the server only. Never put it in HTML/JS or on GitHub.

## AI features (where the API is used)
| Feature | Input -> Output | Code |
|---|---|---|
| Post parsing | "20 plates biryani, 11 pm tak, Latifabad" -> JSON offer | `ai.parse_post` |
| Chatbot | question + active offers from DB -> grounded answer | `ai.chat_answer` |
| Handling advisory | offer -> short tip (never a safety claim) | `ai.advisory` |

Safeguards: AI output is validated (`ai.validate`) and re-validated on the server at publish time; the donor reviews
the preview before publishing; the chatbot only sees active offers from the database; the advisory always shows the
disclaimer that Rizq does not certify food safety.

## Restaurant name, address and pickup
Donors register with a restaurant/kitchen name, pickup address and phone (editable under "My pickup details"). Recipients see the
restaurant name and area on every offer; the full address text, phone and optional pickup note appear only after the donor accepts
the request. Every donor also places a map pin (Leaflet + OpenStreetMap, no API key; needs internet to load map tiles). Recipients see the restaurant name
and the pin on every offer from the start (map + 'Open in Google Maps' directions link). The pin is public, so home kitchens should pin a nearby landmark.

## Workflow
1. Donor writes a post -> "Understand with AI" -> reviews/edits the preview -> Publish.
2. Organization or individual filters offers or asks the chatbot -> requests a quantity (cannot exceed remaining; individuals are also capped at 5 per request and 2 open requests, no documents asked).
3. Donor accepts or rejects (accept re-checks remaining quantity and reduces it) -> marks collected.
4. Offers past their deadline are shown as expired and hidden from organizations.

## Evaluation
`python eval_data.py` (or the in-app "AI evaluation" page) parses 18 test posts and reports accuracy per field.
Run it once with the fallback and once with an API key, and put both results in your report.
Note: the first 15 posts were written together with the fallback parser, so its score there is optimistic.

## Files
`app.py` routes + database (SQLite) | `ai.py` all AI code | `eval_data.py` test posts | `templates/`, `static/` UI

## Scope / limits
Predefined areas, synthetic data, no maps, no notifications, no admin panel (organizations are not approved by an admin
in this version), no food-safety verification.

## Production deployment (Render)

A `render.yaml` Blueprint is included. It configures Gunicorn, a persistent disk for SQLite, a generated Flask secret, and disables synthetic demo accounts in production. Deploy the repository to Render and provide `ANTHROPIC_API_KEY` as a secret environment variable if you want the LLM features enabled. Without that key, the built-in rule-based fallback remains available.

For local development, install dependencies with `pip install -r requirements.txt` and run `python app.py`. Local demo accounts are seeded by default; set `SEED_DEMO_DATA=false` to disable them.

The production SQLite file is stored at `/var/data/rizq.db` through `DATABASE_PATH`. Keep the service to one running instance when using SQLite; use a managed database such as PostgreSQL before scaling to multiple instances.
