# TG ↔ VK Bridge (Aiogram 3 + Topics)

Двусторонний мост между **конкретным топиком** Telegram-супергруппы и **беседой/диалогом VK**.

## Возможности

- Aiogram 3.x, топики, двусторонняя синхронизация
- Reply, правки, удаления (`/del` + polling 5–10 мин)
- **Профили**: только TG, только VK или связка — корректные имена в заголовках
- SQLite (`bridge.db`)

## Профили и имена

| Команда | Действие |
|---|---|
| `/link tg:111 vk:222` | Связать аккаунты |
| `/link vk:222` | Профиль только VK |
| Ответ на сообщение + `/link vk:222` | TG из reply |
| `/setname tg:111 Имя` / `/setname vk:222 Имя` | Отображаемое имя |
| Ответ + `/setname Имя` | Имя для автора |
| `/unlink tg:111` | Удалить профиль |
| `/profiles` | Список |

Имена подтягиваются из сообщений; для VK — ещё через `users.get`.

## Отслеживание удалений

`MESSAGE_WATCH_MINUTES=10`, `MESSAGE_WATCH_INTERVAL=30` — polling свежих сообщений.

## Запуск

```bash
pip install -r requirements.txt
cp .env.example .env
python bot.py
```

В VK Long Poll: `message_new`, `message_edit`.
