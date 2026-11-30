# TG ↔ VK Bridge (Aiogram 3 + Topics)

Двусторонний мост между **конкретным топиком** Telegram-супергруппы и **беседой/диалогом VK**.

## Возможности

- Актуальный **Aiogram 3.x**
- Работа **только** в указанной группе и (опционально) в одном топике (`TG_TOPIC_ID`)
- **Двусторонняя** синхронизация: TG ⇄ VK
- Reply (ответы) в обе стороны
- Правки сообщений (edits)
- Текст + фото, документы, голосовые, видео, стикеры
- Устойчивая загрузка медиа с ретраями и проверкой размера
- Персистентные связи сообщений (`store.json`)

## Ограничения

- Реакции пока не синхронизируются (VK и TG имеют разную модель)
- Крупные видео VK часто отдаются только ссылкой
- Сообщения от самого сообщества VK игнорируются (защита от петель)

## Быстрый старт

### 1. Telegram

1. Создайте бота у [@BotFather](https://t.me/BotFather) → `TG_BOT_TOKEN`.
2. Создайте супергруппу, **включите Topics**.
3. Добавьте бота администратором (чтение сообщений обязательно).
4. Узнайте `TG_GROUP_ID` (`-100...`) и `TG_TOPIC_ID` (число топика).

### 2. VK

1. Создайте/откройте сообщество.
2. **Управление → Работа с API → Ключи доступа** — ключ со scope `messages`, `photos`, `docs`.
3. Включите **Long Poll API** и события:
   - `message_new`
   - `message_edit`
4. Укажите `VK_GROUP_ID` и `VK_PEER_ID` (беседа: `2000000000 + chat_id`).

### 3. Запуск

```bash
git clone https://github.com/morkovkaTelegram/tg-vk-bridge.git
cd tg-vk-bridge

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# заполните .env

python bot.py
```

## Важные переменные

| Переменная | Описание |
|---|---|
| `TG_BOT_TOKEN` | Токен бота |
| `TG_GROUP_ID` | ID супергруппы |
| `TG_TOPIC_ID` | **Конкретный топик**. Если задан — бот игнорирует остальные топики |
| `VK_TOKEN` | Токен сообщества / user |
| `VK_GROUP_ID` | ID сообщества |
| `VK_PEER_ID` | Peer ID беседы/диалога |
| `SYNC_EDITS` | Синхронизировать правки |
| `SYNC_REPLIES` | Синхронизировать reply |
| `MAX_MEDIA_MB` | Макс. размер файла (по умолчанию 48) |

## Пример .env

```env
TG_BOT_TOKEN=123456:ABC...
TG_GROUP_ID=-1001234567890
TG_TOPIC_ID=15

VK_TOKEN=vk1.a.xxxxx
VK_GROUP_ID=12345678
VK_PEER_ID=2000000001

ADD_HEADER=true
SYNC_EDITS=true
SYNC_REPLIES=true
MAX_MEDIA_MB=48
```

## Docker

```bash
docker compose up -d --build
```

## Архитектура

```
TG topic ──(Aiogram)──► bot.py ──► VK peer
TG topic ◄──(send)──── bot.py ◄── VK Long Poll
              │
           store.json  (связи message_id)
```

## Что дальше

- Реакции
- Маппинг нескольких топиков на разные VK peer
- Удаление сообщений
- Улучшенная поддержка видео VK
