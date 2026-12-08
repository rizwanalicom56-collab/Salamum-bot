import time
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import requests
import streamlit as st

st.set_page_config(page_title="Salamum Bot - Backend", layout="centered")
st.title("🤖 Salamum Bot - Backend ON Ha")
st.write("Ye backend ha, ye Firebase ko sun raha ha...")

# --- 1. KEYS - Streamlit Secrets Se ---
FIREBASE_URL = st.secrets["FIREBASE_URL"].rstrip("/")

raw_groq_keys = [
    st.secrets.get("GROQ_KEY_1", ""),
    st.secrets.get("GROQ_KEY_2", ""),
    st.secrets.get("GROQ_KEY_3", ""),
]
GROQ_KEYS = [k.strip() for k in raw_groq_keys if k and k.strip()]

GMAIL_USER = st.secrets.get("GMAIL_USER", "")
GMAIL_APP_PASS = st.secrets.get("GMAIL_APP_PASS", "")

if not GROQ_KEYS:
    st.error("Koi valid GROQ_KEY nahi mili Streamlit Secrets mein.")
    st.stop()

if "groq_index" not in st.session_state:
    st.session_state.groq_index = 0


def get_groq_key():
    key = GROQ_KEYS[st.session_state.groq_index % len(GROQ_KEYS)]
    st.session_state.groq_index += 1
    return key


def fetch_available_models(api_key):
    try:
        r = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        r.raise_for_status()
        items = r.json().get("data", [])
        model_ids = [m.get("id") for m in items if m.get("id")]
        # Prefer chat/instant/versatile models first
        preferred = sorted(
            model_ids,
            key=lambda mid: (
                0 if "instant" in mid else
                1 if "versatile" in mid else
                2 if "llama" in mid else
                3
            ),
        )
        return preferred
    except Exception:
        return []


def groq_brain(prompt_text):
    url = "https://api.groq.com/openai/v1/chat/completions"
    last_error = "Unknown Groq error"

    for _ in range(len(GROQ_KEYS)):
        api_key = get_groq_key()
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        models_to_try = fetch_available_models(api_key)
        if not models_to_try:
            models_to_try = ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]

        for model_name in models_to_try[:5]:
            payload = {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt_text}],
                "temperature": 0.7,
            }
            try:
                r = requests.post(url, headers=headers, json=payload, timeout=25)
                if r.status_code in (400, 404):
                    detail = ""
                    try:
                        detail = r.json().get("error", {}).get("message", r.text[:180])
                    except Exception:
                        detail = r.text[:180]
                    last_error = f"{r.status_code} on '{model_name}': {detail}"
                    continue

                r.raise_for_status()
                res_json = r.json()
                return res_json["choices"][0]["message"]["content"].strip()
            except Exception as e:
                last_error = f"Groq Error ({model_name}): {e}"

    return f"Groq Error: {last_error}"


def send_email(to_email, subject, body):
    try:
        msg = MIMEMultipart()
        msg["From"] = f"Salamum - Bonjour <{GMAIL_USER}>"
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        server = smtplib.SMTP("smtp.gmail.com", 587, timeout=20)
        server.starttls()
        server.login(GMAIL_USER, GMAIL_APP_PASS)
        server.send_message(msg)
        server.quit()
        return True
    except Exception as e:
        st.error(f"Email Error: {e}")
        return False


def read_firebase(path):
    try:
        r = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def write_firebase(path, data):
    try:
        r = requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=10)
        r.raise_for_status()
        return True
    except Exception:
        return False


# --- 2. MAIN LOOP - Ghanti Sunne Wala ---
st.write("🔔 Firebase ko sun raha hun...")
status_box = st.empty()

command = read_firebase("commands")

if isinstance(command, dict) and command.get("status") == "new":
    cmd_type = command.get("type")
    cmd_id = command.get("commandId", f"cmd_{int(time.time() * 1000)}")
    st.success(f"Kaam aa gaya! Type: {cmd_type}")

    # 1) CHAT
    if cmd_type == "chat":
        user_msg = (command.get("message") or "").strip()
        if not user_msg:
            reply_text = "Kuch likha nahi tha, dobara message bhejo."
        else:
            reply_text = groq_brain(user_msg)

        write_firebase(
            "results",
            {
                "status": "done",
                "type": "chat",
                "commandId": cmd_id,
                "reply": reply_text,
                "message": reply_text,
                "time": int(time.time() * 1000),
            },
        )
        write_firebase("commands", {"status": "done", "commandId": cmd_id})
        st.write("✅ Chat reply Firebase me daal diya")

    # 2) HUNT
    elif cmd_type == "hunt":
        city = command.get("city", "Paris")
        keyword = command.get("keyword", "Expert-comptable")
        count = command.get("count", 10)
        msg_text = f"{city} mein {keyword} ({count}) hunt test complete."

        result = {
            "status": "done",
            "type": "hunt",
            "commandId": cmd_id,
            "reply": msg_text,
            "message": msg_text,
            "time": int(time.time() * 1000),
            "leads": [
                {"firm": "Cabinet Test 1", "city": city, "email": "test1@example.com"},
                {"firm": "Cabinet Test 2", "city": city, "email": "test2@example.com"},
            ],
        }
        write_firebase("results", result)
        write_firebase("commands", {"status": "done", "commandId": cmd_id})
        st.write("✅ Hunt ho gaya, result Firebase me daal diya")

    # 3) SEND EMAIL
    elif cmd_type == "send_email":
        to_email = command.get("to")
        firm = command.get("firm", "Cabinet")
        prompt = (
            f"Write a short, polite French email for accountant firm {firm}, "
            f"to offer Salamum tool which converts bank statements to Excel in 2 minutes. "
            f"Offer 1 free trial."
        )
        email_body = groq_brain(prompt)
        ok = send_email(to_email, f"Question pour {firm} - Salamum", email_body)
        status_msg = f"Email sent to {to_email}: {'Success' if ok else 'Failed'}"

        write_firebase(
            "results",
            {
                "status": "done",
                "type": "send_email",
                "commandId": cmd_id,
                "email_sent": ok,
                "to": to_email,
                "reply": status_msg,
                "message": status_msg,
                "time": int(time.time() * 1000),
            },
        )
        write_firebase("commands", {"status": "done", "commandId": cmd_id})
        st.write(f"✅ {status_msg}")

    else:
        unknown_msg = f"Unknown command type: {cmd_type}"
        st.warning(unknown_msg)
        write_firebase(
            "results",
            {
                "status": "done",
                "type": cmd_type or "unknown",
                "commandId": cmd_id,
                "reply": unknown_msg,
                "message": unknown_msg,
                "time": int(time.time() * 1000),
            },
        )
        write_firebase("commands", {"status": "done", "commandId": cmd_id})

else:
    status_box.info(f"Current commands: {command} — Koi naya kaam nahi ha, wait kar raha hun...")
    st.write("2 sec baad phir check karunga")

time.sleep(2)
st.rerun()
