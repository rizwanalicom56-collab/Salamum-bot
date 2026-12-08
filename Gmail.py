import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


def send_outreach_email(to_email, subject, body, gmail_user, gmail_app_pass):
    """Send an already-drafted email via Gmail SMTP without needing any LLM key."""
    if not to_email or not str(to_email).strip():
        return False, "Recipient email (to) khali ha."
    if not gmail_user or not gmail_app_pass:
        return False, "Streamlit Secrets mein GMAIL_USER ya GMAIL_APP_PASS missing ha."

    clean_to = str(to_email).strip()
    clean_subject = (str(subject).strip() if subject else "Message from Salamum")
    clean_body = (str(body).strip() if body else "")

    if not clean_body:
        return False, "Email body khali ha."

    try:
        msg = MIMEMultipart()
        msg["From"] = f"Salamum <{gmail_user.strip()}>"
        msg["To"] = clean_to
        msg["Subject"] = clean_subject
        msg.attach(MIMEText(clean_body, "plain", "utf-8"))

        server = smtplib.SMTP("smtp.gmail.com", 587, timeout=20)
        server.starttls()
        server.login(gmail_user.strip(), gmail_app_pass.strip())
        server.send_message(msg)
        server.quit()
        return True, f"Email successfully sent to {clean_to}"
    except Exception as e:
        return False, f"SMTP Error: {e}"
