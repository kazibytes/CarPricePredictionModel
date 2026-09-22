import os
import sys
import tensorflow as tf
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import clear_output
from six.moves import urllib
from sklearn.model_selection import train_test_split

data = pd.read_csv('pakwheels_pakistan_automobile_dataset.csv')
print(data.head())

train_data, test_data = train_test_split(data, test_size=0.2, random_state=42)
print(f"Train set: {train_data.shape[0]} samples")
print(f"Test set: {test_data.shape[0]} samples")

LABEL_KEY = 'price_category'
NUMERIC_KEYS = ['model', 'mileage', 'engine_capacity', 'post_date', 'vehicle_age']
CATEGORICAL_KEYS = ['title', 'city', 'fuel_type', 'transmission', 'registered',
                    'color', 'assembly', 'mileage_category', 'post_day_of_week']

y_train = train_data.pop(LABEL_KEY).map({'Low': 0, 'Medium': 1, 'High': 2})
y_eval = test_data.pop(LABEL_KEY).map({'Low': 0, 'Medium': 1, 'High': 2})


def one_hot_encode(df):
    categories = pd.get_dummies(df[CATEGORICAL_KEYS])
    return pd.concat([df[NUMERIC_KEYS], categories], axis=1)


dftrain = one_hot_encode(train_data)
dfeval = one_hot_encode(test_data)
dftrain, dfeval = dftrain.align(dfeval, join='outer', axis=1)
dftrain = dftrain.fillna(0)
dfeval = dfeval.fillna(0)


def make_input_fn(data_df, label_df, num_epochs=10, shuffle=True, batch_size=32):
    def input_function():
        ds = tf.data.Dataset.from_tensor_slices(
            (tf.cast(data_df.values, tf.float32), tf.cast(label_df.values, tf.int64)))
        if shuffle:
            ds = ds.shuffle(1000)
        ds = ds.batch(batch_size).repeat(num_epochs)
        return ds
    return input_function


train_input_fn = make_input_fn(dftrain, y_train)
eval_input_fn = make_input_fn(dfeval, y_eval, num_epochs=1, shuffle=False)

linear_est = tf.keras.Sequential([
    tf.keras.layers.Dense(3, activation='softmax')
])
linear_est.compile(optimizer='sgd',
                   loss='sparse_categorical_crossentropy',
                   metrics=['accuracy'])