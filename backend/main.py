import os
import io
import csv
import re
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from fastapi import FastAPI, UploadFile, File, Form, Query, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .db import get_db, init_db
from .parser import parse_superu_ticket, parse_html_email, extract_text_from_pdf, extract_immediate_discounts
from .demo_data import generate_demo_tickets, clear_demo_tickets, clear_all_tickets
from .gmail_sync import (
    SYNC_STATE,
    test_imap_connection,
    start_background_sync
)

app = FastAPI(title="Super U Ticket Manager", version="1.0.0")

# Allow local machine, local network LAN, and OrbStack domains
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|.*\.local|.*\.orb\.local|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

def backfill_ticket_discounts():
    """Backfill immediate discounts and refresh truncated raw_text from archived PDFs."""
    conn = get_db()
    cursor = conn.cursor()
    uploads_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")

    try:
        cursor.execute("""
            SELECT id, source_filename, discounts_total, raw_text
            FROM tickets
            WHERE COALESCE(discounts_total, 0) = 0
               OR (length(raw_text) >= 3995 AND length(raw_text) <= 4000)
        """)
        rows = cursor.fetchall()

        for r in rows:
            raw_text = r["raw_text"] or ""
            updated_raw_text = None

            if 3995 <= len(raw_text) <= 4000 and r["source_filename"]:
                pdf_path = os.path.join(uploads_dir, r["source_filename"])
                if os.path.exists(pdf_path) and pdf_path.lower().endswith(".pdf"):
                    pdf_text = extract_text_from_pdf(pdf_path)
                    norm_text = "\n".join(line.strip() for line in pdf_text.splitlines() if line.strip())
                    if len(norm_text) > len(raw_text):
                        raw_text = norm_text[:12000]
                        updated_raw_text = raw_text

            disc_total = extract_immediate_discounts(raw_text)["total"]
            if disc_total > 0 and (r["discounts_total"] or 0.0) == 0.0:
                if updated_raw_text is not None:
                    cursor.execute(
                        "UPDATE tickets SET discounts_total = ?, raw_text = ? WHERE id = ?",
                        (disc_total, updated_raw_text, r["id"])
                    )
                else:
                    cursor.execute(
                        "UPDATE tickets SET discounts_total = ? WHERE id = ?",
                        (disc_total, r["id"])
                    )
            elif updated_raw_text is not None:
                cursor.execute(
                    "UPDATE tickets SET raw_text = ? WHERE id = ?",
                    (updated_raw_text, r["id"])
                )

        conn.commit()
    except Exception as e:
        print(f"Discount backfill error: {e}")
    finally:
        conn.close()

def reparse_all_tickets_if_needed():
    """One-time migration to re-parse all tickets with parser v2 (fixes multi-line qty & pack-size bugs)."""
    PARSER_VERSION = "2"
    conn = get_db()
    cursor = conn.cursor()
    uploads_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")

    try:
        cursor.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
        cursor.execute("SELECT value FROM app_meta WHERE key = 'parser_version'")
        meta_row = cursor.fetchone()
        if meta_row and meta_row["value"] == PARSER_VERSION:
            return

        cursor.execute("SELECT id, source_filename, source_type, raw_text, date FROM tickets ORDER BY id ASC")
        rows = cursor.fetchall()

        for r in rows:
            fn = r["source_filename"] or ""
            txt = r["raw_text"] or ""
            pdf_path = os.path.join(uploads_dir, fn) if fn else ""
            if pdf_path and os.path.exists(pdf_path) and fn.lower().endswith(".pdf"):
                extracted = extract_text_from_pdf(pdf_path)
                if extracted.strip():
                    txt = extracted

            parsed = parse_superu_ticket(txt, source_type=r["source_type"] or "gmail_imap", source_filename=fn)
            if not parsed or not parsed.get("items"):
                continue

            cursor.execute("""
                UPDATE tickets
                SET items_count = ?, discounts_total = ?, loyalty_earned = ?, loyalty_balance = ?, raw_text = ?
                WHERE id = ?
            """, (
                parsed["items_count"],
                parsed["discounts_total"],
                parsed["loyalty_earned"],
                parsed["loyalty_balance"],
                parsed["raw_text"],
                r["id"]
            ))

            cursor.execute("DELETE FROM ticket_items WHERE ticket_id = ?", (r["id"],))
            for it in parsed["items"]:
                cursor.execute("""
                    INSERT INTO ticket_items (
                        ticket_id, line_number, raw_name, clean_name, category,
                        quantity, unit_price, total_price, discount, unit_measure, date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    r["id"],
                    it["line_number"],
                    it["raw_name"],
                    it["clean_name"],
                    it["category"],
                    it["quantity"],
                    it["unit_price"],
                    it["total_price"],
                    it["discount"],
                    it["unit_measure"],
                    r["date"] or it["date"]
                ))

        cursor.execute("""
            INSERT INTO app_meta (key, value) VALUES ('parser_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (PARSER_VERSION,))
        conn.commit()
        print(f"Parser v{PARSER_VERSION} migration completed on {len(rows)} tickets.")
    except Exception as e:
        print(f"Parser migration error: {e}")
    finally:
        conn.close()

@app.on_event("startup")
def startup_event():
    init_db()
    reparse_all_tickets_if_needed()
    backfill_ticket_discounts()

# Models
class IMAPCredentials(BaseModel):
    user: str
    password: Optional[str] = ""
    server: Optional[str] = "imap.gmail.com"
    port: Optional[int] = 993
    search_query: Optional[str] = 'coursesu OR "Super U" OR "ticket de caisse"'
    full_rescan: Optional[bool] = False

# --- DASHBOARD STATS ---
@app.get("/api/dashboard/stats")
def get_dashboard_stats(
    period: str = "all",
    year: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    article: Optional[str] = None
):
    conn = get_db()
    cursor = conn.cursor()

    # Determine date range
    now = datetime.now()
    if year and year != "all" and year.strip() != "":
        start = f"{year.strip()}-01-01 00:00:00"
        end = f"{year.strip()}-12-31 23:59:59"
    elif period == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0).strftime("%Y-%m-%d %H:%M:%S")
        end = now.strftime("%Y-%m-%d %H:%M:%S")
    elif period == "3months":
        start = (now - timedelta(days=90)).strftime("%Y-%m-%d 00:00:00")
        end = now.strftime("%Y-%m-%d %H:%M:%S")
    elif period == "year":
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0).strftime("%Y-%m-%d %H:%M:%S")
        end = now.strftime("%Y-%m-%d %H:%M:%S")
    elif start_date and end_date:
        start = f"{start_date} 00:00:00"
        end = f"{end_date} 23:59:59"
    else:
        start = "1970-01-01 00:00:00"
        end = "2099-12-31 23:59:59"

    # Distinct years for the dropdown menu
    cursor.execute("SELECT DISTINCT strftime('%Y', date) as yr FROM tickets WHERE yr IS NOT NULL AND yr != '' ORDER BY yr DESC")
    available_years = [r["yr"] for r in cursor.fetchall() if r["yr"]]

    # Summary metrics
    cursor.execute("""
        SELECT 
            COUNT(*) as total_tickets,
            COALESCE(SUM(total_amount), 0.0) as total_spent,
            COALESCE(AVG(total_amount), 0.0) as avg_ticket,
            COALESCE(SUM(discounts_total), 0.0) as total_discounts,
            COALESCE(SUM(loyalty_earned), 0.0) as total_loyalty_earned,
            COALESCE(SUM(items_count), 0) as total_items_count
        FROM tickets
        WHERE date >= ? AND date <= ?
    """, (start, end))
    summary_row = cursor.fetchone()

    total_spent = round(summary_row["total_spent"], 2)
    total_tickets = summary_row["total_tickets"]
    avg_ticket = round(summary_row["avg_ticket"], 2)
    total_discounts = round(summary_row["total_discounts"], 2)
    total_loyalty = round(summary_row["total_loyalty_earned"], 2)
    total_items = summary_row["total_items_count"]

    # Monthly spending trend
    cursor.execute("""
        SELECT 
            strftime('%Y-%m', date) as month_key,
            SUM(total_amount) as amount,
            COUNT(*) as tickets_count,
            SUM(discounts_total) as discounts
        FROM tickets
        WHERE date >= ? AND date <= ?
        GROUP BY month_key
        ORDER BY month_key ASC
    """, (start, end))
    monthly_rows = cursor.fetchall()
    monthly_trend = [
        {
            "month": r["month_key"],
            "amount": round(r["amount"], 2),
            "tickets_count": r["tickets_count"],
            "discounts": round(r["discounts"], 2)
        }
        for r in monthly_rows
    ]

    # Category breakdown
    cursor.execute("""
        SELECT 
            category,
            SUM(total_price) as amount,
            COUNT(*) as count
        FROM ticket_items
        WHERE date >= ? AND date <= ?
        GROUP BY category
        ORDER BY amount DESC
    """, (start, end))
    cat_rows = cursor.fetchall()
    categories_breakdown = [
        {
            "category": r["category"],
            "amount": round(r["amount"], 2),
            "count": r["count"],
            "percentage": round((r["amount"] / total_spent * 100), 1) if total_spent > 0 else 0
        }
        for r in cat_rows
    ]

    # Store breakdown
    cursor.execute("""
        SELECT 
            store_name,
            COUNT(*) as visits,
            SUM(total_amount) as total_spent
        FROM tickets
        WHERE date >= ? AND date <= ?
        GROUP BY store_name
        ORDER BY visits DESC
        LIMIT 5
    """, (start, end))
    store_rows = cursor.fetchall()
    stores_summary = [
        {"store_name": r["store_name"], "visits": r["visits"], "spent": round(r["total_spent"], 2)}
        for r in store_rows
    ]

    # Top 5 most spent products
    cursor.execute("""
        SELECT 
            clean_name,
            category,
            SUM(total_price) as total_spent,
            SUM(quantity) as total_quantity,
            AVG(unit_price) as avg_unit_price
        FROM ticket_items
        WHERE date >= ? AND date <= ?
        GROUP BY clean_name
        ORDER BY total_spent DESC
        LIMIT 5
    """, (start, end))
    top_prod_rows = cursor.fetchall()
    top_products = [
        {
            "name": r["clean_name"],
            "category": r["category"],
            "total_spent": round(r["total_spent"], 2),
            "total_quantity": round(r["total_quantity"], 1),
            "avg_unit_price": round(r["avg_unit_price"], 2)
        }
        for r in top_prod_rows
    ]

    # Article search in dashboard
    article_results = []
    if article and article.strip():
        cursor.execute("""
            SELECT 
                clean_name,
                category,
                COUNT(*) as purchase_count,
                SUM(quantity) as total_quantity,
                SUM(total_price) as total_spent,
                MIN(unit_price) as min_price,
                MAX(unit_price) as max_price,
                AVG(unit_price) as avg_price,
                unit_measure
            FROM ticket_items
            WHERE clean_name LIKE ? AND date >= ? AND date <= ?
            GROUP BY clean_name
            ORDER BY purchase_count DESC
            LIMIT 12
        """, (f"%{article.strip()}%", start, end))
        for r in cursor.fetchall():
            cursor.execute("SELECT unit_price FROM ticket_items WHERE clean_name = ? ORDER BY date DESC LIMIT 1", (r["clean_name"],))
            lp = cursor.fetchone()
            cursor.execute("SELECT unit_price FROM ticket_items WHERE clean_name = ? ORDER BY date ASC LIMIT 1", (r["clean_name"],))
            fp = cursor.fetchone()
            first_p = fp[0] if fp else r["avg_price"]
            last_p = lp[0] if lp else r["avg_price"]
            pct = round(((last_p - first_p) / first_p * 100), 1) if first_p > 0 else 0.0

            article_results.append({
                "name": r["clean_name"],
                "category": r["category"],
                "purchase_count": r["purchase_count"],
                "total_quantity": round(r["total_quantity"], 1),
                "total_spent": round(r["total_spent"], 2),
                "min_price": round(r["min_price"], 2),
                "max_price": round(r["max_price"], 2),
                "avg_price": round(r["avg_price"], 2),
                "current_price": round(last_p, 2),
                "first_price": round(first_p, 2),
                "price_change_pct": pct,
                "unit_measure": r["unit_measure"]
            })

    # Latest synchronized Carte U balance across all tickets
    cursor.execute("""
        SELECT id, date, loyalty_balance, loyalty_earned, store_name
        FROM tickets
        WHERE loyalty_balance IS NOT NULL
        ORDER BY date DESC, id DESC
        LIMIT 1
    """)
    latest_loyalty_row = cursor.fetchone()
    loyalty_balance = round(latest_loyalty_row["loyalty_balance"], 2) if latest_loyalty_row else None
    loyalty_balance_date = latest_loyalty_row["date"] if latest_loyalty_row else None
    loyalty_balance_ticket_id = latest_loyalty_row["id"] if latest_loyalty_row else None
    loyalty_last_earned = round(latest_loyalty_row["loyalty_earned"] or 0.0, 2) if latest_loyalty_row else 0.0

    conn.close()

    return {
        "period": period,
        "selected_year": year or "all",
        "available_years": available_years,
        "total_spent": total_spent,
        "total_tickets": total_tickets,
        "avg_ticket": avg_ticket,
        "total_discounts": total_discounts,
        "total_loyalty": total_loyalty,
        "loyalty_balance": loyalty_balance,
        "loyalty_balance_date": loyalty_balance_date,
        "loyalty_balance_ticket_id": loyalty_balance_ticket_id,
        "loyalty_last_earned": loyalty_last_earned,
        "total_items": total_items,
        "monthly_trend": monthly_trend,
        "categories_breakdown": categories_breakdown,
        "stores_summary": stores_summary,
        "top_products": top_products,
        "article_search": article or "",
        "article_results": article_results
    }


# --- CARTE U LOYALTY HISTORY ---
@app.get("/api/loyalty/history")
def get_loyalty_history():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, date, store_name, ticket_number, total_amount, loyalty_earned, loyalty_balance, raw_text
        FROM tickets
        ORDER BY date ASC, id ASC
    """)
    rows = cursor.fetchall()
    conn.close()

    earned_re = re.compile(r"VOS\s+€?\s*CARTE\s+U\s+GAGNES\s*:\s*([0-9]+[,\.][0-9]{2})", re.I)
    used_re = re.compile(r"VOS\s+€?\s*CARTE\s+U\s+UTILISES\s*:\s*([0-9]+[,\.][0-9]{2})", re.I)
    prec_re = re.compile(r"VOTRE\s+SOLDE\s+€?\s*CARTE\s+U\s+PRECEDENT\s*:\s*([0-9]+[,\.][0-9]{2})", re.I)
    block_re = re.compile(r"\*+\s*VOS\s+€?\s*CARTE\s+U\s+GAGNES\s*\*+\s*\n(.*?)(?:\n\*{5,}|\Z)", re.I | re.S)
    detail_line_re = re.compile(r"^(.+?)\s+([0-9]+[,\.][0-9]{2})\s*€?$")

    def parse_num(val: str) -> float:
        return round(float(val.replace(",", ".")), 2)

    balance_curve = []
    movements = []
    yearly_map: Dict[str, Dict[str, Any]] = {}
    monthly_map: Dict[str, Dict[str, Any]] = {}
    prev_bal = None
    latest_bal = None
    latest_date = None
    latest_ticket_id = None
    total_earned = 0.0
    total_used = 0.0
    gains_count = 0
    uses_count = 0

    for r in rows:
        date_str = str(r["date"] or "")
        yr = date_str[:4] if len(date_str) >= 4 else ""
        mo = date_str[:7] if len(date_str) >= 7 else ""
        txt = r["raw_text"] or ""
        bal = round(r["loyalty_balance"], 2) if r["loyalty_balance"] is not None else None
        earned = round(r["loyalty_earned"] or 0.0, 2)
        if earned == 0.0:
            em = earned_re.search(txt)
            if em:
                earned = parse_num(em.group(1))

        used = 0.0
        um = used_re.search(txt)
        if um:
            used = parse_num(um.group(1))
        else:
            pm = prec_re.search(txt)
            ref_prev = parse_num(pm.group(1)) if pm else prev_bal
            if ref_prev is not None and bal is not None:
                diff = round(ref_prev + earned - bal, 2)
                if diff > 0.01:
                    used = diff

        details = []
        bm = block_re.search(txt)
        if bm:
            for ln in bm.group(1).splitlines():
                lm = detail_line_re.match(ln.strip())
                if lm:
                    details.append({
                        "label": lm.group(1).strip(),
                        "amount": parse_num(lm.group(2))
                    })

        if earned > 0:
            gains_count += 1
            total_earned += earned
        if used > 0:
            uses_count += 1
            total_used += used

        if bal is not None:
            balance_curve.append({
                "ticket_id": r["id"],
                "date": r["date"],
                "year": yr,
                "month": mo,
                "balance": bal,
                "earned": earned,
                "used": used,
                "store_name": r["store_name"]
            })
            prev_bal = bal
            latest_bal = bal
            latest_date = r["date"]
            latest_ticket_id = r["id"]

        if earned > 0 or used > 0:
            if yr:
                if yr not in yearly_map:
                    yearly_map[yr] = {
                        "year": yr,
                        "earned": 0.0,
                        "used": 0.0,
                        "gains_count": 0,
                        "uses_count": 0,
                        "months": set()
                    }
                yearly_map[yr]["earned"] = round(yearly_map[yr]["earned"] + earned, 2)
                yearly_map[yr]["used"] = round(yearly_map[yr]["used"] + used, 2)
                if earned > 0:
                    yearly_map[yr]["gains_count"] += 1
                if used > 0:
                    yearly_map[yr]["uses_count"] += 1
                if mo:
                    yearly_map[yr]["months"].add(mo)

            if mo:
                if mo not in monthly_map:
                    monthly_map[mo] = {
                        "month": mo,
                        "year": yr,
                        "earned": 0.0,
                        "used": 0.0,
                        "gains_count": 0,
                        "uses_count": 0
                    }
                monthly_map[mo]["earned"] = round(monthly_map[mo]["earned"] + earned, 2)
                monthly_map[mo]["used"] = round(monthly_map[mo]["used"] + used, 2)
                if earned > 0:
                    monthly_map[mo]["gains_count"] += 1
                if used > 0:
                    monthly_map[mo]["uses_count"] += 1

            movements.append({
                "ticket_id": r["id"],
                "date": r["date"],
                "year": yr,
                "month": mo,
                "store_name": r["store_name"],
                "ticket_number": r["ticket_number"],
                "total_amount": round(r["total_amount"] or 0.0, 2),
                "earned": earned,
                "used": used,
                "balance_after": bal,
                "details": details
            })

    by_year = [
        {
            "year": item["year"],
            "earned": item["earned"],
            "used": item["used"],
            "gains_count": item["gains_count"],
            "uses_count": item["uses_count"],
            "months_count": len(item["months"]),
        }
        for item in sorted(yearly_map.values(), key=lambda x: x["year"], reverse=True)
    ]
    by_month = sorted(monthly_map.values(), key=lambda x: x["month"])

    return {
        "summary": {
            "current_balance": latest_bal if latest_bal is not None else 0.0,
            "current_balance_date": latest_date,
            "current_balance_ticket_id": latest_ticket_id,
            "total_earned": round(total_earned, 2),
            "total_used": round(total_used, 2),
            "gains_count": gains_count,
            "uses_count": uses_count,
            "tickets_with_card": len(balance_curve)
        },
        "by_year": by_year,
        "by_month": by_month,
        "balance_curve": balance_curve,
        "history": list(reversed(movements))
    }


# --- DISCOUNTS / ECONOMIES HISTORY ---
@app.get("/api/discounts/history")
def get_discounts_history():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, date, store_name, ticket_number, total_amount, discounts_total, raw_text
        FROM tickets
        WHERE COALESCE(discounts_total, 0) > 0
        ORDER BY date DESC, id DESC
    """)
    rows = cursor.fetchall()
    conn.close()

    yearly_map: Dict[str, Dict[str, Any]] = {}
    monthly_map: Dict[str, Dict[str, Any]] = {}
    history = []
    total_discounts = 0.0

    for r in rows:
        date_str = str(r["date"] or "")
        yr = date_str[:4] if len(date_str) >= 4 else ""
        mo = date_str[:7] if len(date_str) >= 7 else ""
        disc = round(float(r["discounts_total"] or 0.0), 2)
        total_discounts += disc

        if yr:
            if yr not in yearly_map:
                yearly_map[yr] = {"year": yr, "amount": 0.0, "tickets_count": 0, "months": set()}
            yearly_map[yr]["amount"] = round(yearly_map[yr]["amount"] + disc, 2)
            yearly_map[yr]["tickets_count"] += 1
            if mo:
                yearly_map[yr]["months"].add(mo)

        if mo:
            if mo not in monthly_map:
                monthly_map[mo] = {"month": mo, "year": yr, "amount": 0.0, "tickets_count": 0}
            monthly_map[mo]["amount"] = round(monthly_map[mo]["amount"] + disc, 2)
            monthly_map[mo]["tickets_count"] += 1

        history.append({
            "ticket_id": r["id"],
            "date": r["date"],
            "year": yr,
            "month": mo,
            "store_name": r["store_name"],
            "ticket_number": r["ticket_number"],
            "total_amount": round(float(r["total_amount"] or 0.0), 2),
            "discount": disc,
            "details": extract_immediate_discounts(r["raw_text"] or "")["items"],
        })

    by_year = [
        {
            "year": item["year"],
            "amount": item["amount"],
            "tickets_count": item["tickets_count"],
            "months_count": len(item["months"]),
        }
        for item in sorted(yearly_map.values(), key=lambda x: x["year"], reverse=True)
    ]

    by_month = sorted(monthly_map.values(), key=lambda x: x["month"])
    best_month = max(by_month, key=lambda x: x["amount"]) if by_month else None

    return {
        "summary": {
            "total_discounts": round(total_discounts, 2),
            "tickets_with_discounts": len(history),
            "avg_discount": round(total_discounts / len(history), 2) if history else 0.0,
            "best_month": best_month,
        },
        "by_year": by_year,
        "by_month": by_month,
        "history": history,
    }

@app.get("/api/articles/autocomplete")
def autocomplete_articles(q: str = Query(..., min_length=1)):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT clean_name, category, COUNT(*) as count, MAX(unit_price) as last_price
        FROM ticket_items
        WHERE clean_name LIKE ?
        GROUP BY clean_name
        ORDER BY count DESC
        LIMIT 8
    """, (f"%{q.strip()}%",))
    rows = [
        {
            "name": r["clean_name"],
            "category": r["category"],
            "count": r["count"],
            "last_price": round(r["last_price"], 2)
        }
        for r in cursor.fetchall()
    ]
    conn.close()
    return {"results": rows}


# --- TICKETS ENDPOINTS ---
@app.get("/api/tickets")
def get_tickets(
    search: Optional[str] = None,
    store: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 50,
    offset: int = 0
):
    conn = get_db()
    cursor = conn.cursor()

    query = "SELECT * FROM tickets WHERE 1=1"
    params = []

    if search:
        query += " AND (store_name LIKE ? OR ticket_number LIKE ? OR id IN (SELECT ticket_id FROM ticket_items WHERE raw_name LIKE ? OR clean_name LIKE ?))"
        pattern = f"%{search}%"
        params.extend([pattern, pattern, pattern, pattern])

    if store:
        query += " AND store_name = ?"
        params.append(store)

    if start_date:
        query += " AND date >= ?"
        params.append(f"{start_date} 00:00:00")

    if end_date:
        query += " AND date <= ?"
        params.append(f"{end_date} 23:59:59")

    # Count total
    count_query = query.replace("SELECT *", "SELECT COUNT(*)", 1)
    cursor.execute(count_query, params)
    total_count = cursor.fetchone()[0]

    # Order and paginate
    query += " ORDER BY date DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    cursor.execute(query, params)
    tickets = [dict(row) for row in cursor.fetchall()]

    conn.close()
    return {"total": total_count, "tickets": tickets}

@app.get("/api/tickets/{ticket_id}")
def get_ticket_detail(ticket_id: int):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
    ticket = cursor.fetchone()
    if not ticket:
        conn.close()
        raise HTTPException(status_code=404, detail="Ticket not found")

    cursor.execute("SELECT * FROM ticket_items WHERE ticket_id = ? ORDER BY line_number ASC", (ticket_id,))
    items = [dict(row) for row in cursor.fetchall()]

    conn.close()
    ticket_dict = dict(ticket)
    ticket_dict["items"] = items
    ticket_dict["immediate_discounts"] = extract_immediate_discounts(ticket_dict.get("raw_text") or "")["items"]
    return ticket_dict

@app.delete("/api/tickets/{ticket_id}")
def delete_ticket(ticket_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM ticket_items WHERE ticket_id = ?", (ticket_id,))
    cursor.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted", "ticket_id": ticket_id}

@app.post("/api/tickets/upload")
async def upload_ticket_file(files: List[UploadFile] = File(...)):
    """Upload one or more receipt files (.pdf, .eml, .txt, .html)."""
    conn = get_db()
    cursor = conn.cursor()
    imported_count = 0
    errors = []

    uploads_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")
    os.makedirs(uploads_dir, exist_ok=True)

    for file in files:
        try:
            content = await file.read()
            filename = file.filename
            file_path = os.path.join(uploads_dir, filename)
            with open(file_path, "wb") as f:
                f.write(content)

            parsed_ticket = None
            if filename.lower().endswith(".pdf"):
                text = extract_text_from_pdf(file_path)
                parsed_ticket = parse_superu_ticket(text, source_type="manual_upload", source_filename=filename)
            elif filename.lower().endswith(".html") or filename.lower().endswith(".htm"):
                html_text = content.decode("utf-8", errors="replace")
                parsed_ticket = parse_html_email(html_text, source_filename=filename)
            else:
                raw_text = content.decode("utf-8", errors="replace")
                parsed_ticket = parse_superu_ticket(raw_text, source_type="manual_upload", source_filename=filename)

            if parsed_ticket and parsed_ticket["total_amount"] > 0:
                cursor.execute("""
                INSERT INTO tickets (
                    store_name, store_city, ticket_number, caisse_number, date,
                    total_amount, discounts_total, loyalty_earned, loyalty_balance,
                    items_count, payment_method, raw_text, source_type, source_filename
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    parsed_ticket["store_name"],
                    parsed_ticket["store_city"],
                    parsed_ticket["ticket_number"],
                    parsed_ticket["caisse_number"],
                    parsed_ticket["date"],
                    parsed_ticket["total_amount"],
                    parsed_ticket["discounts_total"],
                    parsed_ticket["loyalty_earned"],
                    parsed_ticket["loyalty_balance"],
                    parsed_ticket["items_count"],
                    parsed_ticket["payment_method"],
                    parsed_ticket["raw_text"],
                    parsed_ticket["source_type"],
                    parsed_ticket["source_filename"]
                ))
                t_id = cursor.lastrowid

                for it in parsed_ticket["items"]:
                    cursor.execute("""
                    INSERT INTO ticket_items (
                        ticket_id, line_number, raw_name, clean_name, category,
                        quantity, unit_price, total_price, discount, unit_measure, date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        t_id,
                        it["line_number"],
                        it["raw_name"],
                        it["clean_name"],
                        it["category"],
                        it["quantity"],
                        it["unit_price"],
                        it["total_price"],
                        it["discount"],
                        it["unit_measure"],
                        it["date"]
                    ))
                imported_count += 1
            else:
                errors.append(f"{filename}: Aucun montant ou article Super U détecté")
        except Exception as e:
            errors.append(f"{file.filename}: {str(e)}")

    conn.commit()
    conn.close()
    return {"imported": imported_count, "errors": errors}

# --- PRODUCTS & PRICE EVOLUTION ---
@app.get("/api/products")
def get_products(
    search: Optional[str] = None,
    category: Optional[str] = None,
    sort_by: str = "count",
    direction: str = "desc"
):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT 
            clean_name,
            category,
            COUNT(*) as purchase_count,
            MIN(unit_price) as min_price,
            MAX(unit_price) as max_price,
            AVG(unit_price) as avg_price,
            MAX(date) as last_date,
            MIN(date) as first_date
        FROM ticket_items
        WHERE 1=1
    """
    params = []

    if search:
        query += " AND clean_name LIKE ?"
        params.append(f"%{search}%")

    if category:
        query += " AND category = ?"
        params.append(category)

    query += " GROUP BY clean_name"

    # Sorting
    sort_cols = {
        "count": "purchase_count",
        "name": "clean_name",
        "avg_price": "avg_price",
        "last_date": "last_date"
    }
    col = sort_cols.get(sort_by, "purchase_count")
    dir_str = "ASC" if direction.lower() == "asc" else "DESC"
    query += f" ORDER BY {col} {dir_str}"

    cursor.execute(query, params)
    rows = cursor.fetchall()

    products = []
    for r in rows:
        name = r["clean_name"]
        
        # Get first recorded price and most recent price
        cursor.execute("SELECT unit_price FROM ticket_items WHERE clean_name = ? ORDER BY date ASC LIMIT 1", (name,))
        first_p_row = cursor.fetchone()
        first_price = first_p_row[0] if first_p_row else r["avg_price"]

        cursor.execute("SELECT unit_price FROM ticket_items WHERE clean_name = ? ORDER BY date DESC LIMIT 1", (name,))
        last_p_row = cursor.fetchone()
        last_price = last_p_row[0] if last_p_row else r["avg_price"]

        change_pct = round(((last_price - first_price) / first_price * 100), 1) if first_price > 0 else 0.0

        products.append({
            "name": name,
            "category": r["category"],
            "purchase_count": r["purchase_count"],
            "min_price": round(r["min_price"], 2),
            "max_price": round(r["max_price"], 2),
            "avg_price": round(r["avg_price"], 2),
            "current_price": round(last_price, 2),
            "first_price": round(first_price, 2),
            "price_change_pct": change_pct,
            "last_date": r["last_date"],
            "first_date": r["first_date"]
        })

    conn.close()
    return {"products": products}

@app.get("/api/products/{name}/history")
def get_product_history(name: str):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT 
            ti.id,
            ti.date,
            ti.unit_price,
            ti.quantity,
            ti.total_price,
            ti.discount,
            ti.unit_measure,
            t.store_name,
            t.id as ticket_id
        FROM ticket_items ti
        JOIN tickets t ON ti.ticket_id = t.id
        WHERE ti.clean_name = ?
        ORDER BY ti.date ASC
    """, (name,))
    rows = cursor.fetchall()
    conn.close()

    if not rows:
        raise HTTPException(status_code=404, detail="Product history not found")

    history = [
        {
            "id": r["id"],
            "date": r["date"],
            "price": round(r["unit_price"], 2),
            "quantity": r["quantity"],
            "total_price": round(r["total_price"], 2),
            "discount": round(r["discount"], 2),
            "unit_measure": r["unit_measure"],
            "store_name": r["store_name"],
            "ticket_id": r["ticket_id"]
        }
        for r in rows
    ]

    return {
        "product_name": name,
        "history": history
    }

@app.get("/api/inflation")
def get_inflation_ranking():
    """Identifies products with the highest price increases and decreases."""
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT clean_name, category, COUNT(*) as count
        FROM ticket_items
        GROUP BY clean_name
        HAVING count >= 2
    """)
    eligible = cursor.fetchall()

    items_with_changes = []
    for row in eligible:
        pname = row["clean_name"]
        cat = row["category"]

        # If this product has >= 2 weight-based ('kg') entries, compare €/kg consistently
        # instead of mixing old-format pack totals ('pièce') with €/kg prices.
        cursor.execute(
            "SELECT COUNT(*) FROM ticket_items WHERE clean_name = ? AND unit_measure = 'kg'",
            (pname,)
        )
        kg_count = cursor.fetchone()[0]

        if kg_count >= 2:
            cursor.execute(
                "SELECT unit_price, date FROM ticket_items WHERE clean_name = ? AND unit_measure = 'kg' ORDER BY date ASC LIMIT 1",
                (pname,)
            )
            first_row = cursor.fetchone()
            cursor.execute(
                "SELECT unit_price, date FROM ticket_items WHERE clean_name = ? AND unit_measure = 'kg' ORDER BY date DESC LIMIT 1",
                (pname,)
            )
            last_row = cursor.fetchone()
            eff_count = kg_count
        else:
            cursor.execute(
                "SELECT unit_price, date FROM ticket_items WHERE clean_name = ? ORDER BY date ASC LIMIT 1",
                (pname,)
            )
            first_row = cursor.fetchone()
            cursor.execute(
                "SELECT unit_price, date FROM ticket_items WHERE clean_name = ? ORDER BY date DESC LIMIT 1",
                (pname,)
            )
            last_row = cursor.fetchone()
            eff_count = row["count"]

        if first_row and last_row and first_row[0] > 0:
            fp = first_row[0]
            lp = last_row[0]
            pct = round(((lp - fp) / fp * 100), 1)
            diff = round(lp - fp, 2)
            items_with_changes.append({
                "name": pname,
                "category": cat,
                "first_price": round(fp, 2),
                "current_price": round(lp, 2),
                "first_date": first_row[1],
                "last_date": last_row[1],
                "diff": diff,
                "pct": pct,
                "count": eff_count
            })

    conn.close()

    increases = sorted([i for i in items_with_changes if i["pct"] > 0], key=lambda x: x["pct"], reverse=True)
    decreases = sorted([i for i in items_with_changes if i["pct"] < 0], key=lambda x: x["pct"])

    return {
        "highest_increases": increases[:10],
        "highest_decreases": decreases[:10]
    }

# --- GMAIL SYNC & CONFIG ---
@app.get("/api/sync/status")
def get_sync_status():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM sync_config WHERE id = 1")
    cfg = cursor.fetchone()
    
    cursor.execute("SELECT * FROM sync_logs ORDER BY id DESC LIMIT 5")
    logs = [dict(r) for r in cursor.fetchall()]

    cursor.execute("SELECT MAX(date) FROM tickets WHERE date IS NOT NULL AND date != ''")
    max_row = cursor.fetchone()
    latest_ticket_date = max_row[0] if max_row and max_row[0] else None
    conn.close()

    cfg_dict = dict(cfg) if cfg else None
    if cfg_dict:
        stored_pwd = cfg_dict.get("imap_password") or ""
        # Valid stored password: not empty and does not contain bullet characters
        has_valid_pwd = bool(stored_pwd and "•" not in stored_pwd)
        cfg_dict["has_password"] = has_valid_pwd
        # Never transmit password or bullet placeholder back to frontend
        cfg_dict["imap_password"] = ""

    return {
        "state": SYNC_STATE,
        "config": cfg_dict,
        "recent_logs": logs,
        "latest_ticket_date": latest_ticket_date
    }

@app.post("/api/sync/test")
def test_sync(creds: IMAPCredentials):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT imap_password FROM sync_config WHERE id = 1")
    row = cursor.fetchone()
    conn.close()
    stored_pwd = row[0] if (row and row[0]) else ""

    pwd = (creds.password or "").strip()
    if not pwd or "•" in pwd:
        if stored_pwd and "•" not in stored_pwd:
            pwd = stored_pwd
        else:
            return {"success": False, "message": "Veuillez saisir votre mot de passe d'application Google (16 caractères)."}

    res = test_imap_connection(creds.user, pwd, creds.server, creds.port)
    return res

@app.post("/api/sync/start")
def start_sync(creds: IMAPCredentials):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT imap_password FROM sync_config WHERE id = 1")
    row = cursor.fetchone()
    stored_pwd = row[0] if (row and row[0]) else ""

    pwd = (creds.password or "").strip()
    if not pwd or "•" in pwd:
        if stored_pwd and "•" not in stored_pwd:
            final_password = stored_pwd
        else:
            conn.close()
            raise HTTPException(status_code=400, detail="Veuillez saisir votre mot de passe d'application Google (16 caractères).")
    else:
        final_password = pwd

    # Save config (only valid non-bullet password)
    cursor.execute("""
        INSERT INTO sync_config (id, imap_user, imap_password, imap_server, imap_port, search_query)
        VALUES (1, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            imap_user = excluded.imap_user,
            imap_password = excluded.imap_password,
            imap_server = excluded.imap_server,
            imap_port = excluded.imap_port,
            search_query = excluded.search_query
    """, (creds.user, final_password, creds.server, creds.port, creds.search_query))
    conn.commit()
    conn.close()

    started = start_background_sync(
        creds.user, 
        final_password, 
        creds.server, 
        creds.port, 
        creds.search_query,
        full_rescan=bool(creds.full_rescan)
    )
    if not started:
        raise HTTPException(status_code=400, detail="Une synchronisation est déjà en cours.")
    return {"status": "started", "message": "Synchronisation lancée en arrière-plan"}

# --- DEMO DATA ---
@app.post("/api/demo/load")
def load_demo():
    res = generate_demo_tickets(months_back=6)
    return res

@app.post("/api/demo/clear")
def clear_demo():
    res = clear_demo_tickets()
    return res

@app.post("/api/demo/clear-all")
def clear_all():
    res = clear_all_tickets()
    return res

# --- EXPORT ---
@app.get("/api/export/csv")
def export_csv(type: str = "items"):
    conn = get_db()
    cursor = conn.cursor()
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")

    if type == "tickets":
        cursor.execute("SELECT id, store_name, ticket_number, caisse_number, date, total_amount, discounts_total, loyalty_earned, items_count, payment_method FROM tickets ORDER BY date DESC")
        writer.writerow(["ID", "Magasin", "N° Ticket", "Caisse", "Date", "Montant Total (€)", "Remises (€)", "Gains Carte U (€)", "Nb Articles", "Moyen de paiement"])
        for r in cursor.fetchall():
            writer.writerow(list(r))
    else:
        cursor.execute("""
            SELECT ti.id, t.date, t.store_name, ti.clean_name, ti.category, ti.quantity, ti.unit_price, ti.total_price, ti.discount, ti.unit_measure
            FROM ticket_items ti
            JOIN tickets t ON ti.ticket_id = t.id
            ORDER BY t.date DESC, ti.line_number ASC
        """)
        writer.writerow(["ID Ligne", "Date", "Magasin", "Article", "Rayon", "Quantité", "Prix Unitaire (€)", "Prix Total (€)", "Remise (€)", "Unité"])
        for r in cursor.fetchall():
            writer.writerow(list(r))

    conn.close()
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=superu_{type}_{datetime.now().strftime('%Y%m%d')}.csv"}
    )

# Static Frontend mounting (if built)
CANDIDATE_DIST_DIRS = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend", "dist"),
    os.path.join(os.getcwd(), "frontend", "dist"),
    "/app/frontend/dist",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist"),
]

dist_dir = None
for candidate in CANDIDATE_DIST_DIRS:
    if os.path.exists(candidate) and os.path.isdir(candidate):
        dist_dir = os.path.abspath(candidate)
        break

if dist_dir and os.path.exists(os.path.join(dist_dir, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(dist_dir, "assets")), name="assets")

@app.get("/")
def serve_index():
    if dist_dir:
        index_file = os.path.join(dist_dir, "index.html")
        if os.path.exists(index_file):
            return FileResponse(index_file)
    return HTMLResponse(
        """<!DOCTYPE html>
        <html lang="fr">
        <head><meta charset="utf-8"><title>Super U Ticket Manager</title></head>
        <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; text-align: center; padding: 60px 20px; background: #f8fafc; color: #1e293b;">
            <div style="max-width: 500px; margin: 0 auto; background: white; padding: 32px; border-radius: 16px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1);">
                <h2 style="color: #0284c7; margin-bottom: 8px;">Super U Receipt Manager</h2>
                <p style="color: #64748b; font-size: 15px;">Le serveur API fonctionne parfaitement !</p>
                <p style="font-size: 14px; margin: 20px 0;">Le frontend statique n'a pas été détecté dans <code>frontend/dist</code>.</p>
                <a href="/docs" style="display: inline-block; background: #0284c7; color: white; padding: 10px 20px; border-radius: 8px; text-decoration: none; font-weight: 500;">Consulter l'API Swagger (/docs)</a>
            </div>
        </body>
        </html>"""
    )

@app.get("/{full_path:path}")
def serve_frontend_spa(full_path: str):
    if full_path.startswith("api/") or full_path == "api":
        raise HTTPException(status_code=404, detail="API endpoint not found")
    if dist_dir:
        file_path = os.path.join(dist_dir, full_path)
        if os.path.exists(file_path) and os.path.isfile(file_path):
            return FileResponse(file_path)
        index_file = os.path.join(dist_dir, "index.html")
        if os.path.exists(index_file):
            return FileResponse(index_file)
    raise HTTPException(status_code=404, detail="Page non trouvée")

