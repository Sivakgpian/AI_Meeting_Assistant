"""S3-compatible storage (SeaweedFS, MinIO, AWS S3) via boto3."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, BinaryIO

import anyio
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from meetmind.storage.base import StoredObject

MULTIPART_PART_SIZE = 8 * 1024 * 1024  # S3 minimum is 5 MiB


class S3Storage:
    def __init__(
        self,
        *,
        endpoint_url: str | None,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str,
        public_endpoint_url: str | None = None,
    ) -> None:
        self.bucket = bucket
        cfg = Config(
            s3={"addressing_style": "path"},
            signature_version="s3v4",
            retries={"max_attempts": 5},
        )
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=cfg,
        )
        # Presigned URLs must be signed for the host the browser will use.
        self._presign_client = (
            boto3.client(
                "s3",
                endpoint_url=public_endpoint_url,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name=region,
                config=cfg,
            )
            if public_endpoint_url and public_endpoint_url != endpoint_url
            else self._client
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self.bucket)

    # --- writes ---------------------------------------------------------------------------

    def put_bytes(self, key: str, data: bytes, *, content_type: str | None = None) -> StoredObject:
        extra = {"ContentType": content_type} if content_type else {}
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, **extra)
        return StoredObject(key, len(data), hashlib.sha256(data).hexdigest(), content_type)

    def put_file(self, key: str, path: Path, *, content_type: str | None = None) -> StoredObject:
        extra: dict[str, Any] = {"ContentType": content_type} if content_type else {}
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
                size += len(chunk)
        self._client.upload_file(str(path), self.bucket, key, ExtraArgs=extra or None)
        return StoredObject(key, size, digest.hexdigest(), content_type)

    async def put_stream(
        self, key: str, chunks: AsyncIterator[bytes], *, content_type: str | None = None
    ) -> StoredObject:
        extra = {"ContentType": content_type} if content_type else {}
        client = self._client
        upload = await anyio.to_thread.run_sync(
            lambda: client.create_multipart_upload(Bucket=self.bucket, Key=key, **extra)
        )
        upload_id = upload["UploadId"]
        parts: list[dict[str, Any]] = []
        digest = hashlib.sha256()
        size = 0
        buffer = bytearray()
        part_number = 1

        def _upload_part(number: int, body: bytes) -> dict[str, Any]:
            res = client.upload_part(
                Bucket=self.bucket, Key=key, UploadId=upload_id, PartNumber=number, Body=body
            )
            return {"ETag": res["ETag"], "PartNumber": number}

        try:
            async for chunk in chunks:
                digest.update(chunk)
                size += len(chunk)
                buffer.extend(chunk)
                while len(buffer) >= MULTIPART_PART_SIZE:
                    body = bytes(buffer[:MULTIPART_PART_SIZE])
                    del buffer[:MULTIPART_PART_SIZE]
                    parts.append(await anyio.to_thread.run_sync(_upload_part, part_number, body))
                    part_number += 1
            if buffer or not parts:
                parts.append(
                    await anyio.to_thread.run_sync(_upload_part, part_number, bytes(buffer))
                )
            await anyio.to_thread.run_sync(
                lambda: client.complete_multipart_upload(
                    Bucket=self.bucket,
                    Key=key,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},
                )
            )
        except BaseException:
            await anyio.to_thread.run_sync(
                lambda: client.abort_multipart_upload(
                    Bucket=self.bucket, Key=key, UploadId=upload_id
                )
            )
            raise
        return StoredObject(key, size, digest.hexdigest(), content_type)

    # --- reads ----------------------------------------------------------------------------

    def get_bytes(self, key: str) -> bytes:
        return self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def download_to(self, key: str, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._client.download_file(self.bucket, key, str(path))
        return path

    def open_read(self, key: str) -> BinaryIO:
        return self._client.get_object(Bucket=self.bucket, Key=key)["Body"]  # type: ignore[no-any-return]

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
        yield from body.iter_chunks(chunk_size)

    def iter_range(
        self, key: str, start: int, end: int, chunk_size: int = 256 * 1024
    ) -> Iterator[bytes]:
        body = self._client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")[
            "Body"
        ]
        yield from body.iter_chunks(chunk_size)

    def size(self, key: str) -> int:
        return int(self._client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def delete_prefix(self, prefix: str) -> int:
        deleted = 0
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if keys:
                self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": keys})
                deleted += len(keys)
        return deleted

    def presigned_get_url(self, key: str, *, expires_s: int, filename: str | None = None) -> str:
        params: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'inline; filename="{filename}"'
        return self._presign_client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires_s
        )
