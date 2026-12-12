from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from meetmind.core.settings import get_settings
from meetmind.storage.base import Storage
from meetmind.storage.local import LocalStorage
from meetmind.storage.s3 import S3Storage


@lru_cache(maxsize=1)
def get_storage() -> Storage:
    settings = get_settings()
    if settings.storage_backend == "local":
        return LocalStorage(Path(settings.local_storage_root))
    s3 = S3Storage(
        endpoint_url=settings.s3_endpoint_url,
        bucket=settings.s3_bucket,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        region=settings.s3_region,
        public_endpoint_url=settings.s3_public_endpoint_url,
    )
    s3.ensure_bucket()
    return s3


def meeting_prefix(org_id: str, meeting_id: str) -> str:
    return f"orgs/{org_id}/meetings/{meeting_id}"
