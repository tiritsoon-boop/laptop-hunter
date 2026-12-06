"""Optional notifier for the adult bot owner. Run from an adult-controlled repo.
Only the public catalog is fetched; the token and recipient remain server secrets.
"""
import json
import html
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

SITE = "https://tiritsoon-boop.github.io/laptop-hunter/"
CATALOG = SITE + "listings.json"
STATE = Path("notification-state.json")

def get_catalog():
    req = urllib.request.Request(CATALOG, headers={"User-Agent": "LaptopHunterNotifier/1.0", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=20) as res:
        data = json.loads(res.read(2_000_000))
    if not isinstance(data.get("listings"), list):
        raise ValueError("Invalid catalog")
    return data["listings"]

def listing_url(value):
    try:
        u = urllib.parse.urlsplit(value)
        return u.scheme == "https" and u.hostname in {"skelbiu.lt", "www.skelbiu.lt", "m.skelbiu.lt"}
    except (TypeError, ValueError):
        return False

def eligible(item):
    if not isinstance(item, dict):
        return False
    if not isinstance(item.get("id"), str) or not item["id"].isdigit():
        return False
    p, score = item.get("price"), item.get("score")
    if type(p) not in (int, float) or not 0 < p <= 250 or type(score) not in (int, float) or not 80 <= score <= 100:
        return False
    if not item.get("checkedAt") or not listing_url(item.get("url")):
        return False
    text = " ".join(str(item.get(k, "")) for k in ("name", "note", "checkedAt", "status"))
    return not re.search(r"не наличие|не подтверж|не удалось|непровер|устарев|уточнить наличие|уточнить цену", text, re.I)

def load_state():
    if not STATE.exists():
        return {}
    data = json.loads(STATE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid state")
    return data

def save_state(data):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE)

def make_message(item, old):
    p = item["price"]
    title = "📉 Цена снизилась" if old is not None else "🏆 Топ-находка" if item["score"] >= 90 else "🔎 Новое предложение"
    esc = lambda value: html.escape(str(value), quote=False)
    specs = " · ".join(str(item[k]) for k in ("cpu", "gpu", "ram", "ssd") if item.get(k))
    change = f"Было: {old:g} € → стало: {p:g} €" if old is not None else f"Цена: {p:g} €"
    note = str(item.get("note", ""))[:270]
    parts = [f"<b>{title}</b>", "", f"<b>{esc(str(item.get('name', 'Ноутбук'))[:120])}</b>",
             f"<b>{esc(change)}</b> · {item['score']:g}/100",
             esc(specs[:200])]
    target = item.get("targetPrice")
    if type(target) in (int, float) and 0 < target <= 250:
        parts.append(f"Цель торга: <b>{target:g} €</b>")
    tests = item.get("minecraftTests")
    if isinstance(tests, list):
        fps = next((t.get("averageFps") for t in tests if isinstance(t, dict) and type(t.get("averageFps")) in (int, float) and 0 < t["averageFps"] < 10000 and isinstance(t.get("url"), str) and t["url"].startswith("https://")), None)
    else:
        fps = None
    parts.append(f"Minecraft: {fps:g} FPS (опубликованный тест; детали в каталоге)" if fps is not None else "Minecraft: сопоставимый замер не найден")
    editing = item.get("editing")
    if isinstance(editing, dict) and isinstance(editing.get("summary"), str):
        parts.append("Монтаж: " + esc(editing["summary"][:145]))
    if note:
        parts.extend(["", "<b>Вердикт ИИ</b>", esc(note)])
    parts.extend(["", "Оценка предварительная. Проверьте наличие и состояние."])
    return "\n".join(parts)

def make_keyboard(item):
    return {"inline_keyboard":[[{"text":"Открыть в Laptop Hunter","web_app":{"url":SITE+"#item="+urllib.parse.quote(item["id"],safe="")}}],[{"text":"Оригинал объявления","url":item["url"]}]]}

def api(token, method, data):
    # Avoid logging exception URLs, because the bot token is in the request path.
    request = urllib.request.Request("https://api.telegram.org/bot" + token + "/" + method,
        data=json.dumps(data, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as res:
            response = json.loads(res.read())
        if response.get("ok") is not True:
            raise RuntimeError("Telegram rejected the request")
    except Exception:
        raise RuntimeError("Telegram request failed: check adult owner credentials and bot configuration") from None

def main():
    if "--preview" in sys.argv:
        listings = get_catalog()
        selected = [x for x in listings if eligible(x)]
        print(f"Catalog: {len(listings)} entries, {len(selected)} eligible for notification. No messages sent.")
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    recipient = os.environ.get("TELEGRAM_ADULT_CHAT_ID", "")
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"[1-9][0-9]*", recipient):
        print("Adult bot owner configuration is missing; nothing sent.")
        return 1
    chat_id = int(recipient)
    if "--welcome" in sys.argv:
        api(token, "setChatMenuButton", {"chat_id":chat_id,"menu_button":{"type":"web_app","text":"Laptop Hunter","web_app":{"url":SITE}}})
        api(token, "sendMessage", {"chat_id":chat_id,"text":"✅ Laptop Hunter подключён. Здесь будут новые проверенные предложения.","reply_markup":{"inline_keyboard":[[{"text":"Открыть каталог","web_app":{"url":SITE}}]]}})
        return 0
    sent = load_state()
    for x in get_catalog():
        if not eligible(x):
            continue
        old = sent.get(x["id"])
        if type(old) not in (float, int):
            old = None
        if old is not None and x["price"] >= old:
            continue
        text = make_message(x, old)
        keyboard = make_keyboard(x)
        # Only send an image when explicitly marked as approved for reuse.
        image = x.get("image")
        if x.get("imageApproved") is True and isinstance(image,str) and image.startswith("https://") and len(text)<=1000:
            try:
                api(token,"sendPhoto",{"chat_id":chat_id,"photo":image,"caption":text,"reply_markup":keyboard,"parse_mode":"HTML"})
            except RuntimeError:
                api(token,"sendMessage",{"chat_id":chat_id,"text":text,"reply_markup":keyboard,"parse_mode":"HTML"})
        else:
            api(token,"sendMessage",{"chat_id":chat_id,"text":text,"reply_markup":keyboard,"parse_mode":"HTML"})
        sent[x["id"]] = x["price"]
        save_state(sent)
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        # Do not log request URLs or secrets.
        print("Notification run failed (" + type(exc).__name__ + ").")
        sys.exit(1)
