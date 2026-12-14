"""
Stage 3: create draft replies (template-based, no API needed) for routed emails,
save them in reply_drafts, and let a human approve them.

Usage (Command Prompt, in your project folder):
    python draft_replies.py                       create drafts for emails that have none
    python draft_replies.py list                  show drafts waiting for approval
    python draft_replies.py approve 3 "Your Name" approve draft number 3

Needs only:  pip install psycopg2-binary
Nothing is ever sent automatically. Sending comes later, after approval.
"""
import os
import sys

import psycopg2
from psycopg2.extras import Json

# Type your PostgreSQL password here (or set the PG_PASSWORD variable).
PG_PASSWORD = os.environ.get("PG_PASSWORD", "manjot")

COMPANY = "Manjot Kaur Bhatia"        # used in the sign-off
RESPONSE_TIME = "1 business day"     # promise only what your team can keep

DB = dict(host="localhost", port=5432, dbname="email_automation",
          user="postgres", password=PG_PASSWORD)

# These categories never get an automatic draft: a human should look at them.
NO_DRAFT = {"spam", "other"}


def make_draft(category: str, fields: dict):
    """Return the draft text for a category, or None if no draft should be made."""
    sign = f"\n\nRegards,\n{COMPANY}"

    if category == "invoice":
        inv = fields.get("invoice_number")
        amt = fields.get("amount")
        due = fields.get("due_date")
        what = f"invoice {inv}" if inv else "your invoice"
        if amt:
            what += f" for Rs {int(float(amt)):,}"
        due_text = f" (due {due})" if due else ""
        return (f"Hello,\n\nThank you for sending {what}. We have received it and passed it "
                f"to our finance team{due_text}. You will receive a confirmation once it "
                f"has been processed." + sign)

    if category == "order_query":
        oid = fields.get("order_id")
        if oid:
            return (f"Hello,\n\nThank you for contacting us about order #{oid}. We are "
                    f"checking it with our operations team and will update you within "
                    f"{RESPONSE_TIME}." + sign)
        return ("Hello,\n\nThank you for contacting us. Could you please reply with your "
                "order number so we can check its status for you?" + sign)

    if category == "support":
        return (f"Hello,\n\nSorry you are having trouble. Our support team has received your "
                f"request and will contact you within {RESPONSE_TIME}. To help us fix it "
                f"faster, please reply with the exact error message or a screenshot." + sign)

    if category == "sales_lead":
        return ("Hello,\n\nThank you for your interest. Our sales team will get back to you "
                "with details. To prepare an accurate quote, could you please confirm the "
                "number of participants, your preferred dates and the location?" + sign)

    if category == "complaint":
        return (f"Hello,\n\nWe are sorry for the trouble you have faced and we take your "
                f"message seriously. We have escalated it to our support manager, who will "
                f"contact you within {RESPONSE_TIME}." + sign)

    return None


def create_drafts(conn):
    cur = conn.cursor()
    cur.execute(
        """
        SELECT e.id, e.message_id, e.category
        FROM emails e
        WHERE e.status = 'routed'
          AND NOT EXISTS (SELECT 1 FROM reply_drafts d WHERE d.email_id = e.id)
        ORDER BY e.id
        """
    )
    emails = cur.fetchall()
    print(f"{len(emails)} routed email(s) without a draft\n")

    for email_id, message_id, category in emails:
        if category in NO_DRAFT:
            print(f"{message_id} [{category}]: no draft (needs a human)")
            continue

        cur.execute("SELECT field_name, field_value FROM extracted_fields WHERE email_id = %s",
                    (email_id,))
        fields = dict(cur.fetchall())
        text = make_draft(category, fields)
        if text is None:
            continue

        cur.execute("INSERT INTO reply_drafts (email_id, draft_text) VALUES (%s, %s) RETURNING id",
                    (email_id, text))
        draft_id = cur.fetchone()[0]
        cur.execute("INSERT INTO audit_log (email_id, action, model_output) VALUES (%s, %s, %s)",
                    (email_id, "draft_created", Json({"draft_id": draft_id, "category": category})))
        conn.commit()
        print(f"{message_id} [{category}]: draft #{draft_id} created")
    cur.close()


def list_drafts(conn):
    cur = conn.cursor()
    cur.execute(
        """
        SELECT d.id, e.sender, e.subject, d.draft_text
        FROM reply_drafts d JOIN emails e ON e.id = d.email_id
        WHERE d.approved_by IS NULL
        ORDER BY d.id
        """
    )
    rows = cur.fetchall()
    if not rows:
        print("No drafts waiting for approval.")
    for draft_id, sender, subject, text in rows:
        print("=" * 60)
        print(f"Draft #{draft_id}   To: {sender}   Re: {subject}\n")
        print(text)
    cur.close()


def approve(conn, draft_id: int, who: str):
    cur = conn.cursor()
    cur.execute("UPDATE reply_drafts SET approved_by = %s WHERE id = %s AND approved_by IS NULL "
                "RETURNING email_id", (who, draft_id))
    row = cur.fetchone()
    if row is None:
        print(f"Draft #{draft_id} not found or already approved.")
    else:
        cur.execute("INSERT INTO audit_log (email_id, action, model_output) VALUES (%s, %s, %s)",
                    (row[0], "draft_approved", Json({"draft_id": draft_id, "approved_by": who})))
        conn.commit()
        print(f"Draft #{draft_id} approved by {who}. (Not sent: sending is a separate step.)")
    cur.close()


if __name__ == "__main__":
    conn = psycopg2.connect(**DB)
    args = sys.argv[1:]
    if not args:
        create_drafts(conn)
    elif args[0] == "list":
        list_drafts(conn)
    elif args[0] == "approve" and len(args) >= 3:
        approve(conn, int(args[1]), args[2])
    else:
        print('Usage: python draft_replies.py | list | approve <id> "<your name>"')
    conn.close()
