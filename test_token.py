import os
from dotenv import load_dotenv
import requests

load_dotenv()
token = os.getenv("VK_BOT_TOKEN")

response = requests.get(
    "https://api.vk.com/method/groups.getById",
    params={
        "access_token": token,
        "v": "5.131"
    }
)

print("Ответ API:", response.json())
