
import json
from app.integrations.tms import TMSClient


async def main():
    import asyncio

    api_key = input("TMS API key: ").strip()
    client = TMSClient(api_key)

    print("Creating a fresh sandbox NDR...")

    result = await client.request(
        "POST",
        "/v1/sandbox/ndr",
        json_body={
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "customer_name": "Sandbox Test",
        },
    )

    print("\nSandbox NDR created.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
