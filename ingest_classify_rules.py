"""
Stage 1 (no API needed): same pipeline, but classification uses keyword rules.
Later you can swap classify() for an LLM call without touching anything else.

Run in Command Prompt:
    cd C:\\email_project
    python ingest_classify_rules.py sample_emails.csv
Needs only:  pip install psycopg2-binary
"""
import csv
import os
import re
import sys

import psycopg2
from psycopg2.extras import Json

# Type your PostgreSQL password here (or set the PG_PASSWORD variable).
PG_PASSWORD = os.environ.get("PG_PASSWORD", "manjot")

CONFIDENCE_THRESHOLD = 0.70      # below this -> human review queue

KEYWORDS = {
    "invoice": ["invoice", "payment due", "amount due", "purchase order", "gst", "bill no", "inv-"],
    "order_query": ["order", "tracking", "shipment", "delivery", "delivered", "dispatched",
                    "not arrived", "replacement", "wrong item"],
    "support": ["log in", "login", "password", "unable", "not working", "error", "portal", "help"],
    "sales_lead": ["quote", "pricing", "price", "interested", "proposal", "workshop",
                   "demo", "training programme"],
    "complaint": ["terrible", "disappointed", "unacceptable", "refund", "complaint",
                  "worst", "consumer forum", "delayed", "angry"],
    "spam": ["lottery", "you have won", "prize", "click here", "bank details",
             "congratulations", "claim your"],
}

ROUTING = {
    "invoice": "finance",
    "order_query": "operations",
    "support": "support_team",
    "sales_lead": "sales",
    "complaint": "support_manager",
    "spam": "none",
    "other": "front_desk",
}

URGENT_WORDS = ["urgent", "asap", "immediately", "this week", "deadline", "consumer forum"]

DB = dict(host="localhost", port=5432, dbname="email_automation",
          user="postgres", password=PG_PASSWORD)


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
    text = f"{subject} {body}".lower()
    scores = {cat: sum(1 for kw in kws if kw in text) for cat, kws in KEYWORDS.items()}
    best = max(scores, key=scores.get)
    hits = scores[best]
    tied = sum(1 for s in scores.values() if s == hits) > 1

    if hits == 0:
        category, confidence = "other", 0.30
    else:
        category = best
        confidence = min(0.95, 0.55 + 0.15 * hits)
        if tied:
            confidence = 0.50          # ambiguous -> will go to human review

    if any(w in text for w in URGENT_WORDS) or category == "complaint":
        priority = 1
    elif category == "spam":
        priority = 3
    else:
        priority = 2

    return {"category": category, "priority": priority, "confidence": round(confidence, 2),
            "reason": f"{hits} keyword match(es)", "scores": scores}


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
                    (inserted[0], "classified_rules", Json(result)),
                )
                conn.commit()
                print(f"{row['message_id']}: {result['category']:12} "
                      f"conf={result['confidence']:.2f} -> {assigned_to} ({status})")

            except Exception as e:
                conn.rollback()
                print(f"error on {row.get('message_id')}: {e}")

    cur.close()
    conn.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "sample_emails.csv")
