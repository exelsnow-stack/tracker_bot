import os
import json
import re
import smtplib
import mimetypes
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
import telebot
from telebot import types as tg_types
from google import genai
from google.genai import types
from duckduckgo_search import DDGS

# Переменные окружения из Bothost
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

SMTP_SERVER = os.environ.get("SMTP_SERVER", "smtp.yandex.ru")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))
SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "")
SENDER_PASSWORD = os.environ.get("SENDER_PASSWORD", "")
RECIPIENT_EMAIL = os.environ.get("RECIPIENT_EMAIL", "")

HISTORY_FILE = "history.json"
FILES_DIR = "chat_files"
os.makedirs(FILES_DIR, exist_ok=True)

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)


def get_moscow_now():
    msk = timezone(timedelta(hours=3))
    return datetime.now(msk).strftime("%d.%m.%Y, %H:%M (МСК)")


def load_data():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                d.setdefault("chats", {})
                d.setdefault("titles", {})
                d.setdefault("private", {})
                d.setdefault("files", {})
                d.setdefault("cursors", {})
                return d
        except Exception:
            pass
    return {"chats": {}, "titles": {}, "private": {}, "files": {}, "cursors": {}}


def save_data(data):
    try:
        tmp_file = HISTORY_FILE + ".tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, HISTORY_FILE)
    except Exception:
        pass


data = load_data()


def get_chat_cursors(cid: str):
    cur = data["cursors"].setdefault(cid, {"tg_msg": 0, "mail_msg": 0, "mail_file": 0})
    cur.setdefault("tg_msg", 0)
    cur.setdefault("mail_msg", 0)
    cur.setdefault("mail_file", 0)
    # Защита на случай ручной очистки истории
    total_msgs = len(data["chats"].get(cid, []))
    total_files = len(data["files"].get(cid, []))
    if cur["tg_msg"] > total_msgs:
        cur["tg_msg"] = 0
    if cur["mail_msg"] > total_msgs:
        cur["mail_msg"] = 0
    if cur["mail_file"] > total_files:
        cur["mail_file"] = 0
    return cur


def format_html(text):
    text = re.sub(r'\[\d+(?:,\s*\d+)*\]', '', text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', text)
    text = re.sub(r'^#+\s*(.+)$', r'<b>\1</b>', text, flags=re.MULTILINE)
    return text.strip()


def split_smart(text, limit=3900):
    chunks = []
    while len(text) > limit:
        split_at = text.rfind('\n', 0, limit)
        if split_at == -1:
            split_at = limit
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip('\n')
    if text:
        chunks.append(text)
    return chunks


def send_pretty(chat_id, text):
    formatted = format_html(text)
    for chunk in split_smart(formatted):
        try:
            bot.send_message(chat_id, chunk, parse_mode="HTML")
        except Exception:
            clean = re.sub(r'</?(b|i)>', '', chunk)
            bot.send_message(chat_id, clean)


def get_active_models():
    priority = [
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash"
    ]
    try:
        listed = [
            m.name.replace("models/", "")
            for m in client.models.list()
            if "gemini" in m.name.lower()
            and not any(bad in m.name.lower() for bad in ["embedding", "imagen", "veo", "tts", "robotics", "2.0", "2.5-flash-lite"])
        ]
        ordered = [m for m in priority if m in listed] + [m for m in listed if m not in priority]
        return ordered[:4] if ordered else priority[:3]
    except Exception:
        return priority[:3]


def ask_gemini(contents):
    models = get_active_models()
    last_error = ""
    cfg = types.GenerateContentConfig(temperature=0.3)
    for model_name in models:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=cfg
            )
            if response and response.text:
                return response.text, None
        except Exception as e:
            last_error = str(e)
            continue
    return None, last_error


def web_search(query: str) -> str:
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, region="ru-ru", max_results=4))
        if not results:
            return ""
        lines = []
        for r in results:
            lines.append(f"- {r.get('title', '')}: {r.get('body', '')}")
        return "\n".join(lines)
    except Exception:
        return ""


def is_report_request(text):
    t = text.lower().strip()
    triggers = [
        "отчет", "отчёт", "анализ чата", "анализ группы",
        "сводк", "что там в чате", "что там в группе",
        "как дела в чате", "как дела в группе", "проанализируй чат"
    ]
    return any(w in t for w in triggers)


def get_groups_summary_text():
    if not data["titles"]:
        return "Пока нет ни одной подключённой рабочей группы. Добавьте меня в группу и напишите туда любое сообщение."
    lines = []
    for cid, title in data["titles"].items():
        msgs = data["chats"].get(cid, [])
        files = data["files"].get(cid, [])
        cur = get_chat_cursors(cid)
        new_tg = max(0, len(msgs) - cur["tg_msg"])
        new_mail = max(0, len(msgs) - cur["mail_msg"])
        new_files = max(0, len(files) - cur["mail_file"])
        lines.append(
            f"• <b>{title}</b> — новых для Telegram: {new_tg}, новых для почты: {new_mail} (вложений: {new_files})"
        )
    return "\n".join(lines)


def generate_short_summary(chat_title: str, messages: list):
    dialogue = "\n".join(messages[-250:])
    prompt = (
        f"Сегодня {get_moscow_now()}. Ты бизнес-ассистент руководителя.\n"
        f"Сделай максимально короткое, сухое и деловое резюме новых сообщений из чата «{chat_title}».\n"
        "НЕ пиши про атмосферу, эмоции или общие рассуждения. Только факты по пунктам:\n"
        "1. **Задачи** (кто за что отвечает).\n"
        "2. **Сроки** (дедлайны, даты, время, если упоминались).\n"
        "3. **Итоги и статусы** (что сделано, какие решения приняты, что в работе).\n\n"
        f"Переписка:\n{dialogue}"
    )
    return ask_gemini(prompt)


def send_report_email(chat_title: str, summary: str, messages: list, file_paths: list):
    if not (SENDER_EMAIL and SENDER_PASSWORD and RECIPIENT_EMAIL):
        raise ValueError("Не заполнены настройки почты (SENDER_EMAIL, SENDER_PASSWORD, RECIPIENT_EMAIL) в Bothost.")

    full_log = "\n".join(messages)
    body_text = (
        f"Отчёт по рабочему чату «{chat_title}» (только новые события с прошлой выгрузки)\n"
        f"Дата выгрузки: {get_moscow_now()}\n"
        f"{'='*48}\n\n"
        f"КРАТКОЕ РЕЗЮМЕ (ЗАДАЧИ, СРОКИ, ИТОГИ):\n"
        f"{summary}\n\n"
        f"{'='*48}\n\n"
        f"ПОЛНАЯ ВЕТКА НОВЫХ СОБЫТИЙ (ДЛЯ АНАЛИЗА В CHATGPT):\n"
        f"{full_log}"
    )

    valid_files = [p for p in file_paths if os.path.exists(p)]
    max_batch_bytes = 20 * 1024 * 1024  # Лимит 20 МБ на одно письмо

    batches = []
    current_batch = []
    current_size = 0

    for fp in valid_files:
        fsize = os.path.getsize(fp)
        if current_batch and (current_size + fsize > max_batch_bytes):
            batches.append(current_batch)
            current_batch = [fp]
            current_size = fsize
        else:
            current_batch.append(fp)
            current_size += fsize

    if current_batch or not batches:
        batches.append(current_batch)

    total_parts = len(batches)
    with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, timeout=30) as server:
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        for idx, batch in enumerate(batches, start=1):
            msg = EmailMessage()
            part_suffix = f" (Часть {idx} из {total_parts})" if total_parts > 1 else ""
            msg["Subject"] = f"Отчёт из чата «{chat_title}» — {datetime.now().strftime('%d.%m.%Y')}{part_suffix}"
            msg["From"] = SENDER_EMAIL
            msg["To"] = RECIPIENT_EMAIL

            if idx == 1:
                msg.set_content(body_text)
            else:
                msg.set_content(f"Продолжение вложений из чата «{chat_title}»{part_suffix}.")

            for fp in batch:
                with open(fp, "rb") as f:
                    file_data = f.read()
                filename = os.path.basename(fp)
                ctype, _ = mimetypes.guess_type(fp)
                if ctype and "/" in ctype:
                    maintype, subtype = ctype.split("/", 1)
                else:
                    maintype, subtype = "application", "octet-stream"
                msg.add_attachment(
                    file_data,
                    maintype=maintype,
                    subtype=subtype,
                    filename=filename
                )
            server.send_message(msg)


def clear_chat_storage(cid: str):
    data["chats"][cid] = []
    for fp in data["files"].get(cid, []):
        try:
            if os.path.exists(fp):
                os.remove(fp)
        except Exception:
            pass
    data["files"][cid] = []
    data["cursors"][cid] = {"tg_msg": 0, "mail_msg": 0, "mail_file": 0}
    save_data(data)


def cleanup_sent_files_if_needed(cid: str):
    cur = get_chat_cursors(cid)
    all_files = data["files"].get(cid, [])
    sent_files = all_files[:cur["mail_file"]]
    for fp in sent_files:
        try:
            if os.path.exists(fp):
                os.remove(fp)
        except Exception:
            pass


def ask_delivery_method(cid: str, user_id: int):
    chat_title = data["titles"].get(cid, "Рабочий чат")
    msgs = data["chats"].get(cid, [])
    files = data["files"].get(cid, [])
    cur = get_chat_cursors(cid)

    new_tg_count = max(0, len(msgs) - cur["tg_msg"])
    new_mail_count = max(0, len(msgs) - cur["mail_msg"])
    new_files_count = max(0, len(files) - cur["mail_file"])

    if new_tg_count == 0 and new_mail_count == 0:
        bot.send_message(user_id, f"В чате «{chat_title}» с момента прошлого отчёта новых сообщений пока нет 📭")
        return

    markup = tg_types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        tg_types.InlineKeyboardButton(
            text=f"📱 Резюме сюда в Telegram (новых: {new_tg_count})",
            callback_data=f"send_tg_{cid}"
        ),
        tg_types.InlineKeyboardButton(
            text=f"📧 Выгрузка на почту начальнику (новых: {new_mail_count}, влож.: {new_files_count})",
            callback_data=f"send_mail_{cid}"
        )
    )
    bot.send_message(
        user_id,
        f"📊 Чат «{chat_title}»\nВыберите, куда отправить новые события:",
        reply_markup=markup
    )


def trigger_report_flow(user_id, query_text=""):
    active_chats = list(data["titles"].keys())
    if not active_chats:
        bot.send_message(user_id, "Пока ни одного рабочего чата не подключено 📭")
        return

    if query_text:
        q = query_text.lower()
        for cid in active_chats:
            title = data["titles"].get(cid, "").lower()
            if title and title in q:
                ask_delivery_method(cid, user_id)
                return

    # Оставляем в списке те чаты, где есть хоть какие-то новые сообщения для ТГ или почты
    chats_with_news = []
    for cid in active_chats:
        msgs = data["chats"].get(cid, [])
        cur = get_chat_cursors(cid)
        if len(msgs) > cur["tg_msg"] or len(msgs) > cur["mail_msg"]:
            chats_with_news.append(cid)

    if not chats_with_news:
        bot.send_message(user_id, "Во всех рабочих чатах с прошлого отчёта новых сообщений пока нет 📭")
        return

    if len(chats_with_news) == 1:
        ask_delivery_method(chats_with_news[0], user_id)
    else:
        markup = tg_types.InlineKeyboardMarkup(row_width=1)
        for cid in chats_with_news:
            title = data["titles"].get(cid, f"Чат {cid}")
            msgs = data["chats"].get(cid, [])
            cur = get_chat_cursors(cid)
            cnt = max(len(msgs) - cur["tg_msg"], len(msgs) - cur["mail_msg"])
            markup.add(
                tg_types.InlineKeyboardButton(
                    text=f"📊 {title} (новых: {cnt})",
                    callback_data=f"pick_{cid}"
                )
            )
        bot.send_message(user_id, "Выберите рабочий чат для отчёта:", reply_markup=markup)


@bot.my_chat_member_handler()
def track_group_membership(event):
    if event.chat.type in ['group', 'supergroup']:
        cid = str(event.chat.id)
        status = event.new_chat_member.status
        if status in ['member', 'administrator']:
            data["titles"][cid] = event.chat.title or "Рабочий чат"
            data["chats"].setdefault(cid, [])
            data["files"].setdefault(cid, [])
            get_chat_cursors(cid)
            save_data(data)
        elif status in ['left', 'kicked']:
            data["titles"].pop(cid, None)
            clear_chat_storage(cid)
            data["chats"].pop(cid, None)
            data["files"].pop(cid, None)
            data["cursors"].pop(cid, None)
            save_data(data)


@bot.message_handler(commands=['start'])
def send_welcome(message):
    send_pretty(
        message.chat.id,
        "Привет! ✨ Я твой обновлённый ИИ-ассистент Buddy.\n\n"
        "💬 **В личке:** отвечаю на вопросы с проверкой фактов через поиск в интернете.\n"
        "👥 **В рабочих чатах:** собираю переписку, расшифровываю голосовые и сохраняю фото, файлы и аудио.\n"
        "🔖 **Умная закладка:** каждый отчёт включает строго новые события с момента прошлой выгрузки.\n\n"
        "📌 **Команды:**\n"
        "• /report — получить отчёт по новым событиям (в Telegram или на почту)\n"
        "• /chats — список подключённых групп и счётчик новых сообщений\n"
        "• /clear — полностью очистить историю"
    )


@bot.message_handler(commands=['chats'])
def list_chats(message):
    send_pretty(message.chat.id, f"👥 **Подключённые рабочие группы:**\n\n{get_groups_summary_text()}")


@bot.message_handler(commands=['clear'])
def clear_history(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        cid = str(message.chat.id)
        clear_chat_storage(cid)
        bot.send_message(user_id, f"🧹 История и файлы рабочего чата «{message.chat.title}» полностью очищены.")
    else:
        data["private"][str(user_id)] = []
        save_data(data)
        bot.send_message(user_id, "🧹 Наш личный диалог очищен! ✨")


@bot.message_handler(commands=['report'])
def make_report(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        cid = str(message.chat.id)
        data["titles"][cid] = message.chat.title or "Рабочий чат"
        save_data(data)
        ask_delivery_method(cid, user_id)
        return
    trigger_report_flow(user_id)


@bot.callback_query_handler(func=lambda call: call.data.startswith(("pick_", "send_tg_", "send_mail_")))
def callback_router(call):
    bot.answer_callback_query(call.id)
    user_id = call.from_user.id

    if call.data.startswith("pick_"):
        cid = call.data.replace("pick_", "")
        ask_delivery_method(cid, user_id)
        return

    if call.data.startswith("send_tg_"):
        cid = call.data.replace("send_tg_", "")
        chat_title = data["titles"].get(cid, "Рабочий чат")
        all_msgs = data["chats"].get(cid, [])
        cur = get_chat_cursors(cid)
        new_msgs = all_msgs[cur["tg_msg"]:]

        if not new_msgs:
            bot.send_message(user_id, f"В чате «{chat_title}» новых сообщений для Telegram пока нет 📭")
            return

        bot.send_message(user_id, f"⏳ Готовлю краткую сводку по {len(new_msgs)} новым сообщениям из чата «{chat_title}»...")
        summary, err = generate_short_summary(chat_title, new_msgs)
        if summary:
            # Сдвигаем закладку для Telegram
            cur["tg_msg"] = len(all_msgs)
            save_data(data)
            send_pretty(user_id, f"📊 **Краткий отчёт по чату «{chat_title}» (новых: {len(new_msgs)}):**\n\n{summary}")
        else:
            bot.send_message(user_id, f"Ошибка генерации сводки: {err[:180]}")
        return

    if call.data.startswith("send_mail_"):
        cid = call.data.replace("send_mail_", "")
        chat_title = data["titles"].get(cid, "Рабочий чат")
        all_msgs = data["chats"].get(cid, [])
        all_files = data["files"].get(cid, [])
        cur = get_chat_cursors(cid)

        new_msgs = all_msgs[cur["mail_msg"]:]
        new_files = all_files[cur["mail_file"]:]

        if not new_msgs:
            bot.send_message(user_id, f"В чате «{chat_title}» новых сообщений для отправки на почту пока нет 📭")
            return

        bot.send_message(
            user_id,
            f"⏳ Формирую резюме и отправляю {len(new_msgs)} новых сообщений и {len(new_files)} вложений на почту..."
        )
        summary, _ = generate_short_summary(chat_title, new_msgs)
        summary = summary or "Не удалось сформировать автоматическое резюме."

        try:
            send_report_email(chat_title, summary, new_msgs, new_files)
            # Сдвигаем закладку для почты и удаляем отправленные файлы с диска, чтобы не забивать память сервера
            cur["mail_msg"] = len(all_msgs)
            cur["mail_file"] = len(all_files)
            cleanup_sent_files_if_needed(cid)
            save_data(data)
            bot.send_message(
                user_id,
                f"✅ Отправлено на почту: {len(new_msgs)} новых сообщений и {len(new_files)} вложений из чата «{chat_title}»!"
            )
        except Exception as e:
            bot.send_message(user_id, f"❌ Ошибка при отправке письма: {e}")


def save_attachment_from_tg(cid: str, file_id: str, prefix: str, orig_name: str):
    try:
        file_info = bot.get_file(file_id)
        downloaded = bot.download_file(file_info.file_path)
        chat_folder = os.path.join(FILES_DIR, cid.replace("-", "m"))
        os.makedirs(chat_folder, exist_ok=True)
        safe_name = re.sub(r'[^a-zA-Z0-9а-яА-Я._-]', '_', orig_name)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        full_path = os.path.join(chat_folder, f"{ts}_{prefix}_{safe_name}")
        with open(full_path, "wb") as f:
            f.write(downloaded)
        data["files"].setdefault(cid, []).append(full_path)
        return os.path.basename(full_path)
    except Exception:
        return None


@bot.message_handler(content_types=['photo', 'document'])
def save_group_media(message):
    if message.chat.type == 'private':
        return
    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    caption = f" — комментарий: «{message.caption}»" if message.caption else ""

    if message.photo:
        file_id = message.photo[-1].file_id
        saved_name = save_attachment_from_tg(cid, file_id, "photo", "image.jpg")
        label = saved_name or "фото"
        data["chats"].setdefault(cid, []).append(f"{user_name}: [Прикрепил фото: {label}]{caption}")
    elif message.document:
        file_id = message.document.file_id
        orig_name = message.document.file_name or "document.bin"
        saved_name = save_attachment_from_tg(cid, file_id, "doc", orig_name)
        label = saved_name or orig_name
        data["chats"].setdefault(cid, []).append(f"{user_name}: [Прикрепил файл: {label}]{caption}")
    save_data(data)


@bot.message_handler(content_types=['voice', 'audio'])
def save_voice_messages(message):
    file_id = message.voice.file_id if message.voice else message.audio.file_id
    mime = "audio/ogg" if message.voice else (message.audio.mime_type or "audio/mp3")
    try:
        file_info = bot.get_file(file_id)
        audio_bytes = bot.download_file(file_info.file_path)
    except Exception:
        return

    if message.chat.type == 'private':
        bot.send_chat_action(message.chat.id, 'typing')
        transcript, _ = ask_gemini([
            "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ])
        if transcript and is_report_request(transcript):
            trigger_report_flow(message.from_user.id, transcript)
            return
        groups_info = ", ".join(data["titles"].values()) if data["titles"] else "пока нет подключённых групп"
        sys_prompt = (
            f"Сегодня {get_moscow_now()}. Ты точный ИИ-ассистент в Telegram. "
            f"Подключённые рабочие группы: {groups_info}. "
            "Выделяй главное через **двойные звездочки**."
        )
        reply, err = ask_gemini([
            sys_prompt,
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ])
        if reply:
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, f"Ошибка Google AI: {err[:180]}")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    ext = "ogg" if message.voice else "mp3"
    orig_audio_name = (message.audio.file_name if (message.audio and message.audio.file_name) else f"voice.{ext}")
    saved_audio = save_attachment_from_tg(cid, file_id, "audio", orig_audio_name)
    audio_tag = f" [аудиофайл: {saved_audio}]" if saved_audio else ""

    reply, _ = ask_gemini([
        "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
        types.Part.from_bytes(data=audio_bytes, mime_type=mime)
    ])
    if reply:
        data["chats"].setdefault(cid, []).append(f"{user_name} (голосовое{audio_tag}): {reply.strip()}")
    else:
        data["chats"].setdefault(cid, []).append(f"{user_name}: [отправил голосовое сообщение{audio_tag}]")
    save_data(data)


@bot.message_handler(content_types=['text'])
def handle_text(message):
    if not message.text or message.text.startswith('/'):
        return

    if message.chat.type == 'private':
        if is_report_request(message.text):
            trigger_report_flow(message.from_user.id, message.text)
            return

        uid = str(message.from_user.id)
        bot.send_chat_action(message.chat.id, 'typing')
        history = data["private"].setdefault(uid, [])
        history.append(f"Пользователь: {message.text}")
        context = "\n".join(history[-12:])
        groups_info = ", ".join(data["titles"].values()) if data["titles"] else "пока нет подключённых групп"

        search_snippets = web_search(message.text)
        search_block = (
            f"\nАктуальные результаты поиска в интернете по запросу пользователя:\n{search_snippets}\n"
            if search_snippets else ""
        )

        prompt = (
            f"Сегодня {get_moscow_now()}. Ты точный, честный ИИ-ассистент в Telegram. "
            f"Подключённые рабочие группы бота: {groups_info}. "
            "Опирайся на результаты поиска ниже, если вопрос касается фактов, новостей, цен или актуальных событий. "
            "Если точных данных нет — честно скажи об этом, не выдумывай. "
            "Выделяй главное через **двойные звездочки** (не используй решетки #).\n"
            f"{search_block}\n"
            f"История диалога:\n{context}\nАссистент:"
        )
        reply, err = ask_gemini(prompt)
        if reply:
            history.append(f"Ассистент: {reply}")
            data["private"][uid] = history[-12:]
            save_data(data)
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, f"Ошибка Google AI: {err[:180]}")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    data["chats"].setdefault(cid, []).append(f"{user_name}: {message.text}")
    save_data(data)


print("Бот Buddy запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message", "callback_query", "my_chat_member"])
