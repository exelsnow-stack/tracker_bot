import os
import json
import time
import re
from datetime import datetime
import telebot
from telebot import types as tg_types
from google import genai
from google.genai import types

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
HISTORY_FILE = "history.json"

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)

def load_data():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
                d.setdefault("chats", {})
                d.setdefault("titles", {})
                d.setdefault("private", {})
                return d
        except Exception:
            pass
    return {"chats": {}, "titles": {}, "private": {}}

def save_data(data):
    try:
        tmp_file = HISTORY_FILE + ".tmp"
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_file, HISTORY_FILE)
    except Exception:
        pass

data = load_data()

def format_html(text):
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', text)
    text = re.sub(r'^#+\s*(.+)$', r'<b>\1</b>', text, flags=re.MULTILINE)
    return text

def split_smart(text, limit=3900):
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut == -1:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks

def send_pretty(chat_id, text):
    formatted = format_html(text)
    for chunk in split_smart(formatted):
        try:
            bot.send_message(chat_id, chunk, parse_mode="HTML")
        except Exception:
            clean = chunk.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
            bot.send_message(chat_id, clean)

def get_models():
    priority = ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"]
    try:
        listed = [
            m.name.replace("models/", "")
            for m in client.models.list()
            if "gemini" in m.name.lower()
            and not any(bad in m.name.lower() for bad in ["embedding", "imagen", "veo", "tts", "robotics", "exp"])
        ]
        ordered = [m for m in priority if m in listed] + [m for m in listed if m not in priority]
        return ordered if ordered else priority
    except Exception:
        return priority

def ask_gemini(contents, use_search=False):
    models = get_models()
    last_error = ""
    search_config = types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())]
    ) if use_search else None

    for attempt in range(3):
        for model_name in models:
            try:
                if use_search:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=search_config
                    )
                else:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents
                    )
                if response.text:
                    # Проверяем, действительно ли сработал поиск Google
                    used_web = False
                    try:
                        cand = response.candidates[0]
                        if getattr(cand, "grounding_metadata", None) and getattr(cand.grounding_metadata, "web_search_queries", None):
                            used_web = True
                    except Exception:
                        pass
                    return response.text, None, used_web
            except Exception as e:
                last_error = str(e)
                # Если модель не поддерживает search_config, пробуем следующую модель с поиском, а НЕ отключаем поиск молча!
                continue
        time.sleep(2)

    # Крайний резерв без поиска только если ни одна модель не смогла выполнить поиск
    if use_search:
        for model_name in models:
            try:
                response = client.models.generate_content(model=model_name, contents=contents)
                if response.text:
                    return response.text, None, False
            except Exception as e:
                last_error = str(e)
    return None, last_error, False

def get_known_groups_text():
    if not data["titles"]:
        return "Пока ни одна рабочая группа не зафиксирована."
    lines = []
    for cid, title in data["titles"].items():
        count = len(data["chats"].get(cid, []))
        lines.append(f"• {title} (сообщений в памяти: {count})")
    return "\n".join(lines)

def run_analysis(chat_id, user_id):
    cid = str(chat_id)
    chat_title = data["titles"].get(cid, "Рабочий чат")
    messages = data["chats"].get(cid, [])

    if not messages:
        bot.send_message(user_id, f"В чате «{chat_title}» пока нет новых сообщений для анализа 📭")
        return

    bot.send_message(user_id, f"⏳ Анализирую переписку из чата «{chat_title}» ({len(messages)} сообщ.), секундочку...")
    dialogue = "\n".join(messages[-150:])
    prompt = (
        f"Ты живой, внимательный бизнес-ассистент руководителя. Проанализируй переписку из рабочего чата «{chat_title}».\n"
        "Оформляй текст красиво: используй уместные смайлики и выделяй заголовки и ключевые имена через **двойные звездочки** (не используй решетки #).\n"
        "Сделай структурированный отчет по пунктам:\n"
        "1. Атмосфера в команде и поведение сотрудников.\n"
        "2. Реакция на задачи и коммуникацию.\n"
        "3. Статус выполнения задач (что готово, что в работе, риски).\n"
        "4. Короткие рекомендации руководителю.\n\n"
        f"Переписка:\n{dialogue}"
    )

    reply, err, _ = ask_gemini(prompt, use_search=False)
    if reply:
        send_pretty(user_id, f"📊 **Отчет по чату «{chat_title}»:**\n\n{reply}")
    else:
        bot.send_message(user_id, f"😔 Серверы Google AI сейчас перегружены. Попробуйте через минуту. ({err[:150]})")

def trigger_report_selection(user_id, spoken_hint=""):
    all_cids = list(data["titles"].keys())
    if not all_cids:
        bot.send_message(user_id, "Я пока не добавлен ни в один рабочий чат (или там еще не было активности после перезапуска) 📭")
        return

    if len(all_cids) == 1:
        run_analysis(all_cids[0], user_id)
        return

    if spoken_hint:
        hint_lower = spoken_hint.lower()
        for cid in all_cids:
            title = data["titles"].get(cid, "").lower()
            if title and any(word in hint_lower for word in title.split() if len(word) > 3):
                run_analysis(cid, user_id)
                return

    markup = tg_types.InlineKeyboardMarkup()
    for cid in all_cids:
        title = data["titles"].get(cid, f"Чат {cid}")
        count = len(data["chats"].get(cid, []))
        markup.add(tg_types.InlineKeyboardButton(text=f"📊 {title} ({count} сообщ.)", callback_data=f"rep_{cid}"))
    bot.send_message(user_id, "Выберите рабочий чат для отчета:", reply_markup=markup)

def is_report_request(text):
    t = text.lower()
    keywords = [
        "отчет", "отчёт", "репорт", "report", "сводк", "анализ чата",
        "проанализируй чат", "что в чате", "что там в рабочем", "разбор чата", "посмотри чат"
    ]
    return any(k in t for k in keywords)

def is_groups_list_request(text):
    t = text.lower()
    keywords = ["каким группам", "каких группах", "список групп", "список чатов", "какие чаты", "какие группы", "где ты добавлен"]
    return any(k in t for k in keywords)

@bot.my_chat_member_handler()
def handle_my_chat_member(update):
    chat = update.chat
    if chat.type in ['group', 'supergroup']:
        cid = str(chat.id)
        status = update.new_chat_member.status
        if status in ['member', 'administrator']:
            data["titles"][cid] = chat.title or "Рабочий чат"
            data["chats"].setdefault(cid, [])
            save_data(data)
        elif status in ['left', 'kicked']:
            data["titles"].pop(cid, None)
            data["chats"].pop(cid, None)
            save_data(data)

@bot.message_handler(commands=['start'])
def send_welcome(message):
    send_pretty(
        message.chat.id,
        "Привет! ✨ Я твой умный ИИ-ассистент с живым поиском в Google.\n\n"
        "💬 **В личке (текстом или голосом):** спрашивай любые актуальные данные — курсы валют, цены на отели, рестораны, билеты, погоду или новости.\n"
        "📊 **Отчеты по чатам:** напиши или скажи голосом *«Сделай отчет»* (или нажми /report).\n"
        "📋 **Список групп:** спроси *«В каких ты группах?»* или нажми /chats.\n"
        "🧹 **Очистка истории:** нажми /clear."
    )

@bot.message_handler(commands=['chats'])
def list_chats_cmd(message):
    send_pretty(message.chat.id, f"📋 **Подключенные рабочие группы:**\n\n{get_known_groups_text()}")

@bot.message_handler(commands=['clear'])
def clear_history(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        cid = str(message.chat.id)
        data["chats"][cid] = []
        save_data(data)
        bot.send_message(user_id, f"🧹 История рабочего чата «{message.chat.title}» очищена.")
    else:
        data["private"][str(user_id)] = []
        save_data(data)
        bot.send_message(user_id, "🧹 Наш личный диалог очищен, можем начать с чистого листа! ✨")

@bot.message_handler(commands=['report'])
def make_report(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        data["titles"][str(message.chat.id)] = message.chat.title or "Рабочий чат"
        save_data(data)
        run_analysis(message.chat.id, user_id)
        return
    trigger_report_selection(user_id)

@bot.callback_query_handler(func=lambda call: call.data.startswith("rep_"))
def callback_report(call):
    bot.answer_callback_query(call.id)
    cid = call.data.replace("rep_", "")
    run_analysis(cid, call.from_user.id)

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
        transcript, _, _ = ask_gemini([
            "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ], use_search=False)

        if transcript:
            if is_report_request(transcript):
                trigger_report_selection(message.from_user.id, spoken_hint=transcript)
                return
            if is_groups_list_request(transcript):
                send_pretty(message.chat.id, f"📋 **Я сейчас подключен к этим группам:**\n\n{get_known_groups_text()}")
                return

        today = datetime.now().strftime("%d.%m.%Y")
        groups_info = get_known_groups_text()
        query_text = transcript if transcript else "Голосовой запрос пользователя"
        reply, _, used_web = ask_gemini(
            f"Сегодняшняя точная дата: {today}. Ты живой, умный ИИ-ассистент. "
            "Пользователь задал вопрос голосом: «" + query_text + "». "
            "ОБЯЗАТЕЛЬНО выполни поиск в Google, чтобы найти точные актуальные данные, цены (отели, рестораны, билеты), курсы валют ЦБ/рынка, погоду или новости на дату " + today + ". "
            "Не бери старые цифры из памяти! Если данные из поиска не найдены — честно предупреди об этом. "
            f"Рабочие группы Telegram, где ты состоишь:\n{groups_info}\n"
            "Ответь тепло, со смайликами и выделяй важное через **двойные звездочки** (без решеток #).",
            use_search=True
        )
        if reply:
            badge = "\n\n🌐 <i>Проверено в Google Поиске</i>" if used_web else "\n\n⚠️ <i>Ответ без доступа к поиску (возможна погрешность)</i>"
            send_pretty(message.chat.id, reply + badge)
        else:
            bot.send_message(message.chat.id, "Ой, не удалось разобрать голосовое 😅 Попробуй еще раз!")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    reply, _, _ = ask_gemini([
        "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
        types.Part.from_bytes(data=audio_bytes, mime_type=mime)
    ], use_search=False)
    if reply:
        data["chats"].setdefault(cid, []).append(f"{user_name} (голосовое): {reply.strip()}")
    else:
        data["chats"].setdefault(cid, []).append(f"{user_name}: [отправил голосовое сообщение]")
    save_data(data)

@bot.message_handler(content_types=['text'])
def handle_text(message):
    if not message.text or message.text.startswith('/'):
        return

    if message.chat.type == 'private':
        uid = str(message.from_user.id)
        if is_report_request(message.text):
            trigger_report_selection(message.from_user.id, spoken_hint=message.text)
            return
        if is_groups_list_request(message.text):
            send_pretty(message.chat.id, f"📋 **Я сейчас подключен к этим группам:**\n\n{get_known_groups_text()}")
            return

        bot.send_chat_action(message.chat.id, 'typing')
        today = datetime.now().strftime("%d.%m.%Y")
        groups_info = get_known_groups_text()
        history = data["private"].setdefault(uid, [])
        history.append(f"Пользователь: {message.text}")
        context = "\n".join(history[-10:])
        prompt = (
            f"Сегодняшняя точная дата: {today}. Ты живой, внимательный и максимально точный ИИ-помощник в Telegram. "
            "Для ответа на текущий вопрос пользователя ОБЯЗАТЕЛЬНО используй инструмент Google Search, чтобы получить свежие реальные данные на " + today + " "
            "(курсы валют ЦБ и биржи, цены на отели, рестораны, авиабилеты, погоду, адреса, свежие события). "
            "Категорически запрещено называть устаревшие цифры из 2024–2025 годов! "
            f"Рабочие группы Telegram, к которым ты подключен:\n{groups_info}\n"
            "Общайся тепло, со смайликами 😊✨ и выделяй важное через **двойные звездочки** (не используй решетки #).\n\n"
            f"История диалога:\n{context}\nАссистент:"
        )
        reply, err, used_web = ask_gemini(prompt, use_search=True)
        if reply:
            history.append(f"Ассистент: {reply}")
            data["private"][uid] = history[-10:]
            save_data(data)
            badge = "\n\n🌐 <i>Проверено в Google Поиске</i>" if used_web else "\n\n⚠️ <i>Поиск Google не сработал на ключе (ответ из памяти модели)</i>"
            send_pretty(message.chat.id, reply + badge)
        else:
            bot.send_message(message.chat.id, "Ой, нейросеть сейчас немного перегружена 😅 Напиши через минутку!")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    data["chats"].setdefault(cid, []).append(f"{user_name}: {message.text}")
    save_data(data)

print("Бот запущен!")
bot.polling(
    none_stop=True,
    allowed_updates=["message", "edited_message", "callback_query", "my_chat_member"]
)
