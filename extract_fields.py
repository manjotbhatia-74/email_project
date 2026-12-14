"""
Stage 2: read emails already saved in PostgreSQL, extract useful fields with
regular expressions, and save them into the extracted_fields table.
No API needed.

Run (after ingest_classify_rules.py has filled the emails table):
    python extract_fields.py
Needs only:  pip install psycopg2-binary
"""
import os
import re

import psycopg2

# Type your PostgreSQL password here (or set the PG_PASSWORD variable).
PG_PASSWORD = os.environ.get("PG_PASSWORD", "manjot")

DB = dict(host="localhost", port=5432, dbname="email_automation",
          user="postgres", password=PG_PASSWORD)

MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
DATE = rf"\d{{1,2}}\s+{MONTH}\.?(?:,?\s+\d{{4}})?"

PATTERNS = {
    # field_name: (regex, confidence)
    "invoice_number": (r"\b(INV[-/]?\d+)\b", 0.95),
    "amount": (r"(?:Rs\.?|INR|\u20b9)\s*([\d,]+(?:\.\d{1,2})?)", 0.90),
    "due_date": (rf"due\s+(?:on\s+|by\s+)?({DATE})", 0.90),
    "order_id": (r"order\s*(?:no\.?|number|id)?\s*[:#\-]?\s*#?\s*(\d{4,})", 0.90),
    "phone": (r"(?<!\d)((?:\+91[\s-]?)?[6-9]\d{9})(?!\d)", 0.80),
}


def extract(subject: str, body: str):
    """Return a list of (field_name, value, confidence)."""
    text = f"{body} {subject}"
    found = []
    seen_values = set()

    for field, (pattern, conf) in PATTERNS.items():
        m = re.search(pattern, text, re.I)
        if m:
            value = m.group(1).strip().rstrip(".")
            if field == "amount":
                value = value.replace(",", "")
            found.append((field, value, conf))
            seen_values.add(value.lower())

    # Other dates mentioned in the body (not already captured as the due date)
    for d in re.findall(DATE, body, re.I):
        d = d.strip()
        if d.lower() not in seen_values:
            found.append(("date_mentioned", d, 0.70))
            seen_values.add(d.lower())

    return found


def main():
    conn = psycopg2.connect(**DB)
    cur = conn.cursor()

    # Only emails that have no extracted fields yet
    cur.execute(
        """
        SELECT e.id, e.message_id, e.category, e.subject, e.body_clean
        FROM emails e
        WHERE NOT EXISTS (SELECT 1 FROM extracted_fields x WHERE x.email_id = e.id)
        ORDER BY e.id
        """
    )
    rows = cur.fetchall()
    print(f"{len(rows)} email(s) to process\n")

    for email_id, message_id, category, subject, body in rows:
        fields = extract(subject or "", body or "")
        for name, value, conf in fields:
            cur.execute(
                "INSERT INTO extracted_fields (email_id, field_name, field_value, confidence) "
                "VALUES (%s, %s, %s, %s)",
                (email_id, name, value, conf),
            )
        conn.commit()
        summary = ", ".join(f"{n}={v}" for n, v, _ in fields) or "nothing found"
        print(f"{message_id} [{category}]: {summary}")

    cur.close()
    conn.close()


if __name__ == "__main__":
    main()
