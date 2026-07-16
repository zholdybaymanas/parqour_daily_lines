# Parqour Daily Lines — Netlify Snapshot

Ежедневно (по крону) собирает открытые тикеты Asana по 5 активным линиям
Support (Line-1, Line-2, Line 3 Инженеры/DEV/Infra), классифицирует объекты
(Стратегические / Капризные / Прочие) и публикует статический HTML-снимок
на отдельный сайт Netlify — без Telegram, без Excel.

## Переменные окружения (Railway → Variables)

| Переменная | Описание |
|---|---|
| `ASANA_TOKEN` | Personal Access Token из Asana |
| `NETLIFY_TOKEN` | Personal Access Token из Netlify (User settings → Applications) |
| `NETLIFY_SITE_ID` | ID сайта Netlify, на который публикуется снимок |

## Расписание (Railway → Settings → Cron)

```
0 9 * * *
```
= каждый день в 09:00 UTC.

Расписание задаётся в Railway UI (Settings → Cron), а не в railway.toml —
`railway.toml` здесь содержит только `startCommand` для обычного деплоя.

## Как это работает

`publish_dashboard.py`:
1. Тянет задачи по каждой из 5 активных секций напрямую (`/sections/{gid}/tasks`).
2. Фильтрует открытые ([INCIDENT] в названии или заполнено поле Site).
3. Классифицирует объект по ключевым словам (Стратегические/Капризные/Прочие).
4. Рендерит один самодостаточный HTML-файл (та же вёрстка, что и у живого
   дашборда `parqour-tickets-dashboard`, но данные встроены статически —
   это снимок на момент запуска, а не live-фетч).
5. Деплоит его на Netlify через `POST /sites/{id}/deploys` (zip-загрузка).

Технический нюанс: Netlify некорректно обрабатывает zip ровно с одним
файлом (отдаёт как `text/plain` вместо `text/html`) — поэтому в архив
дополнительно кладётся `robots.txt`.
