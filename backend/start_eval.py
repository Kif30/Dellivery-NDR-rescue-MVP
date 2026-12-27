
import getpass
import httpx


BASE_URL = "http://127.0.0.1:8000"
AWB = "DLVS70B4B16F"


def main():
    api_key = input("Enter TMS sandbox API key: ").strip()

    payload = {
        "awb": AWB,
        "tms_api_key": api_key,
    }

    response = httpx.post(
        f"{BASE_URL}/api/eval/conversations",
        json=payload,
        timeout=60,
    )

    print("HTTP status:", response.status_code)
    response.raise_for_status()

    result = response.json()

    print("\nConversation ID:", result.get("conversation_id"))
    print("\nAgent's opening messages:")

    for message in result.get("messages", []):
        print("-", message.get("text", ""))


if __name__ == "__main__":
    main()
