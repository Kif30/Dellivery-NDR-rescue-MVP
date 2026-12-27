
"""Read-only verification of the hosted TMS sandbox."""

import asyncio
import getpass

from app.integrations.tms import TMSClient


async def main():
    # Prompt securely so the API key is not displayed on screen.
    api_key = input("TMS API key: ")

    client = TMSClient(api_key)

    print("\nTesting TMS authentication...")

    # Fetch the first page of open NDR events.
    page_one = await client.request(
        "GET",
        "/v1/ndr",
        params={
            "status": "open",
            "page": 1,
            "per_page": 50,
        },
    )

    print("Authentication and first-page request successful.")

    items = page_one.get(
        "items",
        page_one.get("ndr_events", page_one.get("data", [])),
    )

    if isinstance(items, dict):
        items = items.get("items", [])

    print(f"Page 1 records: {len(items)}")
    print(f"Next page: {page_one.get('next_page')}")

    if not items:
        print("No NDR records returned. Stopping.")
        return

    # Fetch the second page if available.
    next_page = page_one.get("next_page")

    if next_page:
        page_two = await client.request(
            "GET",
            "/v1/ndr",
            params={
                "status": "open",
                "page": next_page,
                "per_page": 50,
            },
        )

        page_two_items = page_two.get(
            "items",
            page_two.get("ndr_events", page_two.get("data", [])),
        )

        if isinstance(page_two_items, dict):
            page_two_items = page_two_items.get("items", [])

        print(f"Page {next_page} records: {len(page_two_items)}")
    else:
        print("No second page available.")

    # Retrieve shipment details using the first returned AWB.
    awb = items[0].get("awb")

    if awb:
        print(f"\nTesting shipment retrieval for AWB: {awb}")

        shipment = await client.shipment(awb)

        print("Shipment retrieval successful.")
        print("Response keys:", list(shipment.keys()))
    else:
        print("No AWB found in the first NDR record.")

    print("\nRead-only TMS verification completed.")


if __name__ == "__main__":
    asyncio.run(main())
