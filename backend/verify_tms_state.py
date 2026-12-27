
import asyncio
import json

from app.integrations.tms import TMSClient


AWB = "DLVS70B4B16F"


async def main():
    api_key = input("TMS API key: ").strip()
    client = TMSClient(api_key)

    print(f"\nFetching shipment: {AWB}")

    shipment = await client.shipment(AWB)

    print("\nCurrent shipment status:")
    print(json.dumps(shipment, indent=2))

    print("\nTimeline:")
    print(json.dumps(shipment.get("timeline", []), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
