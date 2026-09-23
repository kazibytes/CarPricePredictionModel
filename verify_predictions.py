"""Review model prediction quality and verify it with random test cases.

Reuses the exact pipeline from car_price_prediction.py (importing it retrains
the model with the fixed seeds used there), then runs:

  Part 1 - Full held-out test set review:
           confusion matrix, per-class precision/recall/F1, train/test gap,
           confidence calibration (are 90%+ confidences actually 90%+ right?).
  Part 2 - Random test cases:
           Set A: 1000 random held-out cars with known true labels -> accuracy.
           Set B: same cars with jittered numeric specs (robustness) -> accuracy.
           Set C: budget / premium profile probes with domain-expected labels.
           Results are saved to random_test_cases.csv.

Run:  python verify_predictions.py
"""

import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split

SEED = 12345
np.random.seed(SEED)
tf.random.set_seed(SEED)

# Importing executes the training script (it has no main guard), giving us
# the identical trained model, scaler and feature layout.
import car_price_prediction as m

INV = m.INV_LABEL_MAP
LABELS = ["Low", "Medium", "High"]
N_RANDOM = 1000
N_PROFILE = 300


def featurize(raw_df, feature_columns):
    """Apply the training pipeline's scaler + one-hot encoding to raw rows."""
    df = raw_df.copy()
    df[m.NUMERIC_KEYS] = m.scaler.transform(df[m.NUMERIC_KEYS])
    cats = pd.get_dummies(df[m.CATEGORICAL_KEYS], dtype=np.float32)
    X = pd.concat([df[m.NUMERIC_KEYS].astype(np.float32), cats], axis=1)
    return X.reindex(columns=feature_columns, fill_value=0.0).values.astype(np.float32)


def predict(raw_df, feature_columns):
    probs = m.linear_est.predict(featurize(raw_df, feature_columns), verbose=0)
    idx = probs.argmax(axis=1)
    return np.array([INV[i] for i in idx]), probs.max(axis=1), probs


def bar(value, maximum, width=30):
    filled = int(round(width * min(value / maximum, 1.0)))
    return "#" * filled + "." * (width - filled)


FEATURE_COLUMNS = m.dftrain.columns
sep = "=" * 70

# ---------------------------------------------------------------- Part 1 ----
print(f"\n{sep}\n PART 1 - Full held-out test set review (n={len(m.dfeval)})\n{sep}")

y_true = m.y_eval.values
probs = m.linear_est.predict(m.dfeval.values.astype(np.float32), verbose=0)
pred_idx = probs.argmax(axis=1)
conf = probs.max(axis=1)
y_pred = pred_idx

acc = (y_pred == y_true).mean()
baseline = max(np.bincount(y_true, minlength=3)) / len(y_true)
last_train_acc = m.history.history["accuracy"][-1]
last_val_acc = m.history.history["val_accuracy"][-1]

print(f"Accuracy            : {acc * 100:.2f}%")
print(f"Majority baseline   : {baseline * 100:.2f}%  (always guessing one class)")
print(f"Train acc (last ep) : {last_train_acc * 100:.2f}%  -> train/test gap: {(last_train_acc - acc) * 100:+.2f} pts")
print(f"Features after 1-he : {FEATURE_COLUMNS.shape[0]}  (title has 7,285 unique values)")
print(f"Class distribution  : {dict(zip(LABELS, np.round(np.bincount(y_true, minlength=3) / len(y_true), 3)))}")

print("\nConfusion matrix (rows = actual, cols = predicted):")
print(f"{'':>8}" + "".join(f"{c:>9}" for c in LABELS))
cm = confusion_matrix(y_true, y_pred, labels=[0, 1, 2])
for i, row in enumerate(cm):
    print(f"{LABELS[i]:>8}" + "".join(f"{v:>9}" for v in row))
diag = np.diag(cm)
for i in range(3):
    row_total = cm[i].sum()
    print(f"  recall {LABELS[i]:>6}: {diag[i] / row_total * 100:5.1f}%  ({diag[i]}/{row_total})")

print("\nPer-class report:")
print(classification_report(y_true, y_pred, target_names=LABELS, digits=3))

# Confidence calibration: are stated confidences honest?
print("Confidence calibration (is '90% confident' right 90% of the time?):")
buckets = [(0.0, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.8),
           (0.8, 0.9), (0.9, 0.95), (0.95, 1.001)]
ece = 0.0
print(f"  {'range':>12} {'n':>6} {'avg conf':>9} {'accuracy':>9}")
for lo, hi in buckets:
    mask = (conf >= lo) & (conf < hi)
    if mask.sum() == 0:
        continue
    avg_conf, acc_b = conf[mask].mean(), (y_pred[mask] == y_true[mask]).mean()
    ece += mask.mean() * abs(avg_conf - acc_b)
    print(f"  {f'{lo:.0%}-{hi:.0%}':>12} {mask.sum():>6} {avg_conf * 100:>8.1f}% {acc_b * 100:>8.1f}%")
print(f"  Mean confidence: {conf.mean() * 100:.1f}% vs Accuracy: {acc * 100:.1f}%")
print(f"  Expected Calibration Error (ECE): {ece * 100:.2f} pts (lower = better)")

# ---------------------------------------------------------------- Part 2 ----
print(f"\n{sep}\n PART 2 - Random test cases\n{sep}")

# Recreate the deterministic split to get the untouched held-out rows.
_, heldout = train_test_split(m.data, test_size=0.2, random_state=42)
pool = heldout.reset_index(drop=True)

# Set A: purely random held-out cars - ground-truth labels are exact.
set_a = pool.sample(n=N_RANDOM, random_state=SEED).reset_index(drop=True)
a_pred, a_conf, _ = predict(set_a, FEATURE_COLUMNS)
set_a["predicted_category"] = a_pred
set_a["confidence"] = a_conf
set_a["expected_category"] = set_a["price_category"]
set_a["test_set"] = "A_random_heldout"
set_a["match"] = set_a.predicted_category == set_a.expected_category
print(f"Set A - {N_RANDOM} random held-out cars (true labels known):")
print(f"  Accuracy on random cases: {set_a.match.mean() * 100:.2f}%")
for lab in LABELS:
    sub = set_a[set_a.price_category == lab]
    print(f"    {lab:>6}: {sub.match.mean() * 100:5.1f}% ({sub.match.sum()}/{len(sub)})")

# Set B: jitter numeric specs slightly - labels stay effectively the same,
# so any accuracy drop shows brittleness to small input noise.
set_b = set_a.drop(columns=["predicted_category", "confidence", "expected_category",
                            "test_set", "match"]).copy()
set_b["mileage"] = (set_b.mileage * np.random.uniform(0.9, 1.1, len(set_b))).clip(1, 1_000_000).astype(int)
old_model = set_b["model"].copy()
set_b["model"] = (set_b.model + np.random.choice([-1, 0, 1], len(set_b))).clip(1990, 2024)
set_b["vehicle_age"] = (set_b.vehicle_age + (old_model - set_b.model)).clip(0, 40)
set_b["engine_capacity"] = (set_b.engine_capacity + np.random.randint(-50, 51, len(set_b))).clip(100, None)
b_pred, b_conf, _ = predict(set_b, FEATURE_COLUMNS)
set_b["predicted_category"] = b_pred
set_b["confidence"] = b_conf
set_b["expected_category"] = set_b["price_category"]
set_b["test_set"] = "B_jittered"
set_b["match"] = set_b.predicted_category == set_b.expected_category
print(f"\nSet B - same cars with jittered specs (+-10% mileage, +-1 year, +-50cc):")
print(f"  Accuracy on jittered cases: {set_b.match.mean() * 100:.2f}%  "
      f"(delta vs Set A: {(set_b.match.mean() - set_a.match.mean()) * 100:+.2f} pts)")

# Set C: profile probes - expected label comes from a domain rule, not price,
# since the model never sees price.
budget = pool[(pool.vehicle_age >= 12) | (pool.mileage >= 180_000)]
budget = budget[budget.engine_capacity <= 1400]
premium = pool[(pool.vehicle_age <= 4) & (pool.engine_capacity >= 1800) & (pool.mileage <= 40_000)]

def probe(df, expected, name):
    n = min(N_PROFILE, len(df))
    if n == 0:
        print(f"{name}: no matching rows found")
        return None
    s = df.sample(n=n, random_state=SEED).reset_index(drop=True).copy()
    pred, cnf, _ = predict(s, FEATURE_COLUMNS)
    s["predicted_category"] = pred
    s["confidence"] = cnf
    s["expected_category"] = expected
    s["test_set"] = name
    s["match"] = s.predicted_category == s.expected_category
    print(f"{name}: expected '{expected}' -> {(s.predicted_category == expected).mean() * 100:.1f}% agreement (n={n})")
    print(f"    predicted split: {dict(s.predicted_category.value_counts())}")
    return s

print("\nSet C - domain-profile probes (expected label from a rule, since price is not a feature):")
set_c1 = probe(budget, "Low", "C_budget_profile")
set_c2 = probe(premium, "High", "C_premium_profile")

# Save every generated test case with its outcome.
cases = pd.concat([set_a, set_b, set_c1, set_c2], ignore_index=True)
cases.to_csv("random_test_cases.csv", index=False)
print(f"\nSaved {len(cases)} test cases -> random_test_cases.csv")

# Show 10 random examples in the familiar display format.
print(f"\n--- 10 Random Test Cases ---")
show = set_a.sample(n=10, random_state=SEED).sort_values("price", ascending=False)
for i, (_, r) in enumerate(show.iterrows(), 1):
    ok = "CORRECT" if r.match else "MISMATCH"
    print(f"\nCase #{i:02d} [{ok}] {r.title} ({r.model}) | set A")
    print(f"  Price: PKR {r.price:,} | Mileage: {r.mileage:,} km | Engine: {r.engine_capacity} cc")
    print(f"  Actual: {r.price_category:6s} | Predicted: {r.predicted_category:6s} ({r.confidence * 100:.1f}%)")

print(f"\n{sep}\n Summary\n{sep}")
print(f"Full test accuracy          : {acc * 100:.2f}% (baseline {baseline * 100:.1f}%)")
print(f"Random cases (Set A)        : {set_a.match.mean() * 100:.2f}%")
print(f"Jittered cases (Set B)      : {set_b.match.mean() * 100:.2f}%")
if set_c1 is not None:
    print(f"Budget profile expectation  : {(set_c1.predicted_category == 'Low').mean() * 100:.1f}%")
if set_c2 is not None:
    print(f"Premium profile expectation : {(set_c2.predicted_category == 'High').mean() * 100:.1f}%")
print(f"Calibration error (ECE)     : {ece * 100:.2f} pts")
