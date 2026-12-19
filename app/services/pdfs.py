import io
from app.utils.tz import fmt_local, tz_label
import qrcode
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.lib import colors
from reportlab.pdfgen import canvas

RED, PURPLE = colors.HexColor("#ff2d4a"), colors.HexColor("#8b5cf6")


def _qr(url):
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def certificate_pdf(cert, verify_url):
    buf = io.BytesIO()
    w, h = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(w, h))
    c.setFillColor(colors.HexColor("#0b0b10"))
    c.rect(0, 0, w, h, fill=1, stroke=0)
    c.setStrokeColor(RED)
    c.setLineWidth(3)
    c.rect(24, 24, w - 48, h - 48, fill=0)
    c.setStrokeColor(PURPLE)
    c.setLineWidth(1)
    c.rect(34, 34, w - 68, h - 68, fill=0)
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(w / 2, h - 90, "GODS PLAN ESPORTS")
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 38)
    c.drawCentredString(w / 2, h - 150, cert.title.upper() if cert.title else "CERTIFICATE")
    c.setFont("Helvetica", 14)
    c.setFillColor(colors.HexColor("#b9b9c6"))
    c.drawCentredString(w / 2, h - 195, "This certifies that")
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 30)
    c.drawCentredString(w / 2, h - 240, cert.user.full_name)
    c.setFont("Helvetica", 14)
    c.setFillColor(colors.HexColor("#b9b9c6"))
    c.drawCentredString(w / 2, h - 280, f"(BGMI: {cert.user.bgmi_name or cert.user.player_id})  took part in")
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 22)
    c.drawCentredString(w / 2, h - 315, cert.tournament.title)
    c.setFont("Helvetica", 11)
    c.setFillColor(colors.HexColor("#b9b9c6"))
    date = (cert.tournament.completed_at or cert.created_at).strftime("%d %B %Y")
    c.drawCentredString(w / 2, h - 345, f"Issued {date}  -  Certificate ID {cert.code}")
    c.drawImage(_qr(verify_url), w - 150, 50, 90, 90)
    c.setFont("Helvetica", 8)
    c.drawString(w - 150, 40, "Scan to verify")
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(60, 60, "PLAY. COMPETE. CONQUER.")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def receipt_pdf(payment, verify_url):
    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFillColor(colors.HexColor("#0b0b10"))
    c.rect(0, h - 120, w, 120, fill=1, stroke=0)
    c.setFillColor(RED)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(40, h - 60, "GODS PLAN ESPORTS")
    c.setFillColor(colors.white)
    c.setFont("Helvetica", 11)
    c.drawString(40, h - 82, "Payment Receipt")
    c.setFillColor(colors.black)
    y = h - 170
    rows = [("Receipt no.", payment.receipt_no or "-"), ("Player", payment.user.full_name), ("Player ID", payment.user.player_id),
            ("Tournament", payment.tournament.title), ("Team / entry", payment.registration.display_name),
            ("Razorpay order", payment.razorpay_order_id), ("Razorpay payment", payment.razorpay_payment_id or "-"),
            ("Mode", payment.mode), ("Status", payment.status.replace("_", " ")),
            (f"Paid at ({tz_label()})", fmt_local(payment.paid_at, "%d %b %Y %H:%M") if payment.paid_at else "-"),
            ("Amount", f"INR {payment.rupees:,.2f}")]
    for k, v in rows:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, y, k)
        c.setFont("Helvetica", 10)
        c.drawString(190, y, str(v))
        y -= 24
    c.drawImage(_qr(verify_url), w - 150, 60, 90, 90)
    c.setFont("Helvetica", 8)
    c.drawString(40, 60, "Computer-generated receipt. Entry fees are governed by the Refund Policy on the website.")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf
