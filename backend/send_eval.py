
import httpx

BASE_URL = "http://127.0.0.1:8000"

CONVERSATION_ID = "70acc027-ea49-45f3-a264-2cac458e499e"


def send_message(text):
    response = httpx.post(
        f"{BASE_URL}/api/eval/conversations/{CONVERSATION_ID}/messages",
        json={"text": text},
        timeout=60,
    )

    print("HTTP status:", response.status_code)
    response.raise_for_status()

    result = response.json()

    for message in result.get("messages", []):
        print("Agent:", message.get("text", ""))


if __name__ == "__main__":
    customer_message = input("Customer: ")
    send_message(customer_message)
