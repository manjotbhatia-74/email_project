"""
Stage 1 (free version): same pipeline as ingest_classify.py, but classification
uses Google's Gemini API free tier instead of Anthropic.

Setup (Windows, Command Prompt):
    pip install google-genai psycopg2-binary
    set GEMINI_API_KEY=your-gemini-key        (key from https://aistudio.google.com/app/apikey)
    set PG_PASSWORD=your-postgres-password
    python ingest_classify_gemini.py sample_emails.csv
"""
import csv
import json
import os
import re
import sys
import time

import psycopg2
from google import genai
from google.genai import types
from psycopg2.extras import Json

# If you get a "model not found" error, open Google AI Studio, look at the
# model names it offers, and paste a current Flash model name here.
MODEL = "gemini-flash-latest"
CONFIDENCE_THRESHOLD = 0.70      # below this -> human review queue
PAUSE_SECONDS = 5                # free tier has per-minute limits, so go slowly

CATEGORIES = ["invoice", "order_query", "support", "sales_lead", "complaint", "spam", "other"]

# The "expert system" part: plain business rules, easy to read and change.
ROUTING = {
    "invoice": "finance",
    "order_query": "operations",
    "support": "support_team",
    "sales_lead": "sales",
    "complaint": "support_manager",
    "spam": "none",
    "other": "front_desk",
}

DB = dict(
    host="localhost",
    port=5432,
    dbname="email_automation",
    user="postgres",
    password="manjot",
)
client = genai.Client(api_key="AQ.Ab8RN6IBVRSf1RyCjaxf32gH3DfG9wfbu2t6sgUVrdgQWaYCHA")   # reads GEMINI_API_KEY from the environment


def clean(body: str) -> str:
    """Remove HTML tags, quoted replies (> lines) and signatures (after a '--' line)."""
    body = re.sub(r"<[^>]+>", " ", body)
    kept = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if stripped == "--":
            break
        kept.append(line)
    return re.sub(r"\s+", " ", " ".join(kept)).strip()


def classify(subject: str, body: str) -> dict:
    prompt = f"""You are an email triage assistant. Classify the email below.

Categories: {", ".join(CATEGORIES)}
Priority: 1 = urgent, 2 = normal, 3 = low.

Reply with ONLY a JSON object, no other text:
{{"category": "...", "priority": 1, "confidence": 0.0, "reason": "one short sentence"}}

Subject: {subject}
Body: {body[:3000]}"""

    text = None
    for attempt in range(3):             # retry if the free-tier rate limit is hit
        try:
            resp = client.models.generate_content(
                model=MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            text = resp.text
            break
        except Exception as e:
            if "429" in str(e) and attempt < 2:
                print("  rate limit hit, waiting 30 seconds...")
                time.sleep(30)
            else:
                raise

    match = re.search(r"\{.*\}", text, re.S)
    result = json.loads(match.group(0))

    # Validate the model output before trusting it
    if result.get("category") not in CATEGORIES:
        result["category"] = "other"
        result["confidence"] = 0.0
    result["priority"] = int(result.get("priority", 2))
    result["confidence"] = float(result.get("confidence", 0.0))
    return result


def decide(result: dict):
    """Apply rules: returns (status, assigned_to)."""
    if result["confidence"] < CONFIDENCE_THRESHOLD:
        return "needs_review", "human_reviewer"
    return "routed", ROUTING[result["category"]]


def main(csv_path: str):
    conn = psycopg2.connect(**DB)
    cur = conn.cursor()

    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                body_clean = clean(row["body"])
                result = classify(row["subject"], body_clean)
                status, assigned_to = decide(result)

                cur.execute(
                    """
                    INSERT INTO emails
                      (message_id, thread_id, sender, subject, body_clean, received_at,
                       category, priority, confidence, status, assigned_to)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (message_id) DO NOTHING
                    RETURNING id
                    """,
                    (
                        row["message_id"], row["thread_id"], row["sender"], row["subject"],
                        body_clean, row["received_at"], result["category"], result["priority"],
                        result["confidence"], status, assigned_to,
                    ),
                )
                inserted = cur.fetchone()
                if inserted is None:
                    print(f"skip (already saved): {row['message_id']}")
                    continue

                cur.execute(
                    "INSERT INTO audit_log (email_id, action, model_output) VALUES (%s, %s, %s)",
                    (inserted[0], "classified", Json(result)),
                )
                conn.commit()
                print(f"{row['message_id']}: {result['category']:12} "
                      f"conf={result['confidence']:.2f} -> {assigned_to} ({status})")

            except Exception as e:
                conn.rollback()
                print(f"error on {row.get('message_id')}: {e}")

            time.sleep(PAUSE_SECONDS)

    cur.close()
    conn.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "sample_emails.csv")
