from app.evaluation import classification_metrics, evaluate_cases


def test_classification_metrics_include_confusion_and_f1():
    result = classification_metrics([
        {"expected": "address", "predicted": "address"},
        {"expected": "address", "predicted": "unknown"},
        {"expected": "unknown", "predicted": "unknown"},
    ])
    assert result["count"] == 3
    assert result["accuracy"] == 2 / 3
    assert result["confusion_matrix"]["address"]["unknown"] == 1
    assert result["per_intent"]["address"]["recall"] == 0.5


def test_empty_evaluation_is_safe():
    result = classification_metrics([])
    assert result["accuracy"] == 0
    assert result["confusion_matrix"] == {}


def test_evaluation_labels_synthetic_source_and_language():
    result = evaluate_cases([{"synthetic": True, "language": "en", "text": "STOP", "expected": "stop"}], lambda _: "stop", lambda *_: "en")
    assert result["dataset_type"] == "synthetic"
    assert result["language_detection"]["accuracy"] == 1
    assert result["successful_resolution_rate"] is None
