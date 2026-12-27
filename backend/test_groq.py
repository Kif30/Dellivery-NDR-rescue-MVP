
import asyncio

from app.integrations.llm import classify_message


async def main():
    # Test different languages and delivery-related intents.
    test_cases = [
        {
            "language": "english",
            "message": "Can I pay online instead of cash?",
            "expected": "prepaid",
        },
        {
            "language": "hindi",
            "message": "मेरा पता गलत है, मैं सही पता देना चाहता हूं।",
            "expected": "address",
        },
        {
            "language": "hinglish",
            "message": "Main parso subah ghar pe rahunga, delivery kar dena.",
            "expected": "reschedule",
        },
        {
            "language": "tamil",
            "message": "பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?",
            "expected": "prepaid",
        },
        {
            "language": "english",
            "message": "I don't want this order anymore.",
            "expected": "refuse",
        },
        {
            "language": "english",
            "message": "STOP",
            "expected": "stop",
        },
    ]

    passed = 0

    for index, case in enumerate(test_cases, start=1):
        result = await classify_message(
            message=case["message"],
            language=case["language"],
        )

        actual = result["intent"]
        success = actual == case["expected"]

        if success:
            passed += 1

        print(f"\nTest {index}: {'PASS' if success else 'FAIL'}")
        print("Language:", case["language"])
        print("Expected:", case["expected"])
        print("Actual:", actual)
        print("Confidence:", result["confidence"])

    print(f"\nResults: {passed}/{len(test_cases)} passed")


if __name__ == "__main__":
    asyncio.run(main())
