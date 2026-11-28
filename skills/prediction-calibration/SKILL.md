---
name: prediction-calibration
description: Log falsifiable predictions with probabilities, score outcomes with Brier scores, and automatically boost or decay causal edge confidences in Hermes memory.
---

# Prediction Calibration & Causal Confidence Decay

Hold Friday accountable to reality instead of unverified confidence.

## Protocol

1. **Log falsifiable forecasts:**
   - Whenever estimating hardware price drops (NanoKomputer BOM), commute rain impact, task/project deadlines, or Council recommendations, record:
     - `claim`: concrete, verifiable statement
     - `domain`: `bom | commute | campus | tech | council | general`
     - `probability`: explicit confidence between `0.05` and `0.95`
     - `due_date`: when to check the outcome
     - Optional `causal_cause` + `causal_effect` link in `hermes_memory.db`
2. **Score with Brier Score:**
   - On resolution (`correct = 1.0`, `incorrect = 0.0`), compute `brier = (p - outcome)^2`.
   - Lower Brier score means sharper, better-calibrated judgment (`0.00` = perfect, `0.25` = coin flip).
3. **Close the causal loop:**
   - Correct linked prediction: boost edge confidence (`+0.08`, capped at `0.98`).
   - Incorrect linked prediction: decay edge confidence (`-0.12`, floored at `0.15`) so bad heuristics lose influence automatically.
