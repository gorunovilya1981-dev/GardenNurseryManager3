"""Справочники предметной области (см. GLOSSARY.md)."""

SOURCES = ("Telegram", "VK", "Max", "Авито", "Знакомые", "Ярмарка", "Другое", "Не указан")
DEFAULT_SOURCE = "Не указан"
FORMS = ("р9", "2 л", "открытый корень", "корень 3–5 почек", "веер", "сеянец")
POSITION_STATUSES = ("уточнить", "в наличии", "восстанавливается", "утрачена", "ожидается")
DEFAULT_POSITION_STATUS = "уточнить"
LEGACY_SALES_LABEL = "Без заказа (прежние продажи)"

POST_KINDS = {"sales": "Продажная", "useful": "Полезная", "personal": "Личная"}
POST_STATUSES = {"draft": "Черновик", "approved": "Утверждён", "archived": "В архиве"}
MAX_POST_PHOTOS = 3
MAX_POST_LENGTH = 4000
PASSPORT_FIELDS = (
    ("aroma_taste", "Аромат и вкус"), ("usage", "Применение"), ("height", "Высота"),
    ("hardiness", "Зимостойкость"), ("origin", "Происхождение"), ("care", "Особенности ухода"),
)
PASSPORT_REQUIRED = ("aroma_taste", "usage")
DEFAULT_CONTACT = "@goryunovaoksana"
DEFAULT_STYLE = """Пиши от первого лица, как владелица небольшого питомника, к своим подписчикам на «вы».
Тон тёплый, домашний, разговорный, без канцелярита и рекламных клише («уникальное предложение», «успейте купить»).
Начало: «Всем привет!», «Доброго дня!» или два-три эмодзи (😊 🌷 🌱); внутри публикации эмодзи умеренно: 😊 🤗 ☺️ 🔥 🌱 🟢 ❗.
Короткие абзацы по одному-три предложения, пустая строка между абзацами, иногда многоточие «..». Хэштегов не нужно.
Обычная длина 200–550 знаков. В продажных публикациях в конце короткий призыв («Кому?», «Пишите в личные сообщения»).
В полезных и личных публикациях в конце вопрос к подписчикам («Как у вас?», «Делитесь опытом»)."""

PLATFORMS = {"vk": "VK", "telegram": "Telegram", "max": "Max"}
DELIVERY_STATUSES = {"sending": "Отправляется", "published": "Опубликовано", "failed": "Ошибка", "unknown": "Результат неизвестен"}
DEFAULT_VK_GROUP_ID = "163525039"
DEFAULT_VK_API_BASE = "https://api.vk.com/method"

DEFAULT_TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_TEXT_LIMIT = 4096
TELEGRAM_MAX_PHOTOS = 10

DEFAULT_MAX_API_BASE = "https://platform-api2.max.ru"
MAX_TEXT_LIMIT = 4000
MAX_PHOTOS_LIMIT = 12
