import importlib
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import streamlit as st

st.set_page_config(page_title="Salamum Bot - Backend", layout="centered")
st.title("🤖 Salamum Bot - Backend ON Ha")
st.write("Firebase `/commands` ko sun raha ha...")

FIREBASE_URL = st.secrets["FIREBASE_URL"].rstrip("/")
GMAIL_USER = st.secrets.get("GMAIL_USER", "")
GMAIL_APP_PASS = st.secrets.get("GMAIL_APP_PASS", "")

if "last_processed_cmd_id" not in st.session_state:
    st.session_state.last_processed_cmd_id = None


def gmail_ready() -> bool:
    return bool(GMAIL_USER and GMAIL_APP_PASS)


def _smtp_fallback(to_email: str, subject: str, body: str):
    if not to_email or not gmail_ready():
        return False, "Email address ya Gmail secrets missing hain."
    try:
        msg = MIMEMultipart()
        msg["From"] = f"Salamum <{GMAIL_USER.strip()}>"
        msg["To"] = to_email.strip()
        msg["Subject"] = subject.strip() or "Salamum Outreach"
        msg.attach(MIMEText(body, "plain", "utf-8"))

        server = smtplib.SMTP("smtp.gmail.com", 587, timeout=20)
        server.starttls()
        server.login(GMAIL_USER.strip(), GMAIL_APP_PASS.strip())
        server.send_message(msg)
        server.quit()
        return True, f"Sent to {to_email.strip()}"
    except Exception as e:
        return False, f"SMTP Error: {e}"


def send_via_gmail_module(to_email: str, subject: str, body: str):
    try:
        gmail_mod = importlib.import_module("Gmail")
        if hasattr(gmail_mod, "send_outreach_email"):
            return gmail_mod.send_outreach_email(
                to_email=to_email,
                subject=subject,
                body=body,
                gmail_user=GMAIL_USER,
                gmail_app_pass=GMAIL_APP_PASS,
            )
    except ModuleNotFoundError:
        pass
    except Exception as e:
        return False, f"Gmail module error: {e}"

    return _smtp_fallback(to_email, subject, body)


def build_hunt_requirements(command: dict) -> dict:
    reqs = command.get("requirements")
    merged = dict(reqs) if isinstance(reqs, dict) else {}
    if isinstance(reqs, str) and reqs.strip() and "domain_keywords" not in merged:
        merged["domain_keywords"] = reqs.strip()

    for key in ("country", "language", "must_have_email", "domain_keywords", "industry", "tags", "max_results"):
        if command.get(key) is not None and key not in merged:
            merged[key] = command[key]

    return merged


def run_scraper_hunt(command: dict):
    city = (command.get("city") or "Paris").strip()
    keyword = (command.get("keyword") or "Expert-comptable").strip()
    count = command.get("count") or 10
    reqs = build_hunt_requirements(command)

    try:
        scraper_mod = importlib.import_module("Scraper")
        if hasattr(scraper_mod, "run_hunt"):
            leads = scraper_mod.run_hunt(
                city=city,
                keyword=keyword,
                count=count,
                requirements=reqs,
            )
            if isinstance(leads, list):
                return leads
    except Exception as e:
        st.warning(f"Scraper fallback triggered: {e}")

    sample_n = min(max(1, int(count)), 10)
    return [
        {
            "firm": f"Sample lead {i} - {keyword}",
            "city": city,
            "email": f"sample{i}@placeholder.invalid",
            "source": "fallback-sample",
        }
        for i in range(1, sample_n + 1)
    ]


def read_firebase(path: str):
    try:
        r = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def write_firebase(path: str, data):
    try:
        r = requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=10)
        r.raise_for_status()
        return True
    except Exception:
        return False


st.write(f"🔔 Listener Active | Gmail Configured: `{gmail_ready()}`")
status_box = st.empty()

command = read_firebase("commands")

if isinstance(command, dict) and command.get("status") == "new":
    cmd_type = (command.get("type") or "").strip()
    cmd_id = command.get("commandId", f"cmd_{int(time.time() * 1000)}")

    if cmd_id != st.session_state.last_processed_cmd_id:
        st.session_state.last_processed_cmd_id = cmd_id
        st.success(f"Kaam aa gaya: `{cmd_type}` (`{cmd_id}`)")

        if cmd_type == "send_email":
            to_email = (command.get("to") or GMAIL_USER or "").strip()
            firm = (command.get("firm") or "Cabinet").strip()
            subject = (command.get("subject") or f"Question pour {firm} - Salamum").strip()
            body = (command.get("body") or "").strip()

            if not body:
                body = (
                    f"Bonjour {firm},\n\n"
                    f"Je vous écris au sujet de Salamum, qui convertit les relevés bancaires en Excel en 2 minutes avec un essai gratuit.\n\n"
                    f"Cordialement,\nSalamum"
                )

            ok, detail = send_via_gmail_module(to_email, subject, body)
            reply_msg = (
                f"Bhai, {to_email} ko email {'bhej di gayi ha' if ok else 'nahi ja saki'} ({detail})."
            )

            write_firebase(
                "results",
                {
                    "status": "done",
                    "type": "send_email",
                    "commandId": cmd_id,
                    "email_sent": ok,
                    "to": to_email,
                    "subject": subject,
                    "reply": reply_msg,
                    "message": reply_msg,
                    "time": int(time.time() * 1000),
                },
            )
            write_firebase("commands", {**command, "status": "done"})
            st.write(f"✅ {reply_msg}")

        elif cmd_type == "hunt":
            city = (command.get("city") or "Paris").strip()
            keyword = (command.get("keyword") or "Expert-comptable").strip()
            count = command.get("count") or 10

            # Use pre-supplied leads only if explicitly passed; otherwise run live Scraper.py
            incoming_leads = command.get("leads")
            if isinstance(incoming_leads, list) and len(incoming_leads) > 0:
                leads = incoming_leads
            else:
                leads = run_scraper_hunt(command)

            real_count = sum(
                1 for row in leads
                if isinstance(row, dict) and row.get("source") != "fallback-sample"
            )
            msg_text = (
                f"Bhai, {city} mein '{keyword}' ({count}) hunt complete: "
                f"{len(leads)} leads mile ({real_count} live)."
            )

            write_firebase(
                "results",
                {
                    "status": "done",
                    "type": "hunt",
                    "commandId": cmd_id,
                    "reply": msg_text,
                    "message": msg_text,
                    "leads": leads,
                    "time": int(time.time() * 1000),
                },
            )
            write_firebase("commands", {**command, "status": "done"})
            st.write(f"✅ {msg_text}")

        else:
            msg_text = f"Bhai, unknown command type: {cmd_type}"
            write_firebase(
                "results",
                {
                    "status": "done",
                    "type": cmd_type or "unknown",
                    "commandId": cmd_id,
                    "reply": msg_text,
                    "message": msg_text,
                    "time": int(time.time() * 1000),
                },
            )
            write_firebase("commands", {**command, "status": "done"})
else:
    status_box.info(f"Commands state: {command} — Naye command ka intezar ha...")

time.sleep(2)
st.rerun()
