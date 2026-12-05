# 신규상장_딥테크

미국 신규 상장(IPO) 기업 중 딥테크 분야만 주 단위로 모아 보여 주는 정적 페이지입니다. 2026-01-01부터 누적합니다.

- 저장소: GitHub `coolpt115-lab/ipo-deeptech` (공개), GitHub Pages로 배포
- 구성
  - `scripts/update.py`: Nasdaq IPO 캘린더 수집 → 기업 소개(Nasdaq, 없으면 Finviz) → SPAC·보통주 아닌 상품 제외 → Gemini로 딥테크 여부·분야·한국어 사업 설명 → `data.json` 생성
  - `data/companies.json`: 기업별 수집·분류 결과 캐시. 이미 분류한 기업은 다시 묻지 않습니다. 분류를 다시 하려면 해당 기업의 `deeptech` 키를 지웁니다
  - `index.html`: `data.json`을 읽어 월 → 주 목록, 누르면 기업·설명 표시. 기업 옆 ☆로 관심 표시 → 「★ 관심」 칩에 모아 보기 (브라우저 localStorage `ipo-deeptech:favorites`에만 저장, 기기 간 동기화 없음)
  - 홈 화면 앱: `icons/`(칩+화살표)와 `manifest.webmanifest`. 아이콘은 시스템 python(Pillow)으로 `python scripts/make_icons.py`
  - `.github/workflows/update.yml`: 토요일 실행. 주 실행은 Google Apps Script 「GitHub 워크플로 예약 실행」 프로젝트의 트리거가 workflow_dispatch로 시작합니다
- 딥테크 분야(영상 파이프라인 `weekly-ipo-video`의 선별 기준과 같음): 반도체, AI 인프라, 양자, 로보틱스, 우주항공, 첨단소재, 에너지 기술, 신약 플랫폼
- 주 구분: 월요일 시작. 두 달에 걸친 주는 목요일이 속한 달로 셉니다
- 로컬 실행: `.venv/Scripts/python scripts/update.py` (분류까지 하려면 환경변수 `GEMINI_API_KEY` 필요, `--no-llm`은 수집만)
- GitHub Secret: `GEMINI_API_KEY`
