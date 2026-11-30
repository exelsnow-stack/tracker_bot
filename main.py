import os
import telebot
from google import genai

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

bot = telebot.TeleBot(TELEGRAM_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)
chat_history = {}

@bot.message_handler(commands=['start'])
def send_welcome(message):
    if message.chat.type == 'private':
        bot.reply_to(message, "Привет! Я готов. Добавьте меня в рабочие чаты, и я буду присылать аналитику по команде /report.")

@bot.message_handler(func=lambda message: message.chat.type in ['group', 'supergroup'])
def save_messages(message):
    if not message.text or message.text.startswith('/'):
        return
    chat_id = message.chat.id
    user_name = message.from_user.first_name or "Сотрудник"
    if chat_id not in chat_history:
        chat_history[chat_id] = []
    chat_history[chat_id].append(f"{user_name}: {message.text}")

@bot.message_handler(commands=['report'])
def make_report(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    chat_title = message.chat.title or "Рабочий чат"
    messages = chat_history.get(chat_id, [])
    if not messages:
        bot.send_message(user_id, f"В чате «{chat_title}» пока нет сообщений.")
        return
    dialogue = "\n".join(messages)
    prompt = (
        f"Ты бизнес-ассистент руководителя. Проанализируй переписку из рабочего чата «{chat_title}».\n"
        "Оцени:\n"
        "1. Атмосферу и поведение сотрудников.\n"
        "2. Реакцию на общение и постановку задач.\n"
        "3. Выполнение рабочих задач.\n\n"
        f"Переписка:\n{dialogue}"
    )
    try:
        response = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        bot.send_message(user_id, f"📊 Отчет по чату «{chat_title}»:\n\n{response.text}")
    except Exception as e:
        bot.send_message(user_id, f"Ошибка: {e}")

print("Бот запущен!")
bot.polling(none_stop=True)
