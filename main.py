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
    bot.reply_to(message, "Привет! Я на связи. Пишите сообщения в рабочем чате, а затем отправьте /report.")

@bot.message_handler(commands=['report'])
def make_report(message):
    user_id = message.from_user.id
    if message.chat.type != 'private':
        chat_id = message.chat.id
        chat_title = message.chat.title or "Рабочий чат"
    else:
        if not chat_history:
            bot.send_message(user_id, "Пока ни из одного рабочего чата не поступило новых сообщений. Напишите пару фраз в группе после перезапуска бота.")
            return
        chat_id = list(chat_history.keys())[-1]
        chat_title = "Последний активный чат"

    messages = chat_history.get(chat_id, [])
    if not messages:
        bot.send_message(user_id, f"В чате «{chat_title}» пока нет новых сообщений для анализа.")
        return

    bot.send_message(user_id, "⏳ Анализирую переписку, подождите пару секунд...")
    dialogue = "\n".join(messages)
    prompt = (
        f"Ты бизнес-ассистент руководителя. Проанализируй переписку из рабочего чата «{chat_title}».\n"
        "Оцени:\n"
        "1. Атмосферу и поведение сотрудников.\n"
        "2. Реакцию на общение и постановку задач.\n"
        "3. Выполнение рабочих задач.\n\n"
        f"Переписка:\n{dialogue}"
    )

    models_to_try = ['gemini-3.8-flash', 'gemini-2.5-flash-lite', 'gemini-2.5-pro', 'gemini-2.0-flash']
    last_error = ""

    for model_name in models_to_try:
        try:
            response = client.models.generate_content(model=model_name, contents=prompt)
            bot.send_message(user_id, f"📊 Отчет по чату «{chat_title}»:\n\n{response.text}")
            return
        except Exception as e:
            last_error = str(e)
            continue

    bot.send_message(user_id, f"❌ Не удалось получить ответ ни от одной модели. Последняя ошибка: {last_error}")

@bot.message_handler(content_types=['text'])
def save_all_messages(message):
    if message.chat.type == 'private' or message.text.startswith('/'):
        return
    chat_id = message.chat.id
    user_name = message.from_user.first_name or "Сотрудник"
    chat_history.setdefault(chat_id, []).append(f"{user_name}: {message.text}")

print("Бот запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message"])
print("Бот запущен!")
bot.polling(none_stop=True, allowed_updates=["message", "edited_message"])
