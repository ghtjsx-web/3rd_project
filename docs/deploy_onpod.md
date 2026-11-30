# Onpod 배포 순서 (조회 전용판)

배포판은 **검색·상세·비교·검수 화면**만 보여 준다. worker(Gemini 추출)가 없으므로 PDF 업로드는 막혀 있고(503 안내), 업로드는 로컬 실행으로 시연한다.

| 구성 | 파일 | 주소 |
| --- | --- | --- |
| 백엔드 | `figindex/backend/Dockerfile.onpod` | `https://figindex-api.onpod.ai` |
| 화면 | `figindex/frontend/Dockerfile` (기본값이 위 백엔드 주소) | `https://figindex-frontend.onpod.ai` |

로컬 개발용 `figindex/backend/Dockerfile`과 `docker-compose.yml`은 바뀌지 않는다.

## 1. 데이터 준비 (팀장 PC, Qdrant 컨테이너가 떠 있는 상태)

저장소 최상위에서:

```powershell
git pull origin main
python scripts\server_to_local.py
```

- Qdrant 서버의 `figindex_elements_v2`(925건)를 `figindex\data\onpod\qdrant_local`로 복사한다. 서버 데이터는 읽기만 한다.
- 끝에 `원본 925 (승인 895) / 로컬 925 (승인 895)`처럼 개수가 같고 `로컬 하이브리드 검색: 통과`가 나와야 한다.
- 마지막 줄에 빌드 명령과 qdrant-client 버전이 나온다. 그 버전을 2단계에 그대로 쓴다(로컬 폴더는 만든 버전으로 읽는 것이 안전하다).
- 다시 만들 때는 `--force`(그 폴더만 지운다). `figindex\data\onpod\`는 git에 올라가지 않는다.

## 2. 백엔드 이미지 빌드

`figindex` 폴더에서:

```powershell
docker build -f backend/Dockerfile.onpod --build-arg QDRANT_CLIENT_VERSION=<1단계가 알려 준 버전> -t figindex-backend-onpod .
```

- 크롭·원문 PDF가 들어가므로 이미지가 1GB 안팎이다. `backend/Dockerfile.onpod.dockerignore`가 `data/qdrant`·`model_cache`·`frontend`·`pipeline`을 뺀다.
- 예전 배포 Dockerfile에 있던 `bge-m3` 다운로드는 넣지 않았다(실제로 쓰지 않음).

## 3. 배포 전 PC에서 확인

```powershell
docker run --rm -p 8001:8000 -e OPENAI_API_KEY=<부트캠프 키> -e ADMIN_PASSWORD=<새 비밀번호> figindex-backend-onpod
```

- `http://localhost:8001/health`: `qdrant_mode`가 `local`, `qdrant_connected: true`, `total_elements` 925
- `http://localhost:8001/api/search?q=넷마블 2026년 영업이익`: 결과가 나옴
- `http://localhost:8001/api/compare/company?company=넷마블&metric=TARGET_PRICE`: 문서별 목표주가가 나옴
- `http://localhost:8001/docs`에서 `POST /api/batches`가 503(조회 전용 안내)

## 4. Onpod에 올리기

- 이미지를 예전 배포와 같은 방식으로 Onpod 백엔드 서비스에 올린다(데이터가 git에 없으므로 Onpod가 저장소에서 직접 빌드하면 데이터가 빠진다 → PC에서 만든 이미지를 올린다).
- 환경변수:
  - `OPENAI_API_KEY`: 검색어 임베딩용. 없으면 검색 순서가 엉망이 된다(가짜 벡터).
  - `ADMIN_PASSWORD`: **기본값 0000을 쓰지 않는다.** 검수 API가 공개 주소에 열린다.
  - `CORS_ORIGINS`: 기본값에 `https://figindex-frontend.onpod.ai`가 들어 있어 따로 안 넣어도 된다.
  - `PORT`: Onpod가 주면 그대로 쓴다.
- 화면은 `figindex/frontend/Dockerfile`로 빌드하면 기본값이 `https://figindex-api.onpod.ai`라 그대로 배포한다.

## 5. 배포 뒤 확인

- `https://figindex-api.onpod.ai/health`의 `total_elements`가 925, `collection_name`이 `figindex_elements_v2`(예전 배포는 118, `figindex_elements`)
- 화면에서 검색 → 카드 이미지 → 상세 → 원문 PDF, 비교(목표주가) 화면
- 검수로 바꾼 내용은 컨테이너 안에만 남아, 다시 배포하면 이미지 기준으로 돌아간다.

## 알려진 한계

- 업로드·재처리는 503(조회 전용).
- 기존 925개는 예전 크롭(규칙 방식)이라 KDI 실효지급준비율 논문 카드 13개에 차트가 빠져 보인다.
- 검색어 임베딩은 OpenAI 호출이라 키 사용량이 생긴다(검색 1번에 1회, 같은 검색어는 캐시).
