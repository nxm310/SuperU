import imaplib
import email
from email.header import decode_header
import os
import re
import threading
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional
from .db import get_db
from .parser import parse_superu_ticket, parse_html_email, extract_text_from_pdf

SYNC_STATE = {
    "is_running": False,
    "progress_percent": 0,
    "current_step": "idle",
    "emails_found": 0,
    "tickets_imported": 0,
    "duplicates_skipped": 0,
    "error": None,
    "last_sync_time": None
}

def decode_mime_words(s: str) -> str:
    """Safely decode email header."""
    if not s:
        return ""
    decoded_fragments = decode_header(s)
    result = []
    for frag, enc in decoded_fragments:
        if isinstance(frag, bytes):
            result.append(frag.decode(enc or "utf-8", errors="replace"))
        else:
            result.append(str(frag))
    return "".join(result)

def test_imap_connection(user: str, password: str, server: str = "imap.gmail.com", port: int = 993) -> Dict[str, Any]:
    """Test connection and authentication to IMAP server."""
    clean_pass = password.replace(" ", "").strip()
    if not clean_pass or "•" in clean_pass:
        return {"success": False, "message": "Mot de passe invalide ou masqué. Veuillez saisir votre mot de passe d'application Google (16 caractères)."}
    try:
        mail = imaplib.IMAP4_SSL(server, port)
        mail.login(user.strip(), clean_pass)
        status, _ = mail.select("INBOX", readonly=True)
        mail.logout()
        return {"success": True, "message": "Connexion IMAP Gmail réussie !"}
    except imaplib.IMAP4.error as e:
        return {"success": False, "message": f"Erreur d'authentification IMAP : {str(e)}. Vérifiez votre mot de passe d'application Google."}
    except Exception as e:
        return {"success": False, "message": f"Erreur de connexion : {str(e)}"}

def run_imap_sync(user: str, password: str, server: str = "imap.gmail.com", port: int = 993, search_query: str = "", full_rescan: bool = False):
    """
    Executes sync against Gmail IMAP.
    Specifically searches for emails with subject: 'Votre ticket de caisse pour votre achat'.
    By default, only searches emails SINCE the latest ticket date recorded in database,
    avoiding re-scanning the entire email history.
    """
    global SYNC_STATE
    clean_pass = password.replace(" ", "").strip()
    user = user.strip()

    SYNC_STATE["is_running"] = True
    SYNC_STATE["progress_percent"] = 5
    SYNC_STATE["current_step"] = "Connexion à Gmail..."
    SYNC_STATE["emails_found"] = 0
    SYNC_STATE["tickets_imported"] = 0
    SYNC_STATE["duplicates_skipped"] = 0
    SYNC_STATE["error"] = None

    uploads_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "uploads")
    os.makedirs(uploads_dir, exist_ok=True)

    conn = get_db()
    cursor = conn.cursor()

    # Record log entry
    cursor.execute("INSERT INTO sync_logs (status) VALUES ('running')")
    log_id = cursor.lastrowid
    conn.commit()

    if not clean_pass or "•" in clean_pass:
        err_msg = "Mot de passe d'application Google invalide ou masqué. Veuillez le renseigner à nouveau."
        SYNC_STATE["is_running"] = False
        SYNC_STATE["error"] = err_msg
        SYNC_STATE["current_step"] = f"Échec de la synchronisation : {err_msg}"
        cursor.execute("UPDATE sync_logs SET finished_at = CURRENT_TIMESTAMP, status = 'error', error_message = ? WHERE id = ?", (err_msg, log_id))
        cursor.execute("UPDATE sync_config SET last_sync_status = 'error', last_sync_message = ? WHERE id = 1", (err_msg,))
        conn.commit()
        conn.close()
        return

    # Determine latest ticket date in DB for incremental scan
    since_dt = None
    imap_date = None
    if not full_rescan:
        try:
            cursor.execute("SELECT MAX(date) FROM tickets WHERE date IS NOT NULL AND date != ''")
            row = cursor.fetchone()
            if row and row[0]:
                latest_raw = str(row[0]).strip()
                date_part = latest_raw.split()[0]
                dt = datetime.strptime(date_part, "%Y-%m-%d")
                # Subtract 1 day for timezone and same-day purchase safety
                since_dt = dt - timedelta(days=1)
                ENGLISH_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
                imap_date = f"{since_dt.day:02d}-{ENGLISH_MONTHS[since_dt.month - 1]}-{since_dt.year}"
        except Exception as e:
            print(f"Erreur détermination date incrémentale : {e}")
            since_dt = None
            imap_date = None

    try:
        mail = imaplib.IMAP4_SSL(server, port)
        mail.login(user, clean_pass)
        
        status, _ = mail.select("INBOX", readonly=True)
        
        SYNC_STATE["progress_percent"] = 10

        # Perform IMAP search
        candidate_uids = []
        if imap_date:
            SYNC_STATE["current_step"] = f"Recherche incrémentale des nouveaux tickets depuis le {since_dt.strftime('%d/%m/%Y')}..."
            # 1. Search with SUBJECT "ticket de caisse"
            try:
                ret, data = mail.search(None, 'SINCE', imap_date, 'SUBJECT', '"ticket de caisse"')
                if ret == "OK" and data and data[0]:
                    candidate_uids = data[0].split()
            except Exception as e:
                print(f"IMAP search error (ticket de caisse): {e}")

            # 2. Broader search fallback if nothing found with full phrase
            if not candidate_uids:
                try:
                    ret, data = mail.search(None, 'SINCE', imap_date, 'SUBJECT', '"ticket"')
                    if ret == "OK" and data and data[0]:
                        candidate_uids = data[0].split()
                except Exception as e:
                    print(f"IMAP search fallback error (ticket): {e}")
        else:
            SYNC_STATE["current_step"] = "Recherche de tous les e-mails 'ticket de caisse'..."
            try:
                ret, data = mail.search(None, 'SUBJECT', '"ticket de caisse"')
                if ret == "OK" and data and data[0]:
                    candidate_uids = data[0].split()
            except Exception:
                pass
            if not candidate_uids:
                try:
                    ret, data = mail.search(None, 'SUBJECT', '"ticket"')
                    if ret == "OK" and data and data[0]:
                        candidate_uids = data[0].split()
                except Exception:
                    pass

        total_candidates = len(candidate_uids)
        if total_candidates == 0:
            finish_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            SYNC_STATE["progress_percent"] = 100
            if imap_date:
                SYNC_STATE["current_step"] = f"Base à jour : aucun nouveau ticket depuis le {since_dt.strftime('%d/%m/%Y')}."
            else:
                SYNC_STATE["current_step"] = "Aucun email de ticket de caisse trouvé."
            SYNC_STATE["is_running"] = False
            cursor.execute("UPDATE sync_logs SET finished_at = ?, status = 'success', emails_found = 0, tickets_imported = 0, duplicates_skipped = 0 WHERE id = ?", (finish_time, log_id))
            cursor.execute("UPDATE sync_config SET last_sync_time = ?, last_sync_status = 'success', last_sync_message = ? WHERE id = 1", (finish_time, SYNC_STATE["current_step"]))
            conn.commit()
            conn.close()
            mail.logout()
            return

        SYNC_STATE["progress_percent"] = 15
        SYNC_STATE["current_step"] = f"Filtrage des emails récents ({total_candidates} trouvés)..."

        matching_uids = []
        phrase = search_query.strip().lower() if (search_query and search_query.strip()) else ""

        for uid in candidate_uids:
            try:
                r, d = mail.fetch(uid, '(BODY[HEADER.FIELDS (SUBJECT FROM)])')
                if r == "OK" and d and d[0] and len(d[0]) > 1:
                    raw_hdr = email.message_from_bytes(d[0][1])
                    raw_subj = raw_hdr.get("Subject", "")
                    subj_str = decode_mime_words(raw_subj).lower()
                    raw_from = raw_hdr.get("From", "").lower()
                    
                    is_match = (
                        "ticket de caisse" in subj_str or
                        "votre ticket" in subj_str or
                        ("courses u" in raw_from and "ticket" in subj_str) or
                        ("super u" in raw_from and "ticket" in subj_str) or
                        (phrase and phrase in subj_str)
                    )
                    if is_match:
                        matching_uids.append(uid)
            except Exception:
                pass

        total_matching = len(matching_uids)
        SYNC_STATE["emails_found"] = total_matching
        SYNC_STATE["current_step"] = f"{total_matching} ticket(s) de caisse identifié(s). Analyse en cours..."

        if total_matching == 0:
            finish_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            SYNC_STATE["progress_percent"] = 100
            SYNC_STATE["current_step"] = "Base à jour : aucun nouveau ticket de caisse Super U à importer."
            SYNC_STATE["is_running"] = False
            cursor.execute("UPDATE sync_logs SET finished_at = ?, status = 'success', emails_found = 0, tickets_imported = 0, duplicates_skipped = 0 WHERE id = ?", (finish_time, log_id))
            cursor.execute("UPDATE sync_config SET last_sync_time = ?, last_sync_status = 'success', last_sync_message = ? WHERE id = 1", (finish_time, SYNC_STATE["current_step"]))
            conn.commit()
            conn.close()
            mail.logout()
            return

        for idx, num in enumerate(matching_uids):
            SYNC_STATE["progress_percent"] = int(20 + (idx / total_matching) * 75)
            SYNC_STATE["current_step"] = f"Traitement du ticket {idx + 1}/{total_matching}..."

            try:
                res, msg_data = mail.fetch(num, '(RFC822)')
                if res != "OK":
                    continue

                raw_email = msg_data[0][1]
                msg = email.message_from_bytes(raw_email)

                # Look for attachments:
                # IMPORTANT: User specifies: "Les mails contiennent le ticket de caisse et le reçu de carte bleue. On ne s'intéressera qu'au ticket de caisse."
                caisse_pdf_path = None
                caisse_filename = None

                fallback_pdf_path = None
                fallback_filename = None

                if msg.is_multipart():
                    for part in msg.walk():
                        fn = part.get_filename()
                        if not fn:
                            continue
                        decoded_fn = decode_mime_words(fn)
                        fn_lower = decoded_fn.lower()

                        # 1. EXCLUDE CB RECEIPT (Reçu de carte bleue / CB)
                        if any(cb_tag in fn_lower for cb_tag in ["ticket de cb", "_cb_", "recu_cb", "carte bleue", "carte bancaire"]):
                            continue

                        # 2. MATCH TICKET DE CAISSE
                        if fn_lower.endswith(".pdf"):
                            pdf_bytes = part.get_payload(decode=True)
                            if pdf_bytes:
                                safe_fn = f"ticket_{num.decode()}_{decoded_fn.replace('/', '_').replace(' ', '_')}"
                                pdf_path = os.path.join(uploads_dir, safe_fn)
                                with open(pdf_path, "wb") as f:
                                    f.write(pdf_bytes)

                                if "caisse" in fn_lower:
                                    caisse_pdf_path = pdf_path
                                    caisse_filename = safe_fn
                                    break
                                else:
                                    fallback_pdf_path = pdf_path
                                    fallback_filename = safe_fn

                target_pdf = caisse_pdf_path or fallback_pdf_path
                target_fn = caisse_filename or fallback_filename

                parsed_ticket = None
                if target_pdf:
                    pdf_text = extract_text_from_pdf(target_pdf)
                    parsed_ticket = parse_superu_ticket(pdf_text, source_type="gmail_imap", source_filename=target_fn)
                else:
                    # Fallback: check if the receipt is in HTML body of the email
                    html_content = None
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/html":
                                payload = part.get_payload(decode=True)
                                if payload:
                                    html_content = payload.decode("utf-8", errors="replace")
                                    break
                    else:
                        if msg.get_content_type() == "text/html":
                            payload = msg.get_payload(decode=True)
                            if payload:
                                html_content = payload.decode("utf-8", errors="replace")

                    if html_content:
                        safe_fn = f"ticket_{num.decode()}_email.html"
                        parsed_ticket = parse_html_email(html_content, source_filename=safe_fn)

                if not parsed_ticket or parsed_ticket.get("total_amount", 0) <= 0 or not parsed_ticket.get("items"):
                    continue

                # Check for duplicate in DB
                cursor.execute("""
                    SELECT id FROM tickets 
                    WHERE (store_name = ? AND date = ? AND total_amount = ?)
                       OR (ticket_number = ? AND ticket_number NOT LIKE 'T-%' AND date = ?)
                """, (
                    parsed_ticket["store_name"],
                    parsed_ticket["date"],
                    parsed_ticket["total_amount"],
                    parsed_ticket["ticket_number"],
                    parsed_ticket["date"]
                ))
                existing = cursor.fetchone()

                if existing:
                    SYNC_STATE["duplicates_skipped"] += 1
                    continue

                # Insert ticket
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

                # Insert items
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

                conn.commit()
                SYNC_STATE["tickets_imported"] += 1

            except Exception as e:
                print(f"Erreur traitement email {num}: {e}")

        mail.logout()
        
        # Complete
        finish_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        SYNC_STATE["progress_percent"] = 100
        SYNC_STATE["current_step"] = f"Synchronisation terminée : {SYNC_STATE['tickets_imported']} tickets de caisse importés avec succès ({SYNC_STATE['duplicates_skipped']} déjà présents)."
        SYNC_STATE["last_sync_time"] = finish_time
        SYNC_STATE["is_running"] = False

        # Update logs
        cursor.execute("""
        UPDATE sync_logs 
        SET finished_at = ?, status = 'success', emails_found = ?, tickets_imported = ?, duplicates_skipped = ?
        WHERE id = ?
        """, (finish_time, SYNC_STATE["emails_found"], SYNC_STATE["tickets_imported"], SYNC_STATE["duplicates_skipped"], log_id))
        
        cursor.execute("""
        UPDATE sync_config
        SET last_sync_time = ?, last_sync_status = 'success', last_sync_message = ?
        WHERE id = 1
        """, (finish_time, SYNC_STATE["current_step"]))
        conn.commit()

    except Exception as e:
        err_msg = str(e)
        SYNC_STATE["is_running"] = False
        SYNC_STATE["error"] = err_msg
        SYNC_STATE["current_step"] = f"Échec de la synchronisation : {err_msg}"
        cursor.execute("UPDATE sync_logs SET finished_at = CURRENT_TIMESTAMP, status = 'error', error_message = ? WHERE id = ?", (err_msg, log_id))
        cursor.execute("UPDATE sync_config SET last_sync_status = 'error', last_sync_message = ? WHERE id = 1", (err_msg,))
        conn.commit()
    finally:
        conn.close()

def start_background_sync(user: str, password: str, server: str = "imap.gmail.com", port: int = 993, search_query: str = "", full_rescan: bool = False):
    """Launches sync thread if not already running."""
    global SYNC_STATE
    if SYNC_STATE["is_running"]:
        return False
    t = threading.Thread(target=run_imap_sync, args=(user, password, server, port, search_query, full_rescan), daemon=True)
    t.start()
    return True
