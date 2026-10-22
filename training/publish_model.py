"""Publish a trained model to S3 and (optionally) promote it by moving the pointer.

P="uv run --group api python training/publish_model.py --bucket B"
$P --version v1.0.0            # upload only
$P --version v1.0.0 --promote  # upload + serve it
$P --version v0.9.0 --pointer-only  # roll back to an already-published version

Credentials come from the usual AWS environment/profile (the *publisher* IAM user, never the
read-only user the API runs with). Versions are immutable: re-publishing an existing version is
refused. The pointer is written last, so a half-finished upload can never be served.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SIDE_FILES = ("metrics.json", "model_card.md", "model.sha256")


def publish(
    s3,
    bucket: str,
    version: str,
    source_dir: Path,
    prefix: str = "models/",
    make_live: bool = False,
    force: bool = False,
) -> dict:
    """Upload the model (+ side files) under `<prefix><version>/`; return the pointer dict."""
    prefix = prefix if prefix.endswith("/") else prefix + "/"
    model = source_dir / "model.json.gz"
    if not model.exists():
        raise FileNotFoundError(model)
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    key = f"{prefix}{version}/model.json.gz"

    if not force:
        existing = s3.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}{version}/", MaxKeys=1)
        if existing.get("KeyCount", 0):
            raise FileExistsError(
                f"s3://{bucket}/{prefix}{version}/ already exists; versions are immutable "
                "(use a new version, or --force if you really mean it)"
            )

    extra = {"ServerSideEncryption": "AES256"}
    s3.upload_file(str(model), bucket, key, ExtraArgs=extra | {"ContentType": "application/gzip"})
    for name in SIDE_FILES:
        path = source_dir / name
        if path.exists():
            s3.upload_file(str(path), bucket, f"{prefix}{version}/{name}", ExtraArgs=extra)

    pointer = {
        "version": version,
        "path": key,
        "sha256": digest,
        "published_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if make_live:
        write_pointer(s3, bucket, prefix, pointer)
    return pointer


def promote(s3, bucket: str, version: str, prefix: str = "models/") -> dict:
    """Point `latest.json` at an already-published version (rollback / delayed promotion)."""
    prefix = prefix if prefix.endswith("/") else prefix + "/"
    key = f"{prefix}{version}/model.json.gz"
    try:
        s3.head_object(Bucket=bucket, Key=key)
    except Exception as exc:  # noqa: BLE001
        raise FileNotFoundError(f"s3://{bucket}/{key} does not exist") from exc
    digest = hashlib.sha256()
    for chunk in s3.get_object(Bucket=bucket, Key=key)["Body"].iter_chunks(1 << 20):
        digest.update(chunk)  # hashed from S3 itself, so the pointer always matches the bytes
    pointer = {
        "version": version,
        "path": key,
        "sha256": digest.hexdigest(),
        "published_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    write_pointer(s3, bucket, prefix, pointer)
    return pointer


def write_pointer(s3, bucket: str, prefix: str, pointer: dict) -> None:
    s3.put_object(
        Bucket=bucket,
        Key=f"{prefix}latest.json",
        Body=json.dumps(pointer, indent=2).encode(),
        ContentType="application/json",
        CacheControl="no-cache",
        ServerSideEncryption="AES256",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--version", required=True)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--prefix", default="models/")
    parser.add_argument("--source", type=Path, help="default: artifacts/models/<version>")
    parser.add_argument("--promote", action="store_true", help="make this the serving model")
    parser.add_argument("--force", action="store_true", help="overwrite an existing version")
    parser.add_argument(
        "--pointer-only",
        action="store_true",
        help="no upload: make an already-published version the serving one (rollback)",
    )
    args = parser.parse_args()

    import boto3

    s3 = boto3.client("s3")
    if args.pointer_only:
        pointer = promote(s3, args.bucket, args.version, args.prefix)
        print(
            f"POINTER MOVED: now serving {pointer['version']} (sha256={pointer['sha256'][:16]}...)"
        )
        print("Run POST /admin/reload-model (or restart the service) to apply it now.")
        return
    pointer = publish(
        s3,
        args.bucket,
        args.version,
        args.source or REPO / "artifacts" / "models" / args.version,
        args.prefix,
        args.promote,
        args.force,
    )
    state = "PROMOTED (now served)" if args.promote else "uploaded, NOT promoted"
    print(f"{state}: s3://{args.bucket}/{pointer['path']}  sha256={pointer['sha256'][:16]}...")


if __name__ == "__main__":
    main()
