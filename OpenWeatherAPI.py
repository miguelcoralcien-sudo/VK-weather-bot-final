"""Клиент OpenWeatherMap для погодного бота ВКонтакте.

Используются только актуальные endpoint Current Weather, 5 Day Forecast,
Air Pollution, Direct Geocoding и Reverse Geocoding. Ключ читается через
python-dotenv из переменной API_KEY или OPENWEATHER_API_KEY.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from dotenv import load_dotenv


class OpenWeatherAPIError(Exception):
    """Базовая ошибка клиента OpenWeatherMap."""


class CityNotFoundError(OpenWeatherAPIError):
    """Город не найден в Direct Geocoding или в ответе погодного API."""


class APIConnectionError(OpenWeatherAPIError):
    """Сеть недоступна, истекло время ожидания или сервис не ответил."""


# Границы полуинтервалов [Good, Fair, Moderate, Poor). Значение >= последней
# границы относится к Very Poor. Единицы — мкг/м³, как в components Air Pollution.
_POLLUTANT_SCALE: tuple[tuple[str, str, str, tuple[float, float, float, float]], ...] = (
    ("so2", "SO2", "Диоксид серы", (20, 80, 250, 350)),
    ("no2", "NO2", "Диоксид азота", (40, 70, 150, 200)),
    ("pm10", "PM10", "Взвешенные частицы PM10", (20, 50, 100, 200)),
    ("pm2_5", "PM2.5", "Взвешенные частицы PM2.5", (10, 25, 50, 75)),
    ("o3", "O3", "Озон", (60, 100, 140, 180)),
    ("co", "CO", "Монооксид углерода", (4400, 9400, 12400, 15400)),
)

_AQI_LABELS: dict[int, tuple[str, str]] = {
    1: ("Good", "Хорошее"),
    2: ("Fair", "Удовлетворительное"),
    3: ("Moderate", "Умеренное"),
    4: ("Poor", "Плохое"),
    5: ("Very Poor", "Очень плохое"),
}

_AQI_SUMMARIES: dict[int, str] = {
    1: "Воздух чистый, можно спокойно находиться на улице.",
    2: (
        "Качество воздуха удовлетворительное. Большинству людей это не мешает, "
        "а чувствительным к загрязнению лучше не перенапрягаться на улице."
    ),
    3: (
        "Загрязнение умеренное. Детям, пожилым и людям с болезнями дыхания "
        "стоит сократить длительные нагрузки на открытом воздухе."
    ),
    4: (
        "Воздух плохого качества. Лучше ограничить прогулки и не заниматься "
        "спортом на улице."
    ),
    5: (
        "Воздух сильно загрязнён. Рекомендуется оставаться в помещении, "
        "закрыть окна и отложить занятия на улице."
    ),
}

_WEEKDAYS: tuple[str, ...] = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
_MONTHS: tuple[str, ...] = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
_WIND_DIRECTIONS: tuple[str, ...] = (
    "С",
    "ССВ",
    "СВ",
    "ВСВ",
    "В",
    "ВЮВ",
    "ЮВ",
    "ЮЮВ",
    "Ю",
    "ЮЮЗ",
    "ЮЗ",
    "ЗЮЗ",
    "З",
    "ЗСЗ",
    "СЗ",
    "ССЗ",
)

_CURRENT_WEATHER_URL = "https://api.openweathermap.org/data/2.5/weather"
_FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
_AIR_POLLUTION_URL = "http://api.openweathermap.org/data/2.5/air_pollution"
_DIRECT_GEOCODE_URL = "http://api.openweathermap.org/geo/1.0/direct"
_REVERSE_GEOCODE_URL = "http://api.openweathermap.org/geo/1.0/reverse"


class OpenWeatherAPI:
    """Синхронный клиент OpenWeatherMap с текстовыми ответами на русском языке.

    Параметры ``units=metric`` и ``lang=ru`` относятся к тем же endpoint Current
    Weather и 5 Day Forecast: температура приходит в °C, описания — на русском.
    """

    def __init__(self, api_key: str | None = None, timeout: float = 15) -> None:
        """Создаёт сессию и загружает ключ из аргумента или из файла .env.

        Args:
            api_key: Ключ OpenWeatherMap. Если не передан, читаются API_KEY
                и OPENWEATHER_API_KEY.
            timeout: Таймаут одного HTTP-запроса в секундах.

        Raises:
            OpenWeatherAPIError: Ключ не задан.
        """
        load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
        resolved = (api_key or os.getenv("API_KEY") or os.getenv("OPENWEATHER_API_KEY") or "").strip()
        if not resolved:
            raise OpenWeatherAPIError(
                "API-ключ не задан. Укажите API_KEY или OPENWEATHER_API_KEY "
                "в окружении либо в файле .env."
            )
        self._api_key = resolved
        self._timeout = timeout
        self._session = requests.Session()
        self._session.headers.update({"Accept": "application/json"})

    def __enter__(self) -> OpenWeatherAPI:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Закрывает HTTP-сессию."""
        self._session.close()

    def get_weather_by_city(self, city: str, extended: bool = False) -> str:
        """Возвращает текущую погоду по названию города.

        Args:
            city: Название города. Можно указать страну: «Москва,RU».
            extended: Добавляет восход, закат, давление, уровень моря,
                уровень земли, видимость и полный разбор качества воздуха.

        Returns:
            Текстовый отчёт на русском языке.

        Raises:
            CityNotFoundError: Город не найден.
            APIConnectionError: Нет связи с OpenWeatherMap.
            OpenWeatherAPIError: Ключ отклонён или структура ответа неожиданная.
        """
        place = self._direct_geocode(city)
        latitude = float(place["lat"])
        longitude = float(place["lon"])
        weather = self._current_weather(latitude, longitude)
        air = self._air_pollution(latitude, longitude) if extended else None
        return self._format_current(place, weather, air, latitude, longitude)

    def get_forecast_by_city(self, city: str, extended: bool = False) -> str:
        """Возвращает прогноз на 5 суток с шагом 3 часа, сгруппированный по дням.

        Args:
            city: Название города. Можно указать страну: «Москва,RU».
            extended: Добавляет восход, закат, давление, уровень моря,
                уровень земли, видимость и полный разбор качества воздуха.

        Returns:
            Текстовый отчёт на русском языке.

        Raises:
            CityNotFoundError: Город не найден.
            APIConnectionError: Нет связи с OpenWeatherMap.
            OpenWeatherAPIError: Ключ отклонён или структура ответа неожиданная.
        """
        place = self._direct_geocode(city)
        latitude = float(place["lat"])
        longitude = float(place["lon"])
        forecast = self._forecast_weather(latitude, longitude)
        air = self._air_pollution(latitude, longitude) if extended else None
        return self._format_forecast(place, forecast, air, latitude, longitude)

    def get_weather_by_coordinates(self, lat: float, lon: float, extended: bool = False) -> str:
        """Возвращает текущую погоду по координатам.

        Args:
            lat: Широта от −90 до 90.
            lon: Долгота от −180 до 180.
            extended: Добавляет восход, закат, давление, уровень моря,
                уровень земли, видимость и полный разбор качества воздуха.

        Returns:
            Текстовый отчёт на русском языке.

        Raises:
            APIConnectionError: Нет связи с OpenWeatherMap.
            OpenWeatherAPIError: Координаты некорректны, ключ отклонён
                или структура ответа неожиданная.
        """
        latitude, longitude = self._validate_coordinates(lat, lon)
        place = self._reverse_geocode(latitude, longitude)
        weather = self._current_weather(latitude, longitude)
        air = self._air_pollution(latitude, longitude) if extended else None
        return self._format_current(place, weather, air, latitude, longitude)

    def _direct_geocode(self, city: str) -> dict[str, Any]:
        """Ищет населённый пункт через Direct Geocoding и возвращает первый результат.

        Raises:
            CityNotFoundError: Пустой запрос или пустой список результатов.
        """
        query = str(city).strip() if city is not None else ""
        if not query:
            raise CityNotFoundError("Название города не задано.")
        payload = self._request(
            _DIRECT_GEOCODE_URL,
            {"q": query, "limit": 5},
        )
        if not isinstance(payload, list):
            raise OpenWeatherAPIError("Direct Geocoding вернул неожиданный JSON: ожидался список.")
        places = [
            place for place in payload
            if isinstance(place, dict) and "lat" in place and "lon" in place
        ]
        if not places:
            raise CityNotFoundError(f"Город «{query}» не найден.")
        return self._choose_place(places, query)

    def _reverse_geocode(self, lat: float, lon: float) -> dict[str, Any] | None:
        """Возвращает ближайший населённый пункт или None, если точка вне поселений."""
        latitude, longitude = self._validate_coordinates(lat, lon)
        payload = self._request(
            _REVERSE_GEOCODE_URL,
            {"lat": latitude, "lon": longitude, "limit": 1},
        )
        if not isinstance(payload, list):
            raise OpenWeatherAPIError("Reverse Geocoding вернул неожиданный JSON: ожидался список.")
        if not payload:
            return None
        place = payload[0]
        if not isinstance(place, dict):
            raise OpenWeatherAPIError("Reverse Geocoding вернул элемент, который не является объектом.")
        return place

    def _current_weather(self, lat: float, lon: float) -> dict[str, Any]:
        """Запрашивает Current Weather Data 2.5 по координатам."""
        latitude, longitude = self._validate_coordinates(lat, lon)
        payload = self._request(
            _CURRENT_WEATHER_URL,
            {"lat": latitude, "lon": longitude, "units": "metric", "lang": "ru"},
        )
        if not isinstance(payload, dict):
            raise OpenWeatherAPIError("Current Weather вернул неожиданный JSON: ожидался объект.")
        self._require_dict(payload.get("main"), "main")
        weather = payload.get("weather")
        if not isinstance(weather, list) or not weather or not isinstance(weather[0], dict):
            raise OpenWeatherAPIError("Current Weather не содержит массив weather.")
        return payload

    def _forecast_weather(self, lat: float, lon: float) -> dict[str, Any]:
        """Запрашивает прогноз 5 day / 3 hour по координатам."""
        latitude, longitude = self._validate_coordinates(lat, lon)
        payload = self._request(
            _FORECAST_URL,
            {"lat": latitude, "lon": longitude, "units": "metric", "lang": "ru"},
        )
        if not isinstance(payload, dict):
            raise OpenWeatherAPIError("Forecast вернул неожиданный JSON: ожидался объект.")
        slots = payload.get("list")
        city = payload.get("city")
        if not isinstance(slots, list) or not slots:
            raise OpenWeatherAPIError("Forecast не содержит список интервалов list.")
        if not isinstance(city, dict):
            raise OpenWeatherAPIError("Forecast не содержит объект city.")
        return payload

    def _air_pollution(self, lat: float, lon: float) -> dict[str, Any]:
        """Запрашивает текущее загрязнение воздуха по координатам."""
        latitude, longitude = self._validate_coordinates(lat, lon)
        payload = self._request(
            _AIR_POLLUTION_URL,
            {"lat": latitude, "lon": longitude},
        )
        if not isinstance(payload, dict):
            raise OpenWeatherAPIError("Air Pollution вернул неожиданный JSON: ожидался объект.")
        items = payload.get("list")
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            raise OpenWeatherAPIError("Air Pollution не содержит измерений в list.")
        if not isinstance(items[0].get("components"), dict):
            raise OpenWeatherAPIError("Air Pollution не содержит объект components.")
        return payload

    def _analyze_air_quality(self, air_data: dict[str, Any]) -> dict[str, Any]:
        """Оценивает воздух по худшему загрязнителю и заданной шкале.

        Индекс 1–5 совпадает с качественными ступенями OpenWeather:
        Good, Fair, Moderate, Poor, Very Poor. Итоговый индекс — максимум
        среди SO2, NO2, PM10, PM2.5, O3 и CO. Границы полуинтервалов [низ, верх).

        Args:
            air_data: JSON endpoint Air Pollution либо объект одного измерения
                с ключом components.

        Returns:
            Словарь с ключами ``AQI Index``, ``AQI Label``, ``Pollutant Details``
            и ``Human Summary``.

        Raises:
            OpenWeatherAPIError: В ответе нет концентраций или значение нечисловое.
        """
        components = self._extract_components(air_data)
        details: list[dict[str, Any]] = []
        for key, code, title, bounds in _POLLUTANT_SCALE:
            if key not in components:
                raise OpenWeatherAPIError(f"В components нет показателя {code}.")
            try:
                value = float(components[key])
            except (TypeError, ValueError) as exc:
                raise OpenWeatherAPIError(f"Концентрация {code} не является числом.") from exc
            index = self._pollutant_index(value, bounds)
            label, russian_label = _AQI_LABELS[index]
            details.append(
                {
                    "code": code,
                    "name": title,
                    "value": value,
                    "unit": "мкг/м³",
                    "index": index,
                    "label": label,
                    "label_ru": russian_label,
                }
            )

        aqi_index = max(item["index"] for item in details)
        aqi_label, aqi_label_ru = _AQI_LABELS[aqi_index]
        leaders = [item["name"] for item in details if item["index"] == aqi_index]
        summary = _AQI_SUMMARIES[aqi_index]
        if aqi_index == 1:
            summary = f"{summary} Ни один из контролируемых показателей не вышел из ступени «Хорошее»."
        else:
            summary = f"{summary} Определяющие вещества: {', '.join(leaders)}."

        return {
            "AQI Index": aqi_index,
            "AQI Label": aqi_label,
            "AQI Label Ru": aqi_label_ru,
            "Pollutant Details": details,
            "Human Summary": summary,
        }

    def _request(self, url: str, params: dict[str, Any]) -> Any:
        """Выполняет GET через общую сессию и проверяет код ответа.

        Повторяет запрос при тайм-ауте, обрыве сети, 429 и 5xx.
        """
        query = {"appid": self._api_key, **params}
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._session.get(url, params=query, timeout=self._timeout)
            except requests.Timeout as exc:
                last_error = exc
                if attempt == 2:
                    raise APIConnectionError("Превышено время ожидания ответа OpenWeatherMap.") from exc
                continue
            except requests.RequestException as exc:
                last_error = exc
                if attempt == 2:
                    raise APIConnectionError("Не удалось подключиться к OpenWeatherMap.") from exc
                continue

            if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                continue

            try:
                payload = response.json()
            except ValueError as exc:
                raise OpenWeatherAPIError("OpenWeatherMap вернул некорректный JSON.") from exc

            self._raise_for_api_error(response, payload)
            return payload

        raise APIConnectionError("OpenWeatherMap временно недоступен.") from last_error

    def _raise_for_api_error(self, response: requests.Response, payload: Any) -> None:
        """Преобразует коды OpenWeatherMap в исключения модуля."""
        if isinstance(payload, dict) and "cod" in payload and str(payload["cod"]) != "200":
            message = str(payload.get("message") or "неизвестная ошибка")
            code = str(payload["cod"])
            if code == "404" or "not found" in message.lower():
                raise CityNotFoundError(f"Город не найден: {message}.")
            if code == "401":
                raise OpenWeatherAPIError("Недействительный API-ключ OpenWeatherMap.")
            raise OpenWeatherAPIError(f"OpenWeatherMap вернул ошибку {code}: {message}.")

        if response.status_code == 401:
            raise OpenWeatherAPIError("Недействительный API-ключ OpenWeatherMap.")
        if response.status_code == 404:
            raise CityNotFoundError("Запрошенные данные OpenWeatherMap не найдены.")
        if response.status_code >= 400:
            message = payload.get("message") if isinstance(payload, dict) else response.reason
            raise OpenWeatherAPIError(
                f"OpenWeatherMap ответил статусом {response.status_code}: {message}."
            )

    def _format_current(
        self,
        place: dict[str, Any] | None,
        weather: dict[str, Any],
        air: dict[str, Any] | None,
        lat: float,
        lon: float,
    ) -> str:
        """Собирает текст текущей погоды. Расширенный блок добавляется только вместе с air."""
        main = self._require_dict(weather.get("main"), "main")
        wind = weather.get("wind") if isinstance(weather.get("wind"), dict) else {}
        description = str(weather["weather"][0].get("description") or "нет описания")
        lines = [
            f"Погода: {self._format_place(place, lat, lon)}",
            f"Сейчас: {description}",
            (
                f"Температура: {self._format_temp(main.get('temp'))} "
                f"(ощущается как {self._format_temp(main.get('feels_like'))})"
            ),
            f"Влажность: {self._format_number(main.get('humidity'), ' %')}",
            f"Ветер: {self._format_wind(wind)}",
            f"Облачность: {self._format_clouds(weather.get('clouds'))}",
        ]
        precipitation = self._format_current_precipitation(weather)
        if precipitation:
            lines.append(precipitation)

        if air is not None:
            lines.extend(self._format_extended_weather(weather))
            lines.append("")
            lines.append(self._format_air_report(self._analyze_air_quality(air)))
        return "\n".join(lines)

    def _format_forecast(
        self,
        place: dict[str, Any] | None,
        forecast: dict[str, Any],
        air: dict[str, Any] | None,
        lat: float,
        lon: float,
    ) -> str:
        """Собирает прогноз по местным датам города."""
        city = self._require_dict(forecast.get("city"), "city")
        tz = timezone(timedelta(seconds=int(city.get("timezone") or 0)))
        lines = [
            f"Прогноз на 5 суток: {self._format_place(place, lat, lon)}",
            "Шаг исходных данных — 3 часа, ниже сводка по дням.",
        ]
        if air is not None:
            lines.append(
                "Восход: "
                f"{self._format_clock(city.get('sunrise'), tz)}, закат: "
                f"{self._format_clock(city.get('sunset'), tz)} (местное время)"
            )

        grouped: dict[str, list[dict[str, Any]]] = {}
        for slot in forecast["list"]:
            if not isinstance(slot, dict) or "dt" not in slot:
                raise OpenWeatherAPIError("Интервал прогноза не содержит dt.")
            local_dt = datetime.fromtimestamp(int(slot["dt"]), tz)
            grouped.setdefault(local_dt.strftime("%Y-%m-%d"), []).append(slot)

        for day_key, slots in grouped.items():
            lines.append("")
            lines.append(self._format_forecast_day(day_key, slots, tz, extended=air is not None))

        if air is not None:
            lines.append("")
            lines.append(self._format_air_report(self._analyze_air_quality(air)))
        return "\n".join(lines)

    def _format_forecast_day(
        self,
        day_key: str,
        slots: list[dict[str, Any]],
        tz: timezone,
        extended: bool,
    ) -> str:
        """Форматирует один местный день прогноза."""
        temps_min: list[float] = []
        temps_max: list[float] = []
        winds: list[float] = []
        pops: list[float] = []
        rain_mm = 0.0
        snow_mm = 0.0
        pressures: list[float] = []
        sea_levels: list[float] = []
        ground_levels: list[float] = []
        visibilities: list[float] = []
        representative = self._representative_slot(slots, tz)

        for slot in slots:
            main = slot.get("main") if isinstance(slot.get("main"), dict) else {}
            self._append_float(temps_min, main.get("temp_min", main.get("temp")))
            self._append_float(temps_max, main.get("temp_max", main.get("temp")))
            self._append_float(pressures, main.get("pressure"))
            self._append_float(sea_levels, main.get("sea_level"))
            self._append_float(ground_levels, main.get("grnd_level"))
            wind = slot.get("wind") if isinstance(slot.get("wind"), dict) else {}
            self._append_float(winds, wind.get("speed"))
            pop = slot.get("pop")
            if isinstance(pop, (int, float)):
                pops.append(float(pop))
            rain_mm += self._precipitation_mm(slot.get("rain"))
            snow_mm += self._precipitation_mm(slot.get("snow"))
            visibility = slot.get("visibility")
            if isinstance(visibility, (int, float)):
                visibilities.append(float(visibility))

        weather = representative.get("weather") if isinstance(representative.get("weather"), list) else []
        description = "нет описания"
        if weather and isinstance(weather[0], dict) and weather[0].get("description"):
            description = str(weather[0]["description"])
        windiest = max(
            slots,
            key=lambda slot: float((slot.get("wind") or {}).get("speed") or -1)
            if isinstance(slot.get("wind"), dict)
            else -1,
        )
        wind = windiest.get("wind") if isinstance(windiest.get("wind"), dict) else {}
        direction = self._wind_direction(wind.get("deg"))
        wind_text = "нет данных" if not winds else f"до {max(winds):.1f} м/с".replace(".", ",")
        if direction:
            wind_text = f"{wind_text}, {direction}"

        day = datetime.strptime(day_key, "%Y-%m-%d")
        parts = [
            f"{day.day} {_MONTHS[day.month - 1]}, {_WEEKDAYS[day.weekday()]}",
            f"{self._format_temp(min(temps_min) if temps_min else None)}…"
            f"{self._format_temp(max(temps_max) if temps_max else None)}",
            description,
            f"ветер {wind_text}",
        ]
        if pops:
            parts.append(f"вероятность осадков {round(max(pops) * 100)} %")
        if rain_mm > 0:
            parts.append(f"дождь около {self._format_mm(rain_mm)} мм")
        if snow_mm > 0:
            parts.append(f"снег около {self._format_mm(snow_mm)} мм")

        text = " — ".join(parts[:1]) + ": " + ", ".join(parts[1:])
        if not extended:
            return text

        extra = (
            f"давление {self._format_span(pressures, 'гПа')}; "
            f"уровень моря {self._format_span(sea_levels, 'гПа')}; "
            f"уровень земли {self._format_span(ground_levels, 'гПа')}; "
            f"видимость {self._format_visibility_span(visibilities)}"
        )
        return f"{text}\n{extra}"

    def _format_extended_weather(self, weather: dict[str, Any]) -> list[str]:
        """Добавляет поля, которые показываются только при extended=True."""
        main = self._require_dict(weather.get("main"), "main")
        sys_data = weather.get("sys") if isinstance(weather.get("sys"), dict) else {}
        tz = timezone(timedelta(seconds=int(weather.get("timezone") or 0)))
        return [
            f"Восход: {self._format_clock(sys_data.get('sunrise'), tz)} (местное время)",
            f"Закат: {self._format_clock(sys_data.get('sunset'), tz)} (местное время)",
            f"Давление: {self._format_pressure(main.get('pressure'))}",
            f"Уровень моря: {self._format_pressure(main.get('sea_level'))}",
            f"Уровень земли: {self._format_pressure(main.get('grnd_level'))}",
            f"Видимость: {self._format_visibility(weather.get('visibility'))}",
        ]

    def _format_air_report(self, report: dict[str, Any]) -> str:
        """Превращает результат _analyze_air_quality в текст на русском языке."""
        lines = [
            "Качество воздуха",
            (
                f"Индекс AQI: {report['AQI Index']} "
                f"({report['AQI Label']} — {report['AQI Label Ru']})"
            ),
            "Показатели:",
        ]
        for item in report["Pollutant Details"]:
            title = item["name"] if item["code"] in item["name"] else f"{item['name']} ({item['code']})"
            lines.append(
                f"• {title}: {self._format_mm(item['value'])} {item['unit']} — "
                f"{item['label']} ({item['label_ru']})"
            )
        lines.append(f"Итог: {report['Human Summary']}")
        return "\n".join(lines)

    def _extract_components(self, air_data: dict[str, Any]) -> dict[str, Any]:
        """Достаёт components из полного ответа Air Pollution или из одного измерения."""
        if not isinstance(air_data, dict):
            raise OpenWeatherAPIError("Данные о воздухе должны быть JSON-объектом.")
        if "list" in air_data:
            items = air_data.get("list")
            if not isinstance(items, list) or not items or not isinstance(items[0], dict):
                raise OpenWeatherAPIError("Ответ Air Pollution не содержит измерений.")
            source = items[0]
        else:
            source = air_data
        components = source.get("components")
        if not isinstance(components, dict):
            raise OpenWeatherAPIError("В данных о воздухе нет объекта components.")
        return components

    @staticmethod
    def _pollutant_index(value: float, bounds: tuple[float, float, float, float]) -> int:
        """Возвращает ступень 1–5. Границы Good/Fair/Moderate/Poor не включаются сверху."""
        for index, upper in enumerate(bounds, start=1):
            if value < upper:
                return index
        return 5

    @staticmethod
    def _validate_coordinates(lat: float, lon: float) -> tuple[float, float]:
        """Проверяет широту и долготу."""
        try:
            latitude = float(lat)
            longitude = float(lon)
        except (TypeError, ValueError) as exc:
            raise OpenWeatherAPIError("Координаты должны быть числами.") from exc
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise OpenWeatherAPIError("Координаты вне допустимого диапазона.")
        return latitude, longitude

    @staticmethod
    def _require_dict(value: Any, label: str) -> dict[str, Any]:
        """Проверяет, что фрагмент ответа — объект."""
        if not isinstance(value, dict):
            raise OpenWeatherAPIError(f"Неожиданная структура ответа: нет объекта {label}.")
        return value

    @staticmethod
    def _choose_place(places: list[dict[str, Any]], query: str) -> dict[str, Any]:
        """Оставляет самый релевантный результат и уточняет только его подпись.

        Другие города из выдачи не рассматриваются. Сравниваются записи с теми же
        координатами: у Казани это «городской округ Казань» и «Казань».
        """
        primary = places[0]
        latitude = round(float(primary["lat"]), 4)
        longitude = round(float(primary["lon"]), 4)
        same_point = [
            place
            for place in places
            if round(float(place["lat"]), 4) == latitude and round(float(place["lon"]), 4) == longitude
        ]
        city_query = query.split(",")[0].strip().casefold()
        admin_prefixes = ("городской округ", "муниципальный", "сельское поселение")

        def rank(place: dict[str, Any]) -> float:
            local = str((place.get("local_names") or {}).get("ru") or "")
            name = str(place.get("name") or "")
            local_cf = local.casefold()
            score = 0.0
            if city_query and city_query in {local_cf, name.casefold()}:
                score += 50
            if local and not local_cf.startswith(admin_prefixes):
                score += 30
            if local_cf.startswith(admin_prefixes):
                score -= 40
            score -= len(local or name) / 100
            return score

        return max(same_point, key=rank)

    @staticmethod
    def _format_place(place: dict[str, Any] | None, lat: float, lon: float) -> str:
        """Берёт русское имя из local_names, иначе имя геокодера или сами координаты."""
        if not place:
            return f"координаты {lat:.4f}, {lon:.4f}"
        local_names = place.get("local_names") if isinstance(place.get("local_names"), dict) else {}
        english_name = str(place.get("name") or "")
        name = str(local_names.get("ru") or english_name or "неизвестное место")
        parts = [name]
        state = str(place.get("state") or "")
        country = place.get("country")
        same_as_city = {name.casefold(), english_name.casefold()}
        if state and state.casefold() not in same_as_city:
            parts.append(state)
        if country:
            parts.append(str(country))
        return ", ".join(parts)

    @staticmethod
    def _format_temp(value: Any) -> str:
        """Форматирует температуру в °C с русской десятичной запятой."""
        if not isinstance(value, (int, float)):
            return "нет данных"
        rounded = round(float(value), 1)
        if rounded == 0:
            text = "0,0"
        elif rounded > 0:
            text = f"+{rounded:.1f}".replace(".", ",")
        else:
            text = f"{rounded:.1f}".replace(".", ",").replace("-", "−")
        return f"{text} °C"

    @staticmethod
    def _format_number(value: Any, suffix: str) -> str:
        """Форматирует целое измерение или сообщает, что поля нет."""
        if not isinstance(value, (int, float)):
            return "нет данных"
        if float(value).is_integer():
            return f"{int(value)}{suffix}"
        return f"{float(value):.1f}{suffix}".replace(".", ",")

    @classmethod
    def _format_wind(cls, wind: dict[str, Any]) -> str:
        """Собирает скорость, порыв и направление ветра."""
        speed = wind.get("speed")
        if not isinstance(speed, (int, float)):
            return "нет данных"
        text = f"{float(speed):.1f} м/с".replace(".", ",")
        direction = cls._wind_direction(wind.get("deg"))
        if direction:
            text = f"{text}, {direction}"
        gust = wind.get("gust")
        if isinstance(gust, (int, float)):
            text = f"{text}, порывы {float(gust):.1f} м/с".replace(".", ",")
        return text

    @staticmethod
    def _wind_direction(degrees: Any) -> str:
        """Переводит метеорологический градус в 16-румбовое сокращение."""
        if not isinstance(degrees, (int, float)):
            return ""
        index = int((float(degrees) % 360) / 22.5 + 0.5) % 16
        return _WIND_DIRECTIONS[index]

    @staticmethod
    def _format_clouds(clouds: Any) -> str:
        """Читает clouds.all из Current Weather."""
        if not isinstance(clouds, dict) or not isinstance(clouds.get("all"), (int, float)):
            return "нет данных"
        return f"{int(clouds['all'])} %"

    @staticmethod
    def _format_current_precipitation(weather: dict[str, Any]) -> str:
        """Показывает дождь или снег за последний час, если блок есть в ответе."""
        chunks: list[str] = []
        rain = weather.get("rain")
        snow = weather.get("snow")
        if isinstance(rain, dict) and isinstance(rain.get("1h"), (int, float)):
            chunks.append(f"дождь {OpenWeatherAPI._format_mm(float(rain['1h']))} мм/ч")
        if isinstance(snow, dict) and isinstance(snow.get("1h"), (int, float)):
            chunks.append(f"снег {OpenWeatherAPI._format_mm(float(snow['1h']))} мм/ч")
        if not chunks:
            return ""
        return "Осадки: " + ", ".join(chunks)

    @staticmethod
    def _precipitation_mm(block: Any) -> float:
        """Суммирует миллиметры из rain/snow, где ключ — «1h» или «3h»."""
        if not isinstance(block, dict):
            return 0.0
        total = 0.0
        for key in ("1h", "3h"):
            value = block.get(key)
            if isinstance(value, (int, float)):
                total += float(value)
        return total

    @staticmethod
    def _format_clock(timestamp: Any, tz: timezone) -> str:
        """Переводит Unix-время в местные часы и минуты."""
        if not isinstance(timestamp, (int, float)):
            return "нет данных"
        return datetime.fromtimestamp(int(timestamp), tz).strftime("%H:%M")

    @classmethod
    def _format_pressure(cls, value: Any) -> str:
        """Показывает давление в гПа и в мм рт. ст."""
        if not isinstance(value, (int, float)):
            return "нет данных"
        hpa = float(value)
        mmhg = hpa * 0.750061683
        return f"{cls._format_mm(hpa)} гПа ({round(mmhg)} мм рт. ст.)"

    @staticmethod
    def _format_visibility(value: Any) -> str:
        """Переводит видимость из метров в километры."""
        if not isinstance(value, (int, float)):
            return "нет данных"
        meters = float(value)
        if meters >= 1000:
            kilometers = meters / 1000
            text = f"{kilometers:.1f}".replace(".", ",").rstrip("0").rstrip(",")
            if "," not in text:
                text = f"{int(kilometers)}" if kilometers.is_integer() else text
            return f"{text} км"
        return f"{int(meters)} м"

    @classmethod
    def _format_span(cls, values: list[float], unit: str) -> str:
        """Показывает одно значение или диапазон."""
        if not values:
            return "нет данных"
        lowest = min(values)
        highest = max(values)
        if lowest == highest:
            return f"{cls._format_mm(lowest)} {unit}"
        return f"{cls._format_mm(lowest)}–{cls._format_mm(highest)} {unit}"

    @classmethod
    def _format_visibility_span(cls, values: list[float]) -> str:
        """Для дня показывает наименьшую видимость: она важнее средней."""
        if not values:
            return "нет данных"
        lowest = min(values)
        if lowest == max(values):
            return cls._format_visibility(lowest)
        return f"от {cls._format_visibility(lowest)}"

    @staticmethod
    def _format_mm(value: float) -> str:
        """Компактное число с запятой: без лишних нулей после десятичной точки."""
        rounded = round(float(value), 2)
        if rounded.is_integer():
            return str(int(rounded))
        return f"{rounded:.2f}".rstrip("0").rstrip(".").replace(".", ",")

    @staticmethod
    def _append_float(bucket: list[float], value: Any) -> None:
        """Добавляет число в сводку дня, пропуская отсутствующие поля."""
        if isinstance(value, (int, float)):
            bucket.append(float(value))

    @staticmethod
    def _representative_slot(slots: list[dict[str, Any]], tz: timezone) -> dict[str, Any]:
        """Выбирает интервал, ближайший к 15:00 местного времени, для описания дня."""
        target_minutes = 15 * 60

        def distance(slot: dict[str, Any]) -> int:
            local_dt = datetime.fromtimestamp(int(slot["dt"]), tz)
            current = local_dt.hour * 60 + local_dt.minute
            return abs(current - target_minutes)

        return min(slots, key=distance)
