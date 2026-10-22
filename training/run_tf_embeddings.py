"""TensorFlow/Keras MLP with learned embeddings for categoricals, on log(price).

uv run --group tf python -u training/run_tf_embeddings.py [--name tf_embed_v0]

Same protocol as the other contenders (see common.run_benchmark). Numeric features are
standardised with statistics from the fit data only; categories seen fewer than RARE_BELOW
times in the fit data share one out-of-vocabulary embedding.
"""

from __future__ import annotations

import argparse
import os

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import tensorflow as tf  # noqa: E402

from carprice.features import CATEGORICAL, NUMERIC, build_features  # noqa: E402
from common import run_benchmark  # noqa: E402

RARE_BELOW = 5
SEED = 42


class Encoder:
    """Fit on one frame, transform any frame into (categorical id matrix, numeric matrix)."""

    def fit(self, df: pd.DataFrame) -> Encoder:
        x = build_features(df)
        self.vocab = {}
        for col in CATEGORICAL:
            counts = x[col].value_counts()
            keep = counts[counts >= RARE_BELOW].index
            self.vocab[col] = {v: i + 1 for i, v in enumerate(sorted(keep))}  # 0 = OOV
        num = x[NUMERIC]
        self.median = num.median()
        filled = num.fillna(self.median)
        self.mean, self.std = filled.mean(), filled.std().replace(0, 1.0)
        return self

    def transform(self, df: pd.DataFrame):
        x = build_features(df)
        cats = np.stack([x[c].map(self.vocab[c]).fillna(0).astype("int32") for c in CATEGORICAL], 1)
        num = x[NUMERIC]
        missing = num["engine_capacity"].isna().to_numpy(dtype="float32")[:, None]
        scaled = ((num.fillna(self.median) - self.mean) / self.std).to_numpy("float32")
        return cats, np.hstack([scaled, missing])

    def cardinalities(self) -> list[int]:
        return [len(self.vocab[c]) + 1 for c in CATEGORICAL]


def build_model(cards: list[int], n_num: int, args) -> tf.keras.Model:
    cat_in = tf.keras.Input((len(cards),), dtype="int32", name="cats")
    num_in = tf.keras.Input((n_num,), name="nums")
    parts = [num_in]
    for i, card in enumerate(cards):
        dim = int(min(args.max_emb, max(2, round(1.6 * card**0.56))))
        emb = tf.keras.layers.Embedding(card, dim, name=f"emb_{CATEGORICAL[i]}")(cat_in[:, i])
        parts.append(tf.keras.layers.Dropout(args.emb_dropout)(emb))
    h = tf.keras.layers.Concatenate()(parts)
    for units in args.hidden:
        h = tf.keras.layers.Dense(units, kernel_regularizer=tf.keras.regularizers.l2(args.l2))(h)
        h = tf.keras.layers.BatchNormalization()(h)
        h = tf.keras.layers.Activation("relu")(h)
        h = tf.keras.layers.Dropout(args.dropout)(h)
    out = tf.keras.layers.Dense(1)(h)
    model = tf.keras.Model([cat_in, num_in], out)
    model.compile(
        optimizer=tf.keras.optimizers.Adam(args.lr), loss=tf.keras.losses.Huber(delta=0.5)
    )
    return model


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="tf_embed_v0")
    parser.add_argument("--lr", type=float, default=2e-3)
    parser.add_argument("--batch", type=int, default=256)
    parser.add_argument("--hidden", type=int, nargs="+", default=[256, 128, 64])
    parser.add_argument("--dropout", type=float, default=0.15)
    parser.add_argument("--emb-dropout", type=float, default=0.1)
    parser.add_argument("--l2", type=float, default=1e-5)
    parser.add_argument("--max-emb", type=int, default=24)
    parser.add_argument("--max-epochs", type=int, default=200)
    parser.add_argument("--patience", type=int, default=20)
    args = parser.parse_args()

    def target(df: pd.DataFrame, mu: float, sd: float) -> np.ndarray:
        return ((np.log(df["price"].astype(float)) - mu) / sd).to_numpy("float32")

    def cv_fit_predict(fit_df, val_df):
        tf.keras.utils.set_random_seed(SEED)
        enc = Encoder().fit(fit_df)
        (c_fit, n_fit), (c_val, n_val) = enc.transform(fit_df), enc.transform(val_df)
        log_fit = np.log(fit_df["price"].astype(float))
        mu, sd = float(log_fit.mean()), float(log_fit.std())
        model = build_model(enc.cardinalities(), n_fit.shape[1], args)
        callbacks = [
            tf.keras.callbacks.EarlyStopping(
                patience=args.patience, restore_best_weights=True, monitor="val_loss"
            ),
            tf.keras.callbacks.ReduceLROnPlateau(
                factor=0.5, patience=max(1, args.patience // 3), min_lr=1e-5
            ),
        ]
        hist = model.fit(
            [c_fit, n_fit],
            target(fit_df, mu, sd),
            validation_data=([c_val, n_val], target(val_df, mu, sd)),
            epochs=args.max_epochs,
            batch_size=args.batch,
            callbacks=callbacks,
            verbose=0,
        )
        best_epoch = int(np.argmin(hist.history["val_loss"])) + 1
        pred = model.predict([c_val, n_val], batch_size=2048, verbose=0)[:, 0]
        return np.exp(pred * sd + mu), best_epoch

    def final_fit_predict(train_df, golden_df, n_epochs):
        tf.keras.utils.set_random_seed(SEED)
        enc = Encoder().fit(train_df)
        (c_tr, n_tr), (c_go, n_go) = enc.transform(train_df), enc.transform(golden_df)
        log_tr = np.log(train_df["price"].astype(float))
        mu, sd = float(log_tr.mean()), float(log_tr.std())
        model = build_model(enc.cardinalities(), n_tr.shape[1], args)
        model.fit(
            [c_tr, n_tr],
            target(train_df, mu, sd),
            epochs=n_epochs,
            batch_size=args.batch,
            callbacks=[
                tf.keras.callbacks.ReduceLROnPlateau(
                    monitor="loss", factor=0.5, patience=max(1, args.patience // 3), min_lr=1e-5
                )
            ],
            verbose=0,
        )
        return np.exp(model.predict([c_go, n_go], batch_size=2048, verbose=0)[:, 0] * sd + mu)

    run_benchmark(args.name, cv_fit_predict, final_fit_predict, vars(args))


if __name__ == "__main__":
    main()
