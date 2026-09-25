import os
import sys
import tensorflow as tf
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import clear_output
from six.moves import urllib
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

# Show which devices TensorFlow will train on (GPU when running in WSL2).
_gpus = tf.config.list_physical_devices('GPU')
print(f"TensorFlow {tf.__version__} | Devices: {_gpus if _gpus else 'CPU only'}")

data = pd.read_csv('../datasets/pakwheels_pakistan_automobile_dataset.csv')
print("\nDataset Preview:")
print(data[['title', 'model', 'mileage', 'engine_capacity', 'price', 'price_category']].head())

train_data, test_data = train_test_split(data, test_size=0.2, random_state=42)
print(f"\nTrain set: {train_data.shape[0]} samples")
print(f"Test set:  {test_data.shape[0]} samples")

LABEL_KEY = 'price_category'
NUMERIC_KEYS = ['model', 'mileage', 'engine_capacity', 'vehicle_age']
CATEGORICAL_KEYS = ['title', 'city', 'fuel_type', 'transmission', 'registered',
                    'color', 'assembly', 'mileage_category', 'post_day_of_week']

# Keep raw test metadata for human-readable prediction display later
test_raw_info = test_data[['title', 'model', 'mileage', 'engine_capacity', 'price', LABEL_KEY]].copy()

LABEL_MAP = {'Low': 0, 'Medium': 1, 'High': 2}
INV_LABEL_MAP = {v: k for k, v in LABEL_MAP.items()}

y_train = train_data.pop(LABEL_KEY).map(LABEL_MAP)
y_eval = test_data.pop(LABEL_KEY).map(LABEL_MAP)

# Standardize numeric columns for stable gradient descent
scaler = StandardScaler()
train_data[NUMERIC_KEYS] = scaler.fit_transform(train_data[NUMERIC_KEYS])
test_data[NUMERIC_KEYS] = scaler.transform(test_data[NUMERIC_KEYS])


def one_hot_encode(df):
    categories = pd.get_dummies(df[CATEGORICAL_KEYS], dtype=np.float32)
    return pd.concat([df[NUMERIC_KEYS].astype(np.float32), categories], axis=1)


print("\nOne-hot encoding features...")
dftrain = one_hot_encode(train_data)
dfeval = one_hot_encode(test_data)
dftrain, dfeval = dftrain.align(dfeval, join='outer', axis=1, fill_value=0.0)
print(f"Total features after encoding: {dftrain.shape[1]}")


def make_input_fn(data_df, label_df, shuffle=True, batch_size=64):
    def input_function():
        ds = tf.data.Dataset.from_tensor_slices(
            (data_df.values.astype(np.float32), label_df.values.astype(np.int64)))
        if shuffle:
            ds = ds.shuffle(1000, seed=42)
        ds = ds.batch(batch_size).prefetch(tf.data.AUTOTUNE)
        return ds
    return input_function


train_input_fn = make_input_fn(dftrain, y_train, shuffle=True)
eval_input_fn = make_input_fn(dfeval, y_eval, shuffle=False)

train_ds = train_input_fn()
eval_ds = eval_input_fn()

print("\nBuilding model...")
linear_est = tf.keras.Sequential([
    tf.keras.layers.Dense(3, activation='softmax')
])
linear_est.compile(optimizer='adam',
                   loss='sparse_categorical_crossentropy',
                   metrics=['accuracy'])

print("\n--- Training on CPU (5 Epochs) ---")
history = linear_est.fit(
    train_ds,
    epochs=5,
    validation_data=eval_ds,
    verbose=1
)

print("\n--- Model Evaluation ---")
eval_loss, eval_acc = linear_est.evaluate(eval_ds, verbose=0)
print(f"Test Loss    : {eval_loss:.4f}")
print(f"Test Accuracy: {eval_acc * 100:.2f}%")

print("\n--- Sample Predictions (First 10 Test Cars) ---")
sample_features = dfeval.iloc[:10].values.astype(np.float32)
sample_predictions = linear_est.predict(sample_features, verbose=0)

for idx in range(10):
    row_info = test_raw_info.iloc[idx]
    actual_cat = row_info[LABEL_KEY]
    pred_idx = int(np.argmax(sample_predictions[idx]))
    pred_cat = INV_LABEL_MAP[pred_idx]
    confidence = sample_predictions[idx][pred_idx] * 100
    is_correct = "CORRECT" if pred_cat == actual_cat else "MISMATCH"

    probs_str = " | ".join([f"{INV_LABEL_MAP[i]}: {sample_predictions[idx][i]*100:4.1f}%" for i in range(3)])

    print(f"\nCar #{idx + 1:02d} [{is_correct}] {row_info['title']} ({row_info['model']})")
    print(f"  Price: PKR {row_info['price']:,} | Mileage: {row_info['mileage']:,} km | Engine: {row_info['engine_capacity']} cc")
    print(f"  Actual: {actual_cat:6s} | Predicted: {pred_cat:6s} ({confidence:4.1f}% confidence)")
    print(f"  Probabilities -> [{probs_str}]")

