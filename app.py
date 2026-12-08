# Salamum Bot - Backend - Updated Version
# Frontend = HTML, Bridge = Firebase, Backend = Streamlit, Brain = Groq

import streamlit as st
import requests
import time
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

st.set_page_config(page_title="Salamum Bot - Backend", layout="centered")
st.title("🤖 Salamum Bot - Backend ON Ha")
st.write("Ye backend ha, ye Firebase ko sun raha ha...")

# --- 1. KEYS - Streamlit Secrets Se ---
# Keys yahan direct mat likhna, sirf Secrets me dalna

FIREBASE_URL = st.secrets["FIREBASE_URL"]
GROQ_KEYS = [
    st.secrets["GROQ_KEY_1"],
    st.secrets["GROQ_KEY_2"],
    st.secrets["GROQ_KEY_3"],
]
GMAIL_USER = st.secrets["GMAIL_USER"]
GMAIL_APP_PASS = st.secrets["GMAIL_APP_PASS"]

# Groq rotation ke liye counter
if "groq_index" not in st.session_state:
    st.session_state.groq_index = 0

def get_groq_key():
    # Ek key thak jaye to dusri, rotation wala system
    key = GROQ_KEYS[st.session_state.groq_index % len(GROQ_KEYS)]
    st.session_state.groq_index += 1
    return key

def groq_brain(prompt_text):
    # Groq ka dimagh, email likhne ke liye
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {get_groq_key()}",
        "Content-Type": "application/json"
    }
    data = {
        "model": "llama-3.1-8b-instant",
        "messages": [{"role": "user", "content": prompt_text}]
    }
    try:
        r = requests.post(url, headers=headers, json=data, timeout=20)
        return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return f"Groq Error: {e}"

def send_email(to_email, subject, body):
    # Gmail se email bhejne wala hissa
    try:
        msg = MIMEMultipart()
        msg["From"] = f"Salamum - Bonjour <{GMAIL_USER}>"
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(GMAIL_USER, GMAIL_APP_PASS)
        server.send_message(msg)
        server.quit()
        return True
    except Exception as e:
        st.error(f"Email Error: {e}")
        return False

def read_firebase(path):
    # Firebase se JSON parhne ke liye
    try:
        r = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=10)
        return r.json()
    except:
        return None

def write_firebase(path, data):
    # Firebase me JSON likhne ke liye
    try:
        requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=10)
        return True
    except:
        return False

# --- 2. MAIN LOOP - Ghanti Sunne Wala ---
st.write("🔔 Firebase ko sun raha hun...")

status_box = st.empty()
command = read_firebase("commands")

# FIXED LINE - Pehle check karo dict ha ya nahi, warna error aayega
# Agar commands me "test" string ha to ignore karo
if isinstance(command, dict) and command.get("status") == "new":
    st.success(f"Kaam aa gaya! Type: {command.get('type')}")
    
    # Agar Hunt ka hukam ha
    if command.get("type") == "hunt":
        city = command.get("city", "Paris")
        # Abhi test ke liye fake list, baad me Maps jorein ge
        result = {
            "status": "done",
            "message": f"{city} me 10 accountants mil gaye (test)",
            "leads": [
                {"firm": "Cabinet Test 1", "city": city, "email": "test1@example.com"},
                {"firm": "Cabinet Test 2", "city": city, "email": "test2@example.com"},
            ]
        }
        write_firebase("results", result)
        # Command ko done kar do taake dobara na chale
        write_firebase("commands", {"status": "done"})
        st.write("✅ Hunt ho gaya, result Firebase me daal diya")

    # Agar Email ka hukam ha
    elif command.get("type") == "send_email":
        to_email = command.get("to")
        firm = command.get("firm", "Cabinet")
        # Groq se personal email likhwayenge
        prompt = f"Write a short, polite French email for accountant firm {firm}, to offer Salamum tool which converts bank statements to Excel in 2 minutes. Offer 1 free trial."
        email_body = groq_brain(prompt)
        ok = send_email(to_email, f"Question pour {firm} - Salamum", email_body)
        write_firebase("results", {"status": "done", "email_sent": ok, "to": to_email})
        write_firebase("commands", {"status": "done"})
        st.write(f"✅ Email bhej di: {ok}")

    else:
        st.warning("Pata nahi ye kis type ka kaam ha, ignore kar raha hun")
        write_firebase("commands", {"status": "done"})

else:
    # Agar command dict nahi ha ya status new nahi ha
    status_box.info(f"Current commands: {command} - Koi naya kaam nahi ha, wait kar raha hun...")
    st.write("10 sec baad phir check karunga")

# Auto refresh - har 10 sec baad phir check karega
time.sleep(10)
st.rerun()
