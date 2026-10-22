"""Freeze the title-token vocabulary used by feature set v2.

Built from the train pool only (never the golden set) and committed, so training and
inference always agree on the token list.

uv run python training/make_title_vocab.py [--min-count 150]
"""

from __future__ import annotations

import argparse
import json

from carprice.features import TITLE_VOCAB_PATH, tokenize_variant
from common import load_train_pool


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-count", type=int, default=150)
    args = parser.parse_args()

    train = load_train_pool()
    doc_freq: dict[str, int] = {}
    for variant in train["variant"].fillna(""):
        for token in set(tokenize_variant(variant)):
            doc_freq[token] = doc_freq.get(token, 0) + 1
    vocab = sorted(t for t, n in doc_freq.items() if n >= args.min_count)
    TITLE_VOCAB_PATH.parent.mkdir(parents=True, exist_ok=True)
    TITLE_VOCAB_PATH.write_text(json.dumps(vocab, indent=1))
    print(f"{len(vocab)} tokens (>= {args.min_count} listings) -> {TITLE_VOCAB_PATH}")
    print(vocab)


if __name__ == "__main__":
    main()
