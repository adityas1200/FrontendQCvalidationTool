"""Slice 4: artifact store (filesystem + fake MinIO) + S3 policy constants."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from rtb_backend.artifacts.store import (
    S3_BUCKET_REQUIREMENTS,
    FakeArtifactStore,
    FilesystemArtifactStore,
    MinioArtifactStore,
    artifact_key,
)


def test_s3_bucket_requirements_documented():
    assert "private" in S3_BUCKET_REQUIREMENTS
    assert "block_public_access" in S3_BUCKET_REQUIREMENTS
    assert "sse_encryption" in S3_BUCKET_REQUIREMENTS
    assert "presigned_get_only" in S3_BUCKET_REQUIREMENTS


def test_artifact_key_layout():
    run_id, sid, aid = uuid4(), uuid4(), uuid4()
    key = artifact_key(run_id=run_id, scenario_id=sid, artifact_id=aid, ext="png")
    assert key == f"runs/{run_id}/scenarios/{sid}/{aid}.png"


def test_filesystem_put_get(tmp_path: Path):
    store = FilesystemArtifactStore(root=tmp_path)
    aid = uuid4()
    key = artifact_key(
        run_id=uuid4(), scenario_id=uuid4(), artifact_id=aid, ext="png"
    )
    assert store.put_bytes(key, b"\x89PNG", content_type="image/png") == key
    assert store.get_bytes(key) == b"\x89PNG"
    url = store.presigned_get_url(key, ttl_seconds=60)
    assert str(aid) in url or "file://" in url


def test_fake_store_and_minio_with_fake_client():
    fake = FakeArtifactStore()
    key = "runs/a/scenarios/b/c.png"
    fake.put_bytes(key, b"img", content_type="image/png")
    assert fake.get_bytes(key) == b"img"
    assert "sig=fake" in fake.presigned_get_url(key)

    class _Client:
        def __init__(self) -> None:
            self.objs: dict[str, bytes] = {}

        def put_object(self, Bucket, Key, Body, ContentType):
            self.objs[Key] = Body

        def get_object(self, Bucket, Key):
            class Body:
                def __init__(self, data: bytes) -> None:
                    self._d = data

                def read(self) -> bytes:
                    return self._d

            return {"Body": Body(self.objs[Key])}

        def generate_presigned_url(self, _op, Params, ExpiresIn):
            return f"https://minio.test/{Params['Key']}?e={ExpiresIn}"

    client = _Client()
    store = MinioArtifactStore(
        endpoint_url="http://127.0.0.1:9000",
        bucket="rtb-artifacts",
        access_key="x",
        secret_key="y",
        client=client,
    )
    assert store.put_bytes(key, b"x", content_type="image/png") == key
    assert store.get_bytes(key) == b"x"
    assert store.presigned_get_url(key, ttl_seconds=120).endswith("e=120")
