"""Screenshot / artifact object store (filesystem local, MinIO optional, S3 prod).

S3 bucket requirements (prod — Mayank):
  - Bucket must be **private** (no public ACLs / public policy)
  - **Block Public Access** ON (all four settings)
  - **SSE** encryption enabled (SSE-S3 or SSE-KMS)
  - UI access via **presigned GET only** (short TTL); worker uses IAM role / local keys
  - Key layout: runs/{run_id}/scenarios/{scenario_id}/{artifact_id}.{png|json}
  - Ephemeral job code (K7): ``job-code/{id}.js`` — same bucket / **24h lifecycle**;
    API and worker must use ArtifactStore (local disk is not shared on ECS).
    Deleted on job end; lifecycle is backup.

Open item (not this batch): old **Supabase Storage** screenshots are **NOT migrated**.
  Browser never receives presigned URLs (K6) — stream via ``GET /test-results/{id}/screenshot``.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Protocol
from urllib.parse import quote
from uuid import UUID

S3_BUCKET_REQUIREMENTS = (
    "private",
    "block_public_access",
    "sse_encryption",
    "presigned_get_only",
)

_log = logging.getLogger("rtb.artifacts")

_SAFE = re.compile(r"^[a-zA-Z0-9._-]+$")


def artifact_key(
    *,
    run_id: UUID | str,
    scenario_id: UUID | str,
    artifact_id: UUID | str,
    ext: str = "png",
) -> str:
    e = (ext or "png").lstrip(".").lower()
    if e not in {"png", "json", "jpg", "jpeg", "webp"}:
        raise ValueError("invalid_artifact_ext")
    for part in (str(run_id), str(scenario_id), str(artifact_id)):
        if ".." in part or "/" in part or "\\" in part:
            raise ValueError("invalid_artifact_key_part")
        if not (
            re.match(r"^[a-fA-F0-9-]{36}$", part)
            or _SAFE.match(part)
        ):
            raise ValueError("invalid_artifact_key_part")
    return f"runs/{run_id}/scenarios/{scenario_id}/{artifact_id}.{e}"


class ArtifactStore(Protocol):
    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        """Store object; return storage key (never a public URL)."""

    def get_bytes(self, key: str) -> bytes:
        ...

    def delete_bytes(self, key: str) -> None:
        ...

    def exists(self, key: str) -> bool:
        ...

    def presigned_get_url(self, key: str, *, ttl_seconds: int = 300) -> str:
        """Internal helper only — K6 does not hand this to browsers."""


class FilesystemArtifactStore:
    """Local dev: files under backend_py/.data/artifacts/ (or ARTIFACT_ROOT)."""

    def __init__(self, root: Path | None = None) -> None:
        if root is not None:
            self.root = root
        else:
            env = (os.environ.get("ARTIFACT_ROOT") or "").strip()
            if env:
                self.root = Path(env)
            else:
                # OneDrive/deep repo paths blow past Windows MAX_PATH (~260) once
                # runs/{uuid}/scenarios/{uuid}/{uuid}.png is appended (WinError 206).
                local_app = (os.environ.get("LOCALAPPDATA") or "").strip()
                if os.name == "nt" and local_app:
                    self.root = Path(local_app) / "rtb-artifacts"
                else:
                    self.root = (
                        Path(__file__).resolve().parents[3] / ".data" / "artifacts"
                    )
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if ".." in key or key.startswith(("/", "\\")):
            raise ValueError("invalid_artifact_key")
        path = (self.root / key).resolve()
        if not str(path).startswith(str(self.root.resolve())):
            raise ValueError("invalid_artifact_key")
        return path

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        # content_type recorded only via sidecar for local (optional)
        path.with_suffix(path.suffix + ".ct").write_text(content_type, encoding="utf-8")
        return key

    def get_bytes(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete_bytes(self, key: str) -> None:
        path = self._path(key)
        path.unlink(missing_ok=True)
        path.with_suffix(path.suffix + ".ct").unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def presigned_get_url(self, key: str, *, ttl_seconds: int = 300) -> str:
        _ = ttl_seconds
        path = self._path(key)
        return f"file://{quote(path.as_posix())}"


class MinioArtifactStore:
    """MinIO / S3-compatible store. Uses boto3 when configured; inject fake in pytest."""

    def __init__(
        self,
        *,
        endpoint_url: str | None,
        bucket: str,
        access_key: str | None,
        secret_key: str | None,
        region: str = "us-east-1",
        client: object | None = None,
    ) -> None:
        # None endpoint → boto3 resolves the real AWS regional endpoint.
        # None keys → boto3 default credential chain (ECS task role on AWS).
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else None
        self.bucket = bucket
        self.region = region
        if client is not None:
            self._client = client
        else:
            import boto3  # type: ignore

            kwargs: dict[str, str] = {"region_name": region}
            if self.endpoint_url:
                kwargs["endpoint_url"] = self.endpoint_url
            if access_key and secret_key:
                kwargs["aws_access_key_id"] = access_key
                kwargs["aws_secret_access_key"] = secret_key
            self._client = boto3.client("s3", **kwargs)

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        self._client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        resp = self._client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def delete_bytes(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def presigned_get_url(self, key: str, *, ttl_seconds: int = 300) -> str:
        return self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=max(30, min(ttl_seconds, 3600)),
        )


class FakeArtifactStore:
    """In-memory store for pytest — zero outbound calls."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_bytes(self, key: str, data: bytes, *, content_type: str) -> str:
        self.objects[key] = (data, content_type)
        return key

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key][0]

    def delete_bytes(self, key: str) -> None:
        self.objects.pop(key, None)

    def exists(self, key: str) -> bool:
        return key in self.objects

    def presigned_get_url(self, key: str, *, ttl_seconds: int = 300) -> str:
        return f"https://artifacts.test.invalid/{quote(key)}?ttl={ttl_seconds}&sig=fake"


_STORE_OVERRIDE: ArtifactStore | None = None


def set_artifact_store_override(store: ArtifactStore | None) -> None:
    global _STORE_OVERRIDE
    _STORE_OVERRIDE = store


class ArtifactStoreConfigError(RuntimeError):
    """Raised at startup when the artifact store env is incomplete."""


def _env(name: str) -> str | None:
    v = (os.environ.get(name) or "").strip()
    return v or None


def _artifact_backend() -> str:
    return (os.environ.get("ARTIFACT_BACKEND") or "filesystem").strip().lower()


def _s3_settings() -> dict[str, str | None]:
    """ARTIFACT_BACKEND=s3 settings. No MinIO / localhost / minioadmin fallbacks."""
    bucket = _env("ARTIFACT_S3_BUCKET")
    if not bucket:
        raise ArtifactStoreConfigError(
            "ARTIFACT_S3_BUCKET is required when ARTIFACT_BACKEND=s3"
        )
    access_key = _env("ARTIFACT_S3_ACCESS_KEY")
    secret_key = _env("ARTIFACT_S3_SECRET_KEY")
    if bool(access_key) != bool(secret_key):
        raise ArtifactStoreConfigError(
            "ARTIFACT_S3_ACCESS_KEY and ARTIFACT_S3_SECRET_KEY must be set together "
            "(or both unset to use the default AWS credential chain / ECS task role)"
        )
    return {
        "endpoint_url": _env("ARTIFACT_S3_ENDPOINT"),
        "bucket": bucket,
        "access_key": access_key,
        "secret_key": secret_key,
        "region": _env("ARTIFACT_S3_REGION") or "us-east-1",
    }


def validate_artifact_store_config() -> None:
    """Fail fast on bad artifact env; log backend/bucket/region only (never creds)."""
    backend = _artifact_backend()
    if backend == "s3":
        s = _s3_settings()
        _log.info(
            "artifact_store backend=s3 bucket=%s region=%s", s["bucket"], s["region"]
        )
    elif backend == "minio":
        _log.info(
            "artifact_store backend=minio bucket=%s region=%s",
            os.environ.get("ARTIFACT_S3_BUCKET") or "rtb-artifacts",
            os.environ.get("ARTIFACT_S3_REGION") or "us-east-1",
        )
    else:
        _log.info("artifact_store backend=filesystem")


def get_artifact_store() -> ArtifactStore:
    if _STORE_OVERRIDE is not None:
        return _STORE_OVERRIDE
    backend = _artifact_backend()
    if backend == "s3":
        return MinioArtifactStore(**_s3_settings())  # type: ignore[arg-type]
    if backend == "minio":
        return MinioArtifactStore(
            endpoint_url=os.environ.get("ARTIFACT_S3_ENDPOINT")
            or os.environ.get("MINIO_ENDPOINT")
            or "http://127.0.0.1:9000",
            bucket=os.environ.get("ARTIFACT_S3_BUCKET") or "rtb-artifacts",
            access_key=os.environ.get("ARTIFACT_S3_ACCESS_KEY")
            or os.environ.get("MINIO_ACCESS_KEY")
            or "minioadmin",
            secret_key=os.environ.get("ARTIFACT_S3_SECRET_KEY")
            or os.environ.get("MINIO_SECRET_KEY")
            or "minioadmin",
            region=os.environ.get("ARTIFACT_S3_REGION") or "us-east-1",
        )
    return FilesystemArtifactStore()
