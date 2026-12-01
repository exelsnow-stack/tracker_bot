import os
import json
import time
import re
from datetime import datetime, timezone, timedelta
import telebot
from telebot import types as tg_types
from google import genai
from google.genai import types

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
HISTORY_FILE = "history.json"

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
                return d
        except Exception:
            pass
    return {"chats": {}, "titles": {}, "private": {}}


def save_data(data):
    tmp = HISTORY_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, HISTORY_FILE)
    except Exception:
        pass


data = load_data()


def clean_and_format_html(text):
    # Удаляем технические ссылки-источники вида [1], [2, 3], если поиск их подставляет
    text = re.sub(r'\s*\[\d+(?:,\s*\d+)*\]', '', text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', text)
    text = re.sub(r'^#+\s*(.+)$', r'<b>\1</b>', text, flags=re.MULTILINE)
    return text.strip()


def split_smart(text, limit=3800):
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
    formatted = clean_and_format_html(text)
    for chunk in split_smart(formatted, 3800):
        try:
            bot.send_message(chat_id, chunk, parse_mode="HTML")
        except Exception:
            clean = re.sub(r'</?(?:b|i)>', '', chunk)
            bot.send_message(chat_id, clean)


def ask_gemini(contents, use_search=False, system_instruction=None):
    models = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
    last_error = ""

    config_kwargs = {"temperature": 0.2 if use_search else 0.6}
    if system_instruction:
        config_kwargs["system_instruction"] = system_instruction
    if use_search:
        config_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]

    cfg = types.GenerateContentConfig(**config_kwargs)

    for attempt in range(2):
        for model_name in models:
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=cfg
                )
                if response and response.text:
                    return response.text.strip(), None
            except Exception as e:
                last_error = str(e)
                continue
        if attempt == 0:
            time.sleep(1.5)

    return None, last_error


def get_known_groups_text():
    if not data["titles"]:
        return "пока нет сохранённых рабочих групп (напишите 1 сообщение в группу с ботом, чтобы он её запомнил)"
    return ", ".join([f"«{title}»" for title in data["titles"].values()])


def build_personal_system_prompt():
    now_str = get_moscow_now()
    groups_str = get_known_groups_text()
    return (
        f"Ты живой, дружелюбный и максимально точный ИИ-помощник в Telegram. Текущие дата и время: {now_str}.\n"
        "ПРАВИЛА ТОЧНОСТИ И ПОИСКА:\n"
        "1. Для ЛЮБЫХ вопросов о реальном мире (курсы валют ЦБ и банков, цены на отели, рестораны, билеты, товары, "
        "адреса, графики работы, погода, новости, события, законы) ОБЯЗАТЕЛЬНО используй инструмент Google Search.\n"
        "2. Строго опирайся ТОЛЬКО на свежие данные, найденные в поиске Google на текущую дату. "
        "Категорически запрещено выдумывать цифры или брать старые значения из памяти!\n"
        "3. Если в поиске Google нет точных данных по запросу — честно скажи об этом, не фантазируй.\n"
        f"4. Подключённые рабочие группы пользователя: {groups_str}.\n"
        "5. Оформляй ответ тепло, со смайликами, выделяй важное через **двойные звездочки** (не используй решётки #)."
    )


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
        f"Проанализируй переписку из рабочего чата «{chat_title}» (текущее время: {get_moscow_now()}).\n"
        "Оформляй текст красиво: используй уместные смайлики и выделяй заголовки и ключевые имена через **двойные звездочки** (без решёток #).\n"
        "Сделай структурированный отчёт по пунктам:\n"
        "1. Атмосфера в команде и поведение сотрудников.\n"
        "2. Реакция на задачи и коммуникацию.\n"
        "3. Статус выполнения задач (что готово, что в работе, риски).\n"
        "4. Короткие рекомендации руководителю.\n\n"
        f"Переписка:\n{dialogue}"
    )

    reply, err = ask_gemini(
        prompt,
        use_search=False,
        system_instruction="Ты внимательный, объективный бизнес-ассистент руководителя. Не додумывай факты, которых не было в переписке."
    )
    if reply:
        send_pretty(user_id, f"📊 **Отчёт по чату «{chat_title}»:**\n\n{reply}")
    else:
        bot.send_message(user_id, f"😔 Не удалось получить ответ от Google AI. Ошибка: {err[:180]}")


def trigger_report_flow(user_id, query_text=""):
    active_chats = [cid for cid, msgs in data["chats"].items() if msgs]
    if not active_chats:
        bot.send_message(user_id, "Пока ни из одного рабочего чата не поступило новых сообщений 📭")
        return

    q = query_text.lower()
    for cid in active_chats:
        title = data["titles"].get(cid, "").lower()
        if title and title in q:
            run_analysis(cid, user_id)
            return

    if len(active_chats) == 1:
        run_analysis(active_chats[0], user_id)
    else:
        markup = tg_types.InlineKeyboardMarkup()
        for cid in active_chats:
            title = data["titles"].get(cid, f"Чат {cid}")
            markup.add(tg_types.InlineKeyboardButton(text=f"📊 {title}", callback_data=f"rep_{cid}"))
        bot.send_message(user_id, "Выберите рабочий чат для отчёта:", reply_markup=markup)


def is_report_request(text):
    t = text.lower()
    keywords = [
        "сделай отчет", "сделай отчёт", "отчет по чату", "отчёт по чату",
        "анализ чата", "сводку по чату", "что там в чате", "что там в группе"
    ]
    return any(k in t for k in keywords)


@bot.my_chat_member_handler()
def track_group_join(event):
    if event.chat.type != 'private':
        cid = str(event.chat.id)
        data["titles"][cid] = event.chat.title or "Рабочий чат"
        data["chats"].setdefault(cid, [])
        save_data(data)


@bot.message_handler(commands=['start'])
def send_welcome(message):
    send_pretty(
        message.chat.id,
        "Привет! ✨ Я твой умный ИИ-ассистент.\n\n"
        "💬 **В личке:** пиши или записывай голосовые — проверяю актуальные цены на отели и рестораны, курсы валют, погоду и новости через поиск Google!\n"
        "👥 **В рабочих чатах:** добавь меня с правами администратора, и я буду фиксировать текст и голосовые.\n\n"
        "📌 **Команды:**\n"
        "• /report — отчёт по рабочему чату (можно также сказать голосом «Сделай отчёт»)\n"
        "• /chats — список подключённых рабочих групп\n"
        "• /clear — очистить историю сообщений"
    )


@bot.message_handler(commands=['chats'])
def list_chats(message):
    send_pretty(message.chat.id, f"👥 **Подключённые рабочие группы:**\n{get_known_groups_text()}")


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
        bot.send_message(user_id, "🧹 Наш личный диалог очищён, можем начать с чистого листа! ✨")


@bot.message_handler(commands=['report'])
def make_report(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        data["titles"][str(message.chat.id)] = message.chat.title or "Рабочий чат"
        save_data(data)
        run_analysis(message.chat.id, user_id)
        return
    trigger_report_flow(user_id)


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
        transcript, _ = ask_gemini([
            "Расшифруй это голосовое сообщение дословно на русском языке, без комментариев:",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)
        ], use_search=False)

        if not transcript:
            bot.send_message(message.chat.id, "Не удалось распознать голосовое 😔 Попробуй ещё раз!")
            return

        if is_report_request(transcript):
            trigger_report_flow(message.from_user.id, transcript)
            return

        uid = str(message.from_user.id)
        history = data["private"].setdefault(uid, [])
        history.append(f"Пользователь: {transcript}")
        context = "\n".join(history[-10:])
        prompt = f"История диалога:\n{context}\n\nОтветь на последнее сообщение пользователя, используя поиск Google для проверки всех фактов и цен."
        reply, err = ask_gemini(
            prompt,
            use_search=True,
            system_instruction=build_personal_system_prompt()
        )
        if reply:
            history.append(f"Ассистент: {reply}")
            data["private"][uid] = history[-10:]
            save_data(data)
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, f"Ошибка поиска Google AI: {err[:180]}")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    reply, _ = ask_gemini([
        "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
        types.Part.from_bytes(data=audio_bytes, mime_type=mime)
    ], use_search=False)
    if reply:
        data["chats"].setdefault(cid, []).append(f"{user_name} (голосовое): {reply}")
    else:
        data["chats"].setdefault(cid, []).append(f"{user_name}: [отправил голосовое сообщение]")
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
        context = "\n".join(history[-10:])
        prompt = f"История диалога:\n{context}\n\nОтветь на последнее сообщение пользователя, используя поиск Google для проверки всех фактов и цен."
        reply, err = ask_gemini(
            prompt,
            use_search=True,
            system_instruction=build_personal_system_prompt()
        )
        if reply:
            history.append(f"Ассистент: {reply}")
            data["private"][uid] = history[-10:]
            save_data(data)
            send_pretty(message.chat.id, reply)
        else:
            bot.send_message(message.chat.id, f"Ошибка поиска Google AI: {err[:180]}")
        return

    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    data["chats"].setdefault(cid, []).append(f"{user_name}: {message.text}")
    save_data(data)


print("Бот запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message", "callback_query", "my_chat_member"])
