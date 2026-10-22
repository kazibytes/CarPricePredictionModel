"""Error analysis on out-of-fold predictions (train pool only; the golden set is not touched).

uv run python training/error_analysis.py [--name lightgbm_v0]
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from common import ARTIFACTS, load_train_pool

pd.set_option("display.width", 220, "display.max_columns", 30, "display.max_colwidth", 48)
pd.set_option("display.max_rows", 200)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="lightgbm_v0")
    args = parser.parse_args()

    train = load_train_pool()
    oof = pd.read_parquet(ARTIFACTS / f"{args.name}_oof.parquet").set_index("source_row")["pred"]
    df = train.assign(pred=oof.loc[train["source_row"]].to_numpy())
    df["err"] = np.log(df["pred"] / df["price"])  # > 0: over-predicted
    df["ape"] = np.abs(df["pred"] - df["price"]) / df["price"]
    df["make_model"] = df["make"] + " " + df["model_name"]
    df["age"] = 2024 - df["model_year"].astype(float)

    print("=== share of total squared log error by make_model (top 15), vs share of rows")
    g = df.groupby("make_model").agg(
        n=("err", "size"),
        sq=("err", lambda e: (e**2).sum()),
        mdape=("ape", "median"),
        bias=("err", "mean"),
    )
    g["err_share"] = g["sq"] / g["sq"].sum()
    g["row_share"] = g["n"] / g["n"].sum()
    print(g.sort_values("err_share", ascending=False).head(15).round(3))

    print("\n=== systematic bias: make_model with >=40 rows, |mean log err| largest")
    print(
        g[g["n"] >= 40]
        .reindex(g[g["n"] >= 40]["bias"].abs().sort_values(ascending=False).index)
        .head(10)
        .round(3)
    )

    print("\n=== error vs variant frequency (is the title variant under-used?)")
    vc = df["variant"].map(df["variant"].value_counts())
    bins = pd.cut(vc, [0, 2, 5, 20, 100, np.inf], labels=["1-2", "3-5", "6-20", "21-100", ">100"])
    print(df.groupby(bins, observed=True)["ape"].agg(["size", "median", "mean"]).round(3))

    print("\n=== error vs mileage plausibility")
    kmy = df["mileage"] / df["age"].clip(lower=1)
    kb = pd.cut(kmy, [0, 3000, 8000, 15000, 25000, np.inf])
    print(df.groupby(kb, observed=True)["ape"].agg(["size", "median", "mean"]).round(3))

    print("\n=== error vs round-number mileage (placeholder-ish)")
    rnd = df["mileage"] % 10000 == 0
    print(df.groupby(rnd)["ape"].agg(["size", "median", "mean"]).round(3))

    print("\n=== error vs rare engine/variant combos: engine_capacity missing")
    print(df.groupby(df["engine_capacity"].isna())["ape"].agg(["size", "median"]).round(3))

    cols = ["title", "model_year", "mileage", "engine_capacity", "city", "price", "pred", "err"]
    print("\n=== 40 worst over-predictions")
    print(df.sort_values("err", ascending=False).head(40)[cols].round(2))
    print("\n=== 40 worst under-predictions")
    print(df.sort_values("err").head(40)[cols].round(2))

    print("\n=== title tokens most associated with large errors (tokens in >=60 rows)")
    toks = df["variant"].str.lower().str.split().explode()
    tok_df = pd.DataFrame(
        {"tok": toks, "ape": df["ape"].reindex(toks.index), "err": df["err"].reindex(toks.index)}
    )
    t = tok_df.groupby("tok").agg(n=("ape", "size"), mdape=("ape", "median"), bias=("err", "mean"))
    print(t[t["n"] >= 60].sort_values("mdape", ascending=False).head(20).round(3))


if __name__ == "__main__":
    main()
