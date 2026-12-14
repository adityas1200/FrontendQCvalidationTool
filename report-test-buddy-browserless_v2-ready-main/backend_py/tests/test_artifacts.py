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


# --- ARTIFACT_BACKEND env matrix (boto3.client patched; no network) ---------

import sys  # noqa: E402
import types  # noqa: E402

import pytest  # noqa: E402

from rtb_backend.artifacts import store as store_mod  # noqa: E402

_ARTIFACT_ENV = (
    "ARTIFACT_BACKEND",
    "ARTIFACT_ROOT",
    "ARTIFACT_S3_ENDPOINT",
    "ARTIFACT_S3_BUCKET",
    "ARTIFACT_S3_REGION",
    "ARTIFACT_S3_ACCESS_KEY",
    "ARTIFACT_S3_SECRET_KEY",
    "MINIO_ENDPOINT",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
)


@pytest.fixture
def boto_calls(monkeypatch):
    for name in _ARTIFACT_ENV:
        monkeypatch.delenv(name, raising=False)
    store_mod.set_artifact_store_override(None)
    calls: list[tuple[tuple, dict]] = []

    def _client(*args, **kwargs):
        calls.append((args, kwargs))
        return object()

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=_client))
    return calls


def test_s3_without_keys_uses_default_chain_and_aws_endpoint(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "s3")
    monkeypatch.setenv("ARTIFACT_S3_BUCKET", "my-bucket")
    monkeypatch.setenv("ARTIFACT_S3_REGION", "eu-central-1")
    # MinIO vars must NOT leak into s3 mode.
    monkeypatch.setenv("MINIO_ENDPOINT", "http://127.0.0.1:9000")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "minioadmin")
    monkeypatch.setenv("MINIO_SECRET_KEY", "minioadmin")
    s = store_mod.get_artifact_store()
    assert isinstance(s, MinioArtifactStore)
    assert s.bucket == "my-bucket"
    assert s.endpoint_url is None
    (args, kwargs), = boto_calls
    assert args == ("s3",)
    assert kwargs == {"region_name": "eu-central-1"}
    assert "aws_access_key_id" not in kwargs
    assert "aws_secret_access_key" not in kwargs
    assert "endpoint_url" not in kwargs


def test_s3_with_explicit_keys_and_endpoint_passed_through(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "s3")
    monkeypatch.setenv("ARTIFACT_S3_BUCKET", "b")
    monkeypatch.setenv("ARTIFACT_S3_ENDPOINT", "http://localhost:4566/")
    monkeypatch.setenv("ARTIFACT_S3_ACCESS_KEY", "AK")
    monkeypatch.setenv("ARTIFACT_S3_SECRET_KEY", "SK")
    store_mod.get_artifact_store()
    (_, kwargs), = boto_calls
    assert kwargs == {
        "region_name": "us-east-1",
        "endpoint_url": "http://localhost:4566",
        "aws_access_key_id": "AK",
        "aws_secret_access_key": "SK",
    }


def test_s3_without_bucket_fails_fast(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "s3")
    with pytest.raises(store_mod.ArtifactStoreConfigError, match="ARTIFACT_S3_BUCKET"):
        store_mod.validate_artifact_store_config()
    with pytest.raises(store_mod.ArtifactStoreConfigError):
        store_mod.get_artifact_store()
    assert boto_calls == []


def test_s3_half_keys_fails_fast(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "s3")
    monkeypatch.setenv("ARTIFACT_S3_BUCKET", "b")
    monkeypatch.setenv("ARTIFACT_S3_ACCESS_KEY", "AK")
    with pytest.raises(store_mod.ArtifactStoreConfigError):
        store_mod.validate_artifact_store_config()
    assert boto_calls == []


def test_s3_startup_log_has_no_credentials(monkeypatch, boto_calls, caplog):
    monkeypatch.setenv("ARTIFACT_BACKEND", "s3")
    monkeypatch.setenv("ARTIFACT_S3_BUCKET", "log-bucket")
    monkeypatch.setenv("ARTIFACT_S3_REGION", "eu-west-1")
    monkeypatch.setenv("ARTIFACT_S3_ACCESS_KEY", "AKIA-SHOULD-NOT-LOG")
    monkeypatch.setenv("ARTIFACT_S3_SECRET_KEY", "SECRET-SHOULD-NOT-LOG")
    with caplog.at_level("INFO", logger="rtb.artifacts"):
        store_mod.validate_artifact_store_config()
    text = caplog.text
    assert "backend=s3" in text and "log-bucket" in text and "eu-west-1" in text
    assert "SHOULD-NOT-LOG" not in text


def test_minio_defaults_unchanged(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "minio")
    s = store_mod.get_artifact_store()
    assert s.bucket == "rtb-artifacts"
    (_, kwargs), = boto_calls
    assert kwargs == {
        "region_name": "us-east-1",
        "endpoint_url": "http://127.0.0.1:9000",
        "aws_access_key_id": "minioadmin",
        "aws_secret_access_key": "minioadmin",
    }
    store_mod.validate_artifact_store_config()  # no bucket required for minio


def test_minio_env_fallbacks_unchanged(monkeypatch, boto_calls):
    monkeypatch.setenv("ARTIFACT_BACKEND", "minio")
    monkeypatch.setenv("MINIO_ENDPOINT", "http://minio:9000")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "mk")
    monkeypatch.setenv("MINIO_SECRET_KEY", "ms")
    store_mod.get_artifact_store()
    (_, kwargs), = boto_calls
    assert kwargs["endpoint_url"] == "http://minio:9000"
    assert kwargs["aws_access_key_id"] == "mk"
    assert kwargs["aws_secret_access_key"] == "ms"


@pytest.mark.parametrize("backend", [None, "filesystem"])
def test_filesystem_unchanged(monkeypatch, boto_calls, tmp_path: Path, backend):
    if backend:
        monkeypatch.setenv("ARTIFACT_BACKEND", backend)
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    store_mod.validate_artifact_store_config()
    s = store_mod.get_artifact_store()
    assert isinstance(s, FilesystemArtifactStore)
    assert s.root == tmp_path
    assert boto_calls == []
