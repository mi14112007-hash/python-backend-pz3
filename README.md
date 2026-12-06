# Асинхронное сжатие файлов Bzip2

Практическая работа № 3, вариант 5. HTTP API принимает файлы в XML с
кодированием Base64. Задачи хранятся в SQLite. Отдельный процесс
последовательно сжимает файлы через CLI на базе `bz2` и записывает
результаты в БД. Клиент получает результат по WebSocket.

## Установка и запуск

Требуются Python 3.11+ с модулем `bz2` и Make.

```sh
python3 -m venv .venv
source .venv/bin/activate
make install
make server
```

Сервер слушает `127.0.0.1:5006` и запускает рабочий процесс. Параметры
передаются через `ARGS`.

| Параметр | Назначение | По умолчанию |
| --- | --- | --- |
| `--port PORT` | Порт HTTP и WebSocket | `5006` |
| `--database PATH` | Путь к общему файлу SQLite | `data.sqlite` |
| `--interval N` | Пауза при пустой очереди, в секундах | `1` |

```sh
make server ARGS='--port 5007 --database demo.sqlite --interval 0.5'
```

`POST /api/register/query` сохраняет задачу, пишет `queued` в stdout
и возвращает её идентификатор. Рабочий процесс ищет задачи без
завершённого результата и отдаёт приоритет записям новее метки
`checked`. Он пишет в stdout состояния `running`, `done` и `failed`.
Максимальный размер HTTP-тела составляет
8 МиБ вместе с XML и Base64. Тайм-аут запуска CLI составляет 30 секунд.

## API

Клиент отправляет `Accept: text/xml` и `Accept-Language: ru-RU`. Для POST
также используется `Content-Type: text/xml`. При неверных обязательных
заголовках сервер возвращает HTTP 406. Ошибки данных возвращаются в
`<error><message>…</message></error>`.

| Метод | Маршрут | Действие |
| --- | --- | --- |
| POST | `/api/register/person` | Создать пользователя |
| GET | `/api/browse/person` | Получить пользователей по фильтру |
| POST | `/api/adjust/person` | Изменить поля пользователя |
| POST | `/api/register/query` | Создать задачу с полями `person` и `content` |
| GET | `/api/browse/query/<person>` | Получить задачи пользователя |
| POST | `/api/adjust/query` | Изменить поля задачи |
| GET | `/api/browse/result/<query>` | Получить результаты задачи |
| GET | `/api/browse/report` | Получить уникальные пары locale/content за последние 9 минут |

`Query.content` и `Result.output` содержат Base64. `time` указывается в
секундах Unix, `duration` в миллисекундах. WebSocket
`/ws/result/<query>` отправляет JSON со статусом `queued`, затем
результат `done` или `failed`. Если результат уже записан, сервер
отправляет его сразу. `ApiClient.compress_file` по умолчанию ждёт до
40 секунд. При `failed` метод поднимает `RuntimeError`.

```python
import asyncio
from src.client import ApiClient

api = ApiClient()
person = api.person_register(locale="ru-RU", user_agent="example")
result = asyncio.run(api.compress_file(person["identifier"], "examples/text.txt"))
print(result["state"], result["duration"])
```

## Тесты

```sh
make test
make lint
```

`make test` запускает pytest и проверяет 100% покрытия ветвей
в `src`, включая дочерние процессы. Интеграционный тест сжимает
`text.txt`, `bytes.csv` и `data.json` через HTTP и WebSocket,
затем сравнивает распакованные байты с оригиналами.

```sh
python -m pytest -q -s tests/test_programs.py::test_three_files_through_distinct_processes
```
