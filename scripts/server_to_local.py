"""
Qdrant 서버(팀장 PC docker)의 컬렉션을 Onpod 배포용 로컬 임베디드 폴더로 복사하는 스크립트.

`local_to_server.py`의 반대 방향이다. Onpod 백엔드 이미지(`figindex/backend/Dockerfile.onpod`)는
Qdrant 서버 없이 `QDRANT_MODE=local`로 뜨기 때문에, 서버에 있는 데이터를 로컬 폴더 형식으로 옮겨 이미지에 넣는다.

특징:
  - 원본 서버 컬렉션은 읽기만 한다(수정·삭제 없음).
  - 대상 폴더가 이미 있으면 --force가 있을 때만 그 폴더를 지우고 다시 만든다.
  - 복사 뒤 전체 point 수와 승인(APPROVED) 수를 원본과 비교하고, 로컬 폴더에서 하이브리드 검색(dense+sparse RRF)이 되는지 확인한다.
  - 같은 폴더에 `export_info.json`(컬렉션·개수·qdrant-client 버전)을 남긴다. 이미지 빌드 때 같은 qdrant-client 버전을 쓰도록 안내한다.

사용 예 (저장소 최상위에서, Qdrant 컨테이너가 떠 있는 상태):
  python scripts/server_to_local.py
  python scripts/server_to_local.py --force
  python scripts/server_to_local.py --url http://localhost:6333 --collection figindex_elements_v2
"""

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "figindex"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from shared.schemas import ReviewStatus  # noqa: E402
from local_to_server import extract_vector_configs, migrate_via_scroll_upsert  # noqa: E402

load_dotenv()

DEFAULT_LOCAL_PATH = ROOT / "figindex" / "data" / "onpod" / "qdrant_local"
EXPORT_INFO_NAME = "export_info.json"


def qdrant_client_version() -> str:
    try:
        from importlib.metadata import version
        return version("qdrant-client")
    except Exception:
        return "unknown"


def count_points(client: QdrantClient, collection: str, review_status: Optional[ReviewStatus] = None) -> int:
    count_filter = None
    if review_status is not None:
        count_filter = qmodels.Filter(must=[
            qmodels.FieldCondition(key="review_status", match=qmodels.MatchValue(value=review_status.value))
        ])
    return client.count(collection_name=collection, count_filter=count_filter, exact=True).count


def check_hybrid_query(client: QdrantClient, collection: str) -> bool:
    """첫 point의 벡터로 백엔드와 같은 방식(dense·sparse prefetch + RRF)의 검색을 해서 자기 자신이 나오는지 본다."""
    records, _ = client.scroll(collection_name=collection, limit=1, with_payload=False, with_vectors=True)
    if not records:
        print("[Check] point가 없어 검색 확인을 건너뜁니다.")
        return False
    rec = records[0]
    vectors: Any = rec.vector
    if not isinstance(vectors, dict) or "dense" not in vectors:
        print("[Check] 이름 붙은 dense 벡터가 없어 검색 확인을 건너뜁니다.")
        return False
    prefetch = [qmodels.Prefetch(query=vectors["dense"], using="dense", limit=20)]
    if "sparse" in vectors and vectors["sparse"] is not None:
        sparse = vectors["sparse"]
        prefetch.append(qmodels.Prefetch(
            query=qmodels.SparseVector(indices=list(sparse.indices), values=list(sparse.values)),
            using="sparse", limit=20,
        ))
    result = client.query_points(
        collection_name=collection,
        prefetch=prefetch,
        query=qmodels.FusionQuery(fusion=qmodels.Fusion.RRF),
        limit=5,
        with_payload=False,
    )
    top_ids = [p.id for p in result.points]
    ok = rec.id in top_ids
    print(f"[Check] 로컬 하이브리드 검색: {'통과' if ok else '실패'} (prefetch {len(prefetch)}개, 상위 {len(top_ids)}개)")
    return ok


def run_export(qdrant_url: str, collection: str, local_path: Path, force: bool, batch_size: int) -> int:
    print("=" * 68)
    print(" FigIndex Qdrant Server -> Local(Onpod 배포용) 복사")
    print(f" - 원본 (Server): {qdrant_url} [{collection}]")
    print(f" - 대상 (Local):  {local_path}")
    print(f" - 덮어쓰기(--force): {force}")
    print("=" * 68)

    if local_path.exists() and any(local_path.iterdir()):
        if not force:
            print(f"[Stop] 대상 폴더가 이미 있습니다: {local_path}")
            print("[Stop] 다시 만들려면 --force를 붙이십시오(이 폴더만 지웁니다).")
            return 1
        print(f"[Target] --force: 기존 폴더를 지우고 다시 만듭니다: {local_path}")
        shutil.rmtree(local_path)
    local_path.mkdir(parents=True, exist_ok=True)

    source: Optional[QdrantClient] = None
    target: Optional[QdrantClient] = None
    try:
        source = QdrantClient(url=qdrant_url, timeout=60.0)
        source_cols = [c.name for c in source.get_collections().collections]
        if collection not in source_cols:
            print(f"[Error] 서버에 컬렉션 '{collection}'이 없습니다. 있는 컬렉션: {source_cols}")
            return 1

        source_info = source.get_collection(collection)
        source_count = count_points(source, collection)
        source_approved = count_points(source, collection, ReviewStatus.APPROVED)
        vectors_config, sparse_vectors_config = extract_vector_configs(source_info)
        print(f"[Source] {source_count} points (승인 {source_approved}) | dense={list(vectors_config)} | sparse={list(sparse_vectors_config)}")

        target = QdrantClient(path=str(local_path))
        migrate_via_scroll_upsert(
            source_client=source,
            target_client=target,
            source_collection=collection,
            target_collection=collection,
            vectors_config=vectors_config,
            sparse_vectors_config=sparse_vectors_config,
            force=False,
            batch_size=batch_size,
            source_count=source_count,
        )

        target_count = count_points(target, collection)
        target_approved = count_points(target, collection, ReviewStatus.APPROVED)
        print("\n" + "=" * 68)
        print(f" 원본 {source_count} (승인 {source_approved}) / 로컬 {target_count} (승인 {target_approved})")
        if (source_count, source_approved) != (target_count, target_approved):
            print("[FAIL] 개수가 다릅니다.")
            return 1
        if not check_hybrid_query(target, collection):
            print("[FAIL] 로컬 폴더에서 하이브리드 검색이 되지 않습니다.")
            return 1

        client_version = qdrant_client_version()
        info = {
            "collection": collection,
            "points_count": target_count,
            "approved_count": target_approved,
            "source_url": qdrant_url,
            "qdrant_client_version": client_version,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        (local_path.parent / EXPORT_INFO_NAME).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[SUCCESS] 복사 완료. 기록: {local_path.parent / EXPORT_INFO_NAME}")
        print("\n다음 단계 (figindex 폴더에서, qdrant-client 버전을 맞춰 빌드):")
        print(f"  docker build -f backend/Dockerfile.onpod --build-arg QDRANT_CLIENT_VERSION={client_version} -t figindex-backend-onpod .")
        print("=" * 68)
        return 0
    except Exception as e:
        print(f"[Error] 복사 중 오류: {e}")
        return 1
    finally:
        for client in (target, source):
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Qdrant 서버 컬렉션을 Onpod 배포용 로컬 폴더로 복사")
    # .env의 QDRANT_URL은 컨테이너 안 주소(http://qdrant:6333)라 PC에서 바로 돌릴 때는 맞지 않는다
    parser.add_argument("--url", default="http://localhost:6333",
                        help="원본 Qdrant 서버 주소 (기본: http://localhost:6333, 컨테이너 안에서 돌리면 http://qdrant:6333)")
    parser.add_argument("--collection", default="figindex_elements_v2", help="복사할 컬렉션 (기본: figindex_elements_v2)")
    parser.add_argument("--local-path", default=str(DEFAULT_LOCAL_PATH),
                        help="대상 로컬 폴더 (기본: figindex/data/onpod/qdrant_local)")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--force", action="store_true", help="대상 폴더가 있으면 지우고 다시 만든다")
    args = parser.parse_args()
    sys.exit(run_export(args.url, args.collection, Path(args.local_path), args.force, args.batch_size))


if __name__ == "__main__":
    main()
