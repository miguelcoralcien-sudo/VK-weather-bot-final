import os
import logging
import asyncio
import traceback
from dotenv import load_dotenv

from vkbottle.bot import Bot, Message
from vkbottle.tools import Keyboard, Text, CtxStorage

from OpenWeatherAPI import OpenWeatherAPI, CityNotFoundError, APIConnectionError

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Загрузка переменных окружения
load_dotenv()
TOKEN = os.getenv("VK_BOT_TOKEN")
if not TOKEN:
    raise ValueError("Не найден VK_BOT_TOKEN в файле .env")

# Инициализация бота и API погоды
bot = Bot(token=TOKEN)
weather_api = OpenWeatherAPI()

# Хранилище состояний
storage = CtxStorage()

# Клавиатура главного меню
MAIN_KB = (
    Keyboard(one_time=False, inline=False)
    .add(Text("🌤 Погода сейчас"))
    .row()
    .add(Text("📅 Прогноз 5 дней"))
    .row()
    .add(Text("📍 Геолокация"))
    .row()
    .add(Text("ℹ️ Помощь"))
)

# === ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ===

async def get_weather_city(city: str) -> str:
    """Запускает синхронный запрос погоды по городу в отдельном потоке."""
    return await asyncio.to_thread(weather_api.get_weather_by_city, city)

async def get_forecast_city(city: str) -> str:
    """Запускает синхронный запрос прогноза по городу в отдельном потоке."""
    return await asyncio.to_thread(weather_api.get_forecast_by_city, city)

async def get_weather_coords(lat: float, lon: float) -> str:
    """Запускает синхронный запрос погоды по координатам в отдельном потоке."""
    return await asyncio.to_thread(weather_api.get_weather_by_coordinates, lat, lon)

# === СПЕЦИФИЧНЫЕ ХЕНДЛЕРЫ ===

@bot.on.message(text="Начать")
@bot.on.message(text="/start")
async def start_handler(msg: Message):
    logger.info(f"Команда старт от {msg.peer_id}")
    await msg.answer("Привет! Я погодный бот. Выбери действие:", keyboard=MAIN_KB)

@bot.on.message(text="🌤 Погода сейчас")
async def ask_city_handler(msg: Message):
    await msg.answer("Введите название города (например, Москва):")
    storage.set(msg.peer_id, "WAITING_CITY")

@bot.on.message(text="📅 Прогноз 5 дней")
async def ask_forecast_city_handler(msg: Message):
    await msg.answer("Введите название города для прогноза:")
    storage.set(msg.peer_id, "WAITING_FORECAST_CITY")

@bot.on.message(text="📍 Геолокация")
async def geo_hint_handler(msg: Message):
    await msg.answer("Отправьте геолокацию 📍 или координаты в формате: 55.7558, 37.6173")

@bot.on.message(text="ℹ️ Помощь")
async def help_handler(msg: Message):
    help_text = (
        "🤖 *Помощь*\n\n"
        "🌤 *Погода сейчас* — текущая погода по городу\n"
        "📅 *Прогноз 5 дней* — прогноз на 5 суток\n"
        "📍 *Геолокация* — погода по вашему местоположению\n"
        "ℹ️ *Помощь* — это сообщение\n\n"
        "Нажмите кнопку или отправьте геолокацию!"
    )
    await msg.answer(help_text)

# === УНИВЕРСАЛЬНЫЙ ХЕНДЛЕР ===
@bot.on.private_message()
async def message_handler(msg: Message):
    state = storage.get(msg.peer_id)
    logger.info(f"Универсальный хендлер: '{msg.text}', state={state}")

    # 1. Обработка геолокации (в любом состоянии)
    if msg.geo:
        lat = msg.geo.coordinates.latitude
        lon = msg.geo.coordinates.longitude
        try:
            result = await get_weather_coords(lat, lon)
            await msg.answer(result)
        except Exception as e:
            logger.error(traceback.format_exc())
            await msg.answer(f"❌ Ошибка геокодинга: {type(e).__name__}\n{str(e)}")
        storage.delete(msg.peer_id)
        return

    # 2. Ожидание города для текущей погоды
    if state == "WAITING_CITY":
        city = msg.text.strip() if msg.text else ""
        try:
            result = await get_weather_city(city)
            await msg.answer(result)
        except CityNotFoundError:
            await msg.answer(f"❌ Город '{city}' не найден. Попробуйте другое название.")
        except APIConnectionError:
            await msg.answer("⚠️ Сервис погоды временно недоступен. Попробуйте позже.")
        except Exception as e:
            logger.error(traceback.format_exc())
            await msg.answer(f"❌ Ошибка: {type(e).__name__}\n{str(e)}")
        finally:
            storage.delete(msg.peer_id)
        return

    # 3. Ожидание города для прогноза
    if state == "WAITING_FORECAST_CITY":
        city = msg.text.strip() if msg.text else ""
        try:
            result = await get_forecast_city(city)
            await msg.answer(result)
        except CityNotFoundError:
            await msg.answer(f"❌ Город '{city}' не найден.")
        except APIConnectionError:
            await msg.answer("⚠️ Сервис погоды временно недоступен.")
        except Exception as e:
            logger.error(traceback.format_exc())
            await msg.answer(f"❌ Ошибка прогноза: {type(e).__name__}\n{str(e)}")
        finally:
            storage.delete(msg.peer_id)
        return

    # 4. Парсинг координат из текста (формат: 55.7558, 37.6173)
    if msg.text and ("," in msg.text or " " in msg.text):
        try:
            parts = msg.text.replace(";", ",").replace(" ", ",").split(",")
            parts = [p.strip() for p in parts if p.strip()]
            if len(parts) >= 2:
                lat, lon = float(parts[0]), float(parts[1])
                result = await get_weather_coords(lat, lon)
                await msg.answer(result)
                return
        except (ValueError, IndexError):
            pass

    # Если ничего не сработало — показать меню
    await msg.answer("Не понял запрос. Выберите действие:", keyboard=MAIN_KB)

if __name__ == "__main__":
    logger.info("Бот запущен...")
    bot.run()