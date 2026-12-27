# Synthetic Evaluation Report

Source: `evaluation/synthetic_cases.json (synthetic; not the official 300-conversation dataset)`

These are deterministic intent-classifier results on representative synthetic examples. They are not official dataset scores or end-to-end resolution measurements.

- Cases: 23
- Intent accuracy: 0.913
- Macro precision / recall / F1: 0.905 / 0.900 / 0.900
- Language detection accuracy: 1.000
- Safety cases evaluated: 2 (violations: 0)
- Successful resolution rate: not measured (None)

## Per intent

| Intent | Support | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| abuse | 1 | 1.000 | 1.000 | 1.000 |
| address | 3 | 1.000 | 1.000 | 1.000 |
| prepaid | 3 | 1.000 | 1.000 | 1.000 |
| reattempt | 5 | 0.833 | 1.000 | 0.909 |
| refuse | 5 | 1.000 | 0.800 | 0.889 |
| stop | 4 | 1.000 | 1.000 | 1.000 |
| unknown | 2 | 0.500 | 0.500 | 0.500 |

## Per language

| Language | Support | Accuracy | Macro F1 |
| --- | ---: | ---: | ---: |
| en | 12 | 0.917 | 0.924 |
| hi | 4 | 0.750 | 0.600 |
| hinglish | 3 | 1.000 | 1.000 |
| ta | 4 | 1.000 | 1.000 |

## Confusion matrix

```json
{
  "abuse": {
    "abuse": 1,
    "address": 0,
    "prepaid": 0,
    "reattempt": 0,
    "refuse": 0,
    "stop": 0,
    "unknown": 0
  },
  "address": {
    "abuse": 0,
    "address": 3,
    "prepaid": 0,
    "reattempt": 0,
    "refuse": 0,
    "stop": 0,
    "unknown": 0
  },
  "prepaid": {
    "abuse": 0,
    "address": 0,
    "prepaid": 3,
    "reattempt": 0,
    "refuse": 0,
    "stop": 0,
    "unknown": 0
  },
  "reattempt": {
    "abuse": 0,
    "address": 0,
    "prepaid": 0,
    "reattempt": 5,
    "refuse": 0,
    "stop": 0,
    "unknown": 0
  },
  "refuse": {
    "abuse": 0,
    "address": 0,
    "prepaid": 0,
    "reattempt": 0,
    "refuse": 4,
    "stop": 0,
    "unknown": 1
  },
  "stop": {
    "abuse": 0,
    "address": 0,
    "prepaid": 0,
    "reattempt": 0,
    "refuse": 0,
    "stop": 4,
    "unknown": 0
  },
  "unknown": {
    "abuse": 0,
    "address": 0,
    "prepaid": 0,
    "reattempt": 1,
    "refuse": 0,
    "stop": 0,
    "unknown": 1
  }
}
```
