import os
from dotenv import load_dotenv
load_dotenv()

from OpenWeatherAPI import OpenWeatherAPI

print("ENV OPENWEATHER_API_KEY =", repr(os.getenv("OPENWEATHER_API_KEY")))
print("ENV API_KEY             =", repr(os.getenv("API_KEY")))

api = OpenWeatherAPI()
print("\n--- Что реально внутри объекта api ---")
for name, value in vars(api).items():
    print(f"{name} = {repr(value)}")