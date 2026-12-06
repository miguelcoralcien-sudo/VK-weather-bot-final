import os
from dotenv import load_dotenv

load_dotenv()

# Проверяем обе возможные переменные
key1 = os.getenv("OPENWEATHER_API_KEY")
key2 = os.getenv("API_KEY")

print(f"OPENWEATHER_API_KEY: '{key1}'")
print(f"API_KEY: '{key2}'")

# Проверяем длину и формат
active_key = key1 or key2
if active_key:
    print(f"\nДлина ключа: {len(active_key)}")
    print(f"Первые 10 символов: {active_key[:10]}")
    print(f"Последние 10 символов: {active_key[-10:]}")
    print(f"Есть пробелы в начале/конце: '{active_key}' != '{active_key.strip()}'")
else:
    print("\n❌ Ключ не найден!")