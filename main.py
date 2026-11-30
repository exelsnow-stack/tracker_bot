import os
import json
import time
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
                return json.load(f)
        except Exception:
            pass
    return {"chats": {}, "titles": {}}

def save_data(data):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

data = load_data()

def get_models():
    priority = ["gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite"]
    try:
        listed = [
            m.name.replace("models/", "")
            for m in client.models.list()
            if "gemini" in m.name.lower()
            and not any(bad in m.name.lower() for bad in ["embedding", "imagen", "veo", "tts", "robotics", "exp"])
        ]
        # Сначала приоритетные проверенные модели, затем остальные доступные
        ordered = [m for m in priority if m in listed] + [m for m in listed if m not in priority]
        return ordered if ordered else priority
    except Exception:
        return priority

def run_analysis(chat_id, user_id):
    cid = str(chat_id)
    chat_title = data["titles"].get(cid, "Рабочий чат")
    messages = data["chats"].get(cid, [])

    if not messages:
        bot.send_message(user_id, f"В чате «{chat_title}» пока нет новых сообщений для анализа.")
        return

    bot.send_message(user_id, f"⏳ Анализирую переписку из чата «{chat_title}» ({len(messages)} сообщ.), подождите 5–10 секунд...")
    dialogue = "\n".join(messages[-150:])  # берем последние 150 сообщений для точности
    prompt = (
        f"Ты бизнес-ассистент руководителя. Проанализируй переписку из рабочего чата «{chat_title}».\n"
        "Сделай четкий, структурированный и объективный отчет по пунктам:\n"
        "1. Атмосфера в команде и поведение сотрудников (кто проявляет инициативу, есть ли напряжение или саботаж).\n"
        "2. Реакция на задачи и коммуникацию (насколько быстро и конструктивно реагируют).\n"
        "3. Статус выполнения задач (что сделано, что в работе, где есть риски срыва сроков).\n"
        "4. Короткие рекомендации руководителю.\n\n"
        f"Переписка:\n{dialogue}"
    )

    models = get_models()
    last_error = ""
    for attempt in range(3):
        for model_name in models:
            try:
                response = client.models.generate_content(model=model_name, contents=prompt)
                report_text = f"📊 Отчет по чату «{chat_title}»:\n\n{response.text}"
                for i in range(0, len(report_text), 4000):
                    bot.send_message(user_id, report_text[i:i+4000])
                return
            except Exception as e:
                last_error = str(e)
                continue
        time.sleep(3)

    bot.send_message(user_id, f"❌ Временная перегрузка серверов Google AI. Попробуйте через минуту. Детали: {last_error[:200]}")

@bot.message_handler(commands=['start'])
def send_welcome(message):
    bot.reply_to(
        message,
        "Привет! Я бизнес-ассистент руководителя.\n\n"
        "• Добавьте меня в рабочие чаты (и дайте права администратора), чтобы я фиксировал текст и голосовые сообщения.\n"
        "• Напишите /report здесь в личке или в группе, чтобы получить аналитику.\n"
        "• Напишите /clear, чтобы очистить накопленную историю чата после отчета."
    )

@bot.message_handler(commands=['clear'])
def clear_history(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        cid = str(message.chat.id)
        data["chats"][cid] = []
        save_data(data)
        bot.send_message(user_id, f"🧹 История чата «{message.chat.title}» очищена.")
    else:
        data["chats"] = {}
        save_data(data)
        bot.send_message(user_id, "🧹 История всех чатов очищена.")

@bot.message_handler(commands=['report'])
def make_report(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        data["titles"][str(message.chat.id)] = message.chat.title or "Рабочий чат"
        save_data(data)
        run_analysis(message.chat.id, user_id)
        return

    active_chats = [cid for cid, msgs in data["chats"].items() if msgs]
    if not active_chats:
        bot.send_message(user_id, "Пока ни из одного рабочего чата не поступило новых сообщений.")
        return

    if len(active_chats) == 1:
        run_analysis(active_chats[0], user_id)
    else:
        markup = tg_types.InlineKeyboardMarkup()
        for cid in active_chats:
            title = data["titles"].get(cid, f"Чат {cid}")
            markup.add(tg_types.InlineKeyboardButton(text=f"📊 {title}", callback_data=f"rep_{cid}"))
        bot.send_message(user_id, "Выберите рабочий чат для формирования отчета:", reply_markup=markup)

@bot.callback_query_handler(func=lambda call: call.data.startswith("rep_"))
def callback_report(call):
    bot.answer_callback_query(call.id)
    cid = call.data.replace("rep_", "")
    run_analysis(cid, call.from_user.id)

@bot.message_handler(content_types=['voice', 'audio'])
def save_voice_messages(message):
    if message.chat.type == 'private':
        return
    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"

    try:
        file_id = message.voice.file_id if message.voice else message.audio.file_id
        mime = "audio/ogg" if message.voice else (message.audio.mime_type or "audio/mp3")
        file_info = bot.get_file(file_id)
        audio_bytes = bot.download_file(file_info.file_path)

        for model_name in get_models():
            try:
                res = client.models.generate_content(
                    model=model_name,
                    contents=[
                        "Расшифруй это голосовое сообщение на русском языке дословно, без комментариев:",
                        types.Part.from_bytes(data=audio_bytes, mime_type=mime)
                    ]
                )
                data["chats"].setdefault(cid, []).append(f"{user_name} (голосовое): {res.text.strip()}")
                save_data(data)
                return
            except Exception:
                continue
    except Exception:
        data["chats"].setdefault(cid, []).append(f"{user_name}: [отправил голосовое сообщение]")
        save_data(data)

@bot.message_handler(content_types=['text'])
def save_all_messages(message):
    if message.chat.type == 'private' or not message.text or message.text.startswith('/'):
        return
    cid = str(message.chat.id)
    data["titles"][cid] = message.chat.title or "Рабочий чат"
    user_name = message.from_user.first_name or "Сотрудник"
    data["chats"].setdefault(cid, []).append(f"{user_name}: {message.text}")
    save_data(data)

print("Бот запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message", "callback_query"])
