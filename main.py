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
