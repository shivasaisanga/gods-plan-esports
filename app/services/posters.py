import io
from app.utils.tz import fmt_local, tz_label
from PIL import Image, ImageDraw, ImageFont, ImageFilter


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def tournament_poster(t):
    W, H = 1080, 1350
    img = Image.new("RGB", (W, H), "#0a0a0f")
    glow = Image.new("RGB", (W, H), "#0a0a0f")
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-300, -200, 700, 700), fill="#ff2d4a")
    gd.ellipse((500, 700, 1400, 1600), fill="#8b5cf6")
    glow = glow.filter(ImageFilter.GaussianBlur(220))
    img = Image.blend(img, glow, 0.55)
    d = ImageDraw.Draw(img)
    for i in range(-H, W, 70):
        d.line((i, H, i + H, 0), fill=(255, 255, 255, 14), width=1)
    d.rectangle((50, 50, W - 50, H - 50), outline="#ff2d4a", width=4)
    d.text((90, 100), "GODS PLAN ESPORTS", font=_font(44), fill="#ffffff")
    d.text((90, 160), "PLAY. COMPETE. CONQUER.", font=_font(26), fill="#ff2d4a")
    title = t.title.upper()
    lines, cur = [], ""
    for word in title.split():
        if len(cur + " " + word) > 16:
            lines.append(cur.strip())
            cur = word
        else:
            cur += " " + word
    lines.append(cur.strip())
    y = 330
    for ln in lines[:3]:
        d.text((90, y), ln, font=_font(110), fill="#ffffff")
        y += 125
    d.text((90, y + 30), f"BGMI  |  {t.mode_label.upper()}  |  {(t.maps or 'Erangel').upper()}", font=_font(36), fill="#c4b5fd")
    d.text((90, 850), "PRIZE POOL", font=_font(34), fill="#b9b9c6")
    d.text((90, 890), f"Rs {t.prize_pool:,}", font=_font(130), fill="#ff2d4a")
    fee = "FREE ENTRY" if not t.is_paid else f"ENTRY Rs {t.entry_fee}"
    d.text((90, 1070), fee, font=_font(48), fill="#ffffff")
    if t.starts_at:
        d.text((90, 1140), fmt_local(t.starts_at, "%d %b %Y  -  %H:%M") + " " + tz_label(), font=_font(40), fill="#ffffff")
    d.text((90, 1230), f"{t.max_slots} SLOTS  -  REGISTER NOW", font=_font(34), fill="#8b5cf6")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf
