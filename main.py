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
    priority = ["gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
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
    config = types.GenerateContentConfig(
        tools=[{"google_search": {}}]
    ) if use_search else None

    for attempt in range(3):
        for model_name in models:
            try:
                if config:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=config
                    )
                else:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=contents
                    )
                if response.text:
                    return response.text, None
            except Exception as e:
                last_error = str(e)
                if config:
                    try:
                        response = client.models.generate_content(model=model_name, contents=contents)
                        if response.text:
                            return response.text, None
                    except Exception:
                        pass
                continue
        time.sleep(2)
    return None, last_error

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

    reply, err = ask_gemini(prompt, use_search=False)
    if reply:
        send_pretty(user_id, f"📊 **Отчет по чату «{chat_title}»:**\n\n{reply}")
    else:
        bot.send_message(user_id, f"😔 Серверы Google AI сейчас перегружены. Попробуйте через минуту. ({err[:150]})")

def trigger_report_selection(user_id, spoken_hint=""):
    active_chats = [cid for cid, msgs in data["chats"].items() if msgs]
    if not active_chats:
        bot.send_message(user_id, "Пока ни из одного рабочего чата не поступило новых сообщений 📭")
        return

    if len(active_chats) == 1:
        run_analysis(active_chats[0], user_id)
        return

    # Если голосом назвали конкретный чат — ищем совпадение
    if spoken_hint:
        hint_lower = spoken_hint.lower()
        for cid in active_chats:
            title = data["titles"].get(cid, "").lower()
            if title and any(word in hint_lower for word in title.split() if len(word) > 3):
                run_analysis(cid, user_id)
                return

    markup = tg_types.InlineKeyboardMarkup()
    for cid in active_chats:
        title = data["titles"].get(cid, f"Чат {cid}")
        markup.add(tg_types.InlineKeyboardButton(text=f"📊 {title}", callback_data=f"rep_{cid}"))
    bot.send_message(user_id, "Выберите рабочий чат для отчета:", reply_markup=markup)

def is_report_request(text):
    t = text.lower()
    keywords = ["отчет", "отчёт", "репорт", "report", "сводк", "анализ чата", "проанализируй чат", "что в чате", "что там в рабочем"]
    return any(k in t for k in keywords)

@bot.message_handler(commands=['start'])
def send_welcome(message):
    send_pretty(
        message.chat.id,
        "Привет! ✨ Я твой умный ИИ-ассистент.\n\n"
        "💬 **В личке:** пиши любые вопросы или отправляй голосовые — отвечу с актуальными данными, помогу с текстами и задачами!\n"
        "🎙 **Голосовой отчет:** просто скажи в личке *«Сделай отчет»* или нажми /report.\n"
        "👥 **В рабочих чатах:** добавь меня с правами администратора, и я буду тихо фиксировать текст и голосовые.\n\n"
        "📌 **Команды:**\n"
        "• /report — получить красивый отчет по рабочему чату\n"
        "• /clear — очистить историю сообщений"
    )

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

    # 1. Голосовое в личке: проверяем, не запрос ли это на отчет
    if message.chat.type == 'private':
        bot.send_chat_action(message.chat.id, 'typing')
        transcript, _ = ask_gemini([
            "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ], use_search=False)

        if transcript and is_report_request(transcript):
            trigger_report_selection(message.from_user.id, spoken_hint=transcript)
            return

        today = datetime.now().strftime("%d.%m.%Y")
        reply, _ = ask_gemini([
            f"Сегодня {today}. Ты дружелюбный, эмпатичный и умный ИИ-ассистент. Ответь на это голосовое сообщение тепло, точно, со смайликами и по делу. Выделяй важное через **жирный текст**:",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ], use_search=True)
        if reply:
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, "Ой, не удалось разобрать голосовое 😅 Попробуй еще раз!")
        return

    # 2. Голосовое в рабочем чате
    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    reply, _ = ask_gemini([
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
        bot.send_chat_action(message.chat.id, 'typing')
        today = datetime.now().strftime("%d.%m.%Y")
        history = data["private"].setdefault(uid, [])
        history.append(f"Пользователь: {message.text}")
        context = "\n".join(history[-12:])
        prompt = (
            f"Сегодняшняя дата: {today}. Ты дружелюбный, живой, остроумный и точный ИИ-помощник в Telegram. "
            "Если вопрос касается погоды, курсов, новостей или актуальных событий — обязательно используй Google Поиск, чтобы дать точный ответ на сегодняшнюю дату. "
            "Общайся тепло, с эмоциями и подходящими смайликами 😊✨. "
            "Выделяй важные мысли через **двойные звездочки** (не используй решетки #).\n\n"
            f"История диалога:\n{context}\nАссистент:"
        )
        reply, err = ask_gemini(prompt, use_search=True)
        if reply:
            history.append(f"Ассистент: {reply}")
            data["private"][uid] = history[-12:]
            save_data(data)
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, "Ой, нейросеть сейчас немного перегружена 😅 Напиши через минутку!")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    data["chats"].setdefault(cid, []).append(f"{user_name}: {message.text}")
    save_data(data)

print("Бот запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message", "callback_query"])
