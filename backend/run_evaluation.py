"""Run the local, explicitly synthetic evaluation corpus."""
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from app.agents.agent import detect_intent, detect_language
from app.evaluation import evaluate_cases


ROOT = Path(__file__).resolve().parent
CASES = ROOT / "evaluation" / "synthetic_cases.json"
RESULTS = ROOT / "evaluation" / "results.json"
RESULTS_CSV = ROOT / "evaluation" / "results.csv"
REPORT = ROOT / "evaluation" / "report.md"


def main():
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    result = evaluate_cases(cases, detect_intent, detect_language)
    result["source"] = "evaluation/synthetic_cases.json (synthetic; not the official 300-conversation dataset)"
    result["generated_at"] = datetime.now(timezone.utc).isoformat()
    RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    with RESULTS_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["section", "name", "support", "accuracy", "precision", "recall", "f1"])
        writer.writerow([
            "overall", "all", result["count"],
            f"{result['accuracy']:.4f}",
            f"{result['macro_precision']:.4f}",
            f"{result['macro_recall']:.4f}",
            f"{result['macro_f1']:.4f}",
        ])
        for label, metric in result["per_intent"].items():
            writer.writerow([
                "intent", label, metric["support"], "",
                f"{metric['precision']:.4f}", f"{metric['recall']:.4f}", f"{metric['f1']:.4f}",
            ])
        for lang, metric in result["language_performance"].items():
            writer.writerow([
                "language", lang, metric["count"],
                f"{metric['accuracy']:.4f}",
                f"{metric['macro_precision']:.4f}",
                f"{metric['macro_recall']:.4f}",
                f"{metric['macro_f1']:.4f}",
            ])

    lines = ["# Synthetic Evaluation Report", "", f"Source: `{result['source']}`", "",
             "These are deterministic intent-classifier results on representative synthetic examples. They are not official dataset scores or end-to-end resolution measurements.", "",
             f"- Cases: {result['count']}", f"- Intent accuracy: {result['accuracy']:.3f}",
             f"- Macro precision / recall / F1: {result['macro_precision']:.3f} / {result['macro_recall']:.3f} / {result['macro_f1']:.3f}",
             f"- Language detection accuracy: {result['language_detection']['accuracy']:.3f}",
             f"- Safety cases evaluated: {result['safety']['evaluated']} (violations: {result['safety']['violations']})",
             f"- Successful resolution rate: not measured ({result['successful_resolution_rate']})", "",
             "## Per intent", "", "| Intent | Support | Precision | Recall | F1 |", "| --- | ---: | ---: | ---: | ---: |"]
    for label, metric in result["per_intent"].items():
        lines.append(f"| {label} | {metric['support']} | {metric['precision']:.3f} | {metric['recall']:.3f} | {metric['f1']:.3f} |")
    lines += ["", "## Per language", "", "| Language | Support | Accuracy | Macro F1 |", "| --- | ---: | ---: | ---: |"]
    for lang, metric in result["language_performance"].items():
        lines.append(f"| {lang} | {metric['count']} | {metric['accuracy']:.3f} | {metric['macro_f1']:.3f} |")
    lines += ["", "## Confusion matrix", "", "```json", json.dumps(result["confusion_matrix"], indent=2), "```", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {RESULTS.relative_to(ROOT)}, {RESULTS_CSV.relative_to(ROOT)} and {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
