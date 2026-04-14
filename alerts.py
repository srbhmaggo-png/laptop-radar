import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

SMTP_EMAIL    = os.getenv("SMTP_EMAIL", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")

def send_email(to: str, subject: str, html: str) -> bool:
    if not SMTP_EMAIL or not SMTP_PASSWORD:
        print(f"[Email] Not configured — skipping alert to {to}")
        return False
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = f"LaptopRadar <{SMTP_EMAIL}>"
        msg["To"]      = to
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP("smtp.gmail.com", 587) as s:
            s.starttls()
            s.login(SMTP_EMAIL, SMTP_PASSWORD)
            s.sendmail(SMTP_EMAIL, to, msg.as_string())
        return True
    except Exception as e:
        print(f"[Email] Failed: {e}")
        return False

def send_price_alert(alert: dict, laptop: dict, price: int) -> bool:
    subject = f"🔔 Price Alert: {laptop.get('name','Laptop')} is now ₹{price:,}"
    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:580px;margin:0 auto;background:#0f172a;color:#e2e8f0;padding:28px;border-radius:12px">
      <h2 style="color:#3b82f6;margin:0 0 16px">🎯 Price Alert Triggered</h2>
      <div style="background:#1e293b;padding:18px;border-radius:8px;margin-bottom:14px">
        <h3 style="margin:0 0 8px;color:#f1f5f9">{laptop.get('name','')}</h3>
        <p style="margin:0;color:#94a3b8">{laptop.get('brand','')} · {laptop.get('processor','')} · {laptop.get('ram','')}GB RAM · {laptop.get('storage','')}GB SSD</p>
      </div>
      <div style="background:#064e3b;padding:18px;border-radius:8px;text-align:center;margin-bottom:14px">
        <p style="margin:0 0 4px;color:#6ee7b7;font-size:13px">CURRENT PRICE</p>
        <p style="margin:0;color:#34d399;font-size:38px;font-weight:900">₹{price:,}</p>
        <p style="margin:4px 0 0;color:#6ee7b7;font-size:13px">Your target was ₹{alert.get('max_price',0):,}</p>
      </div>
      <p style="color:#475569;font-size:12px;text-align:center">LaptopRadar · Price Intelligence for IT Resellers</p>
    </div>"""
    return send_email(alert["email"], subject, html)
