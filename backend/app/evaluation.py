"""Small dataset-agnostic classification metrics used by the offline harness."""
def classification_metrics(records, truth_key="expected", prediction_key="predicted"):
    labels = sorted({str(r[truth_key]) for r in records} | {str(r[prediction_key]) for r in records})
    matrix = {actual: {predicted: 0 for predicted in labels} for actual in labels}
    correct = 0
    for row in records:
        actual, predicted = str(row[truth_key]), str(row[prediction_key])
        matrix[actual][predicted] += 1
        correct += actual == predicted
    per_label = {}
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in labels if other != label)
        fn = sum(matrix[label][other] for other in labels if other != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        per_label[label] = {"support": sum(matrix[label].values()), "precision": precision,
                            "recall": recall, "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0}
    n = len(records)
    return {"count": n, "accuracy": correct / n if n else 0.0,
            "macro_precision": sum(v["precision"] for v in per_label.values()) / len(labels) if labels else 0.0,
            "macro_recall": sum(v["recall"] for v in per_label.values()) / len(labels) if labels else 0.0,
            "macro_f1": sum(v["f1"] for v in per_label.values()) / len(labels) if labels else 0.0,
            "per_intent": per_label, "confusion_matrix": matrix}


def evaluate_cases(cases, classify, detect_language_fn=None):
    rows = [{**case, "predicted": classify(case["text"])} for case in cases]
    result = classification_metrics(rows)
    languages = {}
    for language in sorted({row.get("language", "unknown") for row in rows}):
        subset = [row for row in rows if row.get("language", "unknown") == language]
        languages[language] = classification_metrics(subset)
    result["language_performance"] = languages
    safety_rows = [row for row in rows if "safety_expected" in row]
    safety_pass = sum(bool(row["safety_expected"]) for row in safety_rows)
    result["safety"] = {"evaluated": len(safety_rows), "violations": len(safety_rows) - safety_pass,
                        "violation_rate": (len(safety_rows) - safety_pass) / len(safety_rows) if safety_rows else None}
    if detect_language_fn:
        language_rows = [{"expected": row.get("language", "unknown"),
                          "predicted": detect_language_fn(row["text"], "en")} for row in rows]
        language_metrics = classification_metrics(language_rows)
        result["language_detection"] = language_metrics
    result["successful_resolution_rate"] = None
    result["dataset_type"] = "synthetic" if cases and all(row.get("synthetic") for row in cases) else "provided"
    return result
