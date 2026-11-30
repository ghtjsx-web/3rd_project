"""server_to_local.py 테스트: 서버 대신 로컬 폴더 원본으로 복사·개수 확인·하이브리드 검색 확인이 되는지 본다."""

import json
import sys
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "figindex"))

import server_to_local  # noqa: E402
from shared.schemas import ReviewStatus  # noqa: E402

COLLECTION = "figindex_elements_v2"
DIM = 8


def _make_source(path: Path) -> None:
    client = QdrantClient(path=str(path))
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config={"dense": qmodels.VectorParams(size=DIM, distance=qmodels.Distance.COSINE)},
        sparse_vectors_config={"sparse": qmodels.SparseVectorParams()},
    )
    statuses = [ReviewStatus.APPROVED, ReviewStatus.APPROVED, ReviewStatus.PENDING_REVIEW]
    points = []
    for i, status in enumerate(statuses):
        dense = [0.0] * DIM
        dense[i] = 1.0
        points.append(qmodels.PointStruct(
            id=i + 1,
            vector={"dense": dense, "sparse": qmodels.SparseVector(indices=[i, 10 + i], values=[1.0, 0.5])},
            payload={"element_id": f"fig-test{i}", "review_status": status.value},
        ))
    client.upsert(collection_name=COLLECTION, points=points)
    client.close()


def _patch_server(monkeypatch, source_path: Path) -> None:
    real_client = QdrantClient

    def fake_client(*args, url=None, path=None, **kwargs):
        if url is not None:
            return real_client(path=str(source_path))
        return real_client(path=path)

    monkeypatch.setattr(server_to_local, "QdrantClient", fake_client)


def test_export_copies_points_and_writes_info(tmp_path, monkeypatch):
    source_path = tmp_path / "server"
    _make_source(source_path)
    _patch_server(monkeypatch, source_path)
    target_path = tmp_path / "onpod" / "qdrant_local"

    code = server_to_local.run_export("http://fake:6333", COLLECTION, target_path, force=False, batch_size=2)

    assert code == 0
    info = json.loads((tmp_path / "onpod" / "export_info.json").read_text(encoding="utf-8"))
    assert info["points_count"] == 3
    assert info["approved_count"] == 2
    copied = QdrantClient(path=str(target_path))
    try:
        assert copied.count(COLLECTION, exact=True).count == 3
    finally:
        copied.close()


def test_export_stops_when_target_exists_without_force(tmp_path, monkeypatch):
    source_path = tmp_path / "server"
    _make_source(source_path)
    _patch_server(monkeypatch, source_path)
    target_path = tmp_path / "onpod" / "qdrant_local"
    target_path.mkdir(parents=True)
    (target_path / "keep.txt").write_text("x", encoding="utf-8")

    assert server_to_local.run_export("http://fake:6333", COLLECTION, target_path, force=False, batch_size=2) == 1
    assert (target_path / "keep.txt").exists()

    assert server_to_local.run_export("http://fake:6333", COLLECTION, target_path, force=True, batch_size=2) == 0
    assert not (target_path / "keep.txt").exists()
