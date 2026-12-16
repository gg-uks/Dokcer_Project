# 분석 노트북

| 노트북 | 분석 | 담당 | 필요한 데이터 (`analysis/data/`) |
|---|---|---|---|
| `01_A1_할인패턴예측.ipynb` | A1 할인 패턴과 다음 할인 예측 (규칙성·시즌성·서비스 예측 규칙 정확도) | 한예찬 | `a1_price_history.tsv` + `games_1000.csv` |
| `02_A2_검색관심.ipynb` | A2 할인이 국내 검색 관심을 얼마나 늘리나 (퍼블리셔 수익 관점: 최소 할인율·광고 시점) | 김준영 | `a2_games.tsv`, `a2_price_history.tsv` + 네이버 검색어 트렌드(NAVER API HUB) |
| `03_A3_평론vs유저.ipynb` | A3 평론가 vs 유저 점수 차이, 한글화 수요 | 이고은 | `a3_games.tsv` |
| `04_A4_긍정불만유형.ipynb` | A4 긍정·불만 유형 (서버·버그·가격 불만과 긍정률) | 이고은 | `a4_keywords.tsv` + `games_1000.csv` |
| `05_A5_할인유형진정성.ipynb` | A5 "50% 할인"은 진짜 파격 세일인가 (할인 유형별 실질 구매가) | 한예찬 | A1과 같은 `a1_price_history.tsv` + `games_1000.csv` |
| A6 제작사·플랫폼 전략 (노트북은 담당자 PR로 추가) | A6 제작사·플랫폼별 할인 전략 | 남현식 | `a6_games.tsv`, `a6_price_history.tsv`, `a6_a7_companies.tsv` |
| A7 장르별·회사별 가성비 (노트북은 담당자 PR로 추가) | A7 장르별·회사별 가성비 | 남현식 | `a7_games.tsv`, `a6_a7_companies.tsv` |
| `08_A8_평가와할인.ipynb` | A8 평가 등급별 할인 깊이 (구매자 관점: 좋은 게임도 기다리면 싸지나) | 김준영 | `a8_rating_games.tsv`, `a8_steam_history.tsv` |
| `09_벤치마크_ES_vs_MongoDB.ipynb` | 요구사항 #3 ES vs MongoDB 키워드 추출 비교 (별도 PR, 머지 후 이 폴더에 생김) | 김준영 | MongoDB·ES 직접 조회 (`../benchmark/README.md`) |

노트북은 **가설 → 데이터 → 분석(통계 검정 + 해석) → 인사이트 → 한계** 순서로, 발표에서 위에서 아래로 내려가며 설명할 수 있는 분량이다.
소스 노트북은 출력을 지운 상태로 두고(`analysis/CLAUDE.md`), 실행 결과가 들어 있는 사본은 `executed/`에 둔다(GitHub 웹에서 바로 열람). 이미 실행 결과가 들어 있는 노트북은 데이터 없이도 열어서 볼 수 있다. **다시 실행**할 때만 아래 데이터가 필요하다.
A6·A7의 추출 SQL은 아직 `analysis/scripts/`에 없다. 담당자(남현식)에게 TSV 파일 또는 SQL을 받아 `analysis/data/`에 둔다.

## 준비 (Windows PowerShell 기준)
Python 3.12 권장. 필요한 패키지는 `analysis/requirements.txt`에 모두 있다.
```powershell
cd analysis\notebooks
python -m pip install -r ..\requirements.txt
```
노트북은 `analysis\notebooks`에서 열어야 `../data`, `../game_list` 경로가 맞는다. 다른 곳에서 열면 `GAMENURI_DATA_DIR`, `GAMENURI_RESULT_DIR` 환경 변수로 위치를 알려 준다.
A4는 `analysis/review_types.py`를 불러온다. `ModuleNotFoundError: review_types`가 나오면 `$env:PYTHONPATH = "<저장소>\analysis"`를 지정한 뒤 다시 연다.

## 1) 데이터 만들기 (읽기만 한다)
| TSV | 만드는 방법 |
|---|---|
| `a1_price_history.tsv` (A1·A5) | `scripts/a1_extract.sql` |
| `a2_games.tsv`, `a2_price_history.tsv` | `scripts/a2_games.sql`, `scripts/a2_price_history.sql` |
| `a3_games.tsv` | `scripts/a3_extract.sql` |
| `a4_keywords.tsv` | `scripts/a4_extract_keywords.py` (ES `reviews`에서 키워드 집계만 받는다. 아래 3) 참고) |
| `a8_rating_games.tsv`, `a8_steam_history.tsv` | `scripts/a8_rating_games.sql`, `scripts/a8_steam_history.sql` |
| `a6_*`, `a7_*` | 담당자에게 받는다 |

`gamenuri_app` 계정은 `10.0.1.%`(Backend VM)에서만 접속되고 쓰기 권한도 있어 분석에 쓰지 않는다.
mariadb-re에서 `sudo mariadb`(root 소켓)로 **SELECT만** 실행한다. 실행 전에 쓰기 문장이 없는지 확인한다.
```powershell
# PC (저장소 루트에서): SQL을 VM으로
scp analysis\scripts\a1_extract.sql analysis\scripts\a2_games.sql analysis\scripts\a2_price_history.sql analysis\scripts\a3_extract.sql analysis\scripts\a8_rating_games.sql analysis\scripts\a8_steam_history.sql admina@mariadb-re:~/
```
```bash
# mariadb-re
grep -i -E "insert|update|delete|drop|alter|create|truncate|grant" ~/a1_*.sql ~/a2_*.sql ~/a3_*.sql ~/a8_*.sql     # 출력이 없어야 함
q() { sudo mariadb gamenuri -B --default-character-set=utf8mb4 < ~/$1.sql > ~/$2.tsv; }
q a1_extract a1_price_history
q a2_games a2_games
q a2_price_history a2_price_history
q a3_extract a3_games
q a8_rating_games a8_rating_games
q a8_steam_history a8_steam_history
```
```powershell
# PC: 가져오기 (analysis\data 폴더는 Git이 무시한다)
mkdir analysis\data
scp admina@mariadb-re:~/a1_price_history.tsv admina@mariadb-re:~/a2_games.tsv admina@mariadb-re:~/a2_price_history.tsv admina@mariadb-re:~/a3_games.tsv admina@mariadb-re:~/a8_rating_games.tsv admina@mariadb-re:~/a8_steam_history.tsv analysis\data\
```
`scp`가 여러 파일을 한 번에 못 받으면 한 줄에 하나씩 받는다. 한 분석만 돌릴 때는 필요한 줄만 실행한다.

## 2) A2만: 네이버 키
2026-07-31부터 신규 키는 **NAVER API HUB**(네이버 클라우드)에서만 발급된다. 개발자센터 키와 호출 주소·헤더가 달라 서로 호환되지 않는다.
Application을 등록할 때 **"검색어 트렌드" API를 함께 선택**해야 한다(없으면 401).
키는 코드·노트북에 쓰지 않고 아래 순서로 찾는다.
1. 환경 변수 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`
2. 저장소 루트 `.env`(Git이 무시) 두 줄: `NAVER_CLIENT_ID=...`, `NAVER_CLIENT_SECRET=...`
3. 없으면 호출 셀을 실행할 때 입력창이 한 번 뜬다.

개발자센터 키는 노트북 3-2의 `NAVER_PLATFORM = 'legacy'`로 바꾼다. 응답은 `analysis/data/naver_cache/`에 캐시되어 다시 실행해도 API를 부르지 않는다(캐시가 있으면 키가 필요 없다).
키를 PowerShell에 직접 입력하면 명령 기록에 남으니 `.env`나 입력창을 쓴다.

## 3) A4만: 키워드 추출
ES에 접속되는 VM(예: elk)에서 `a4_extract_keywords.py`를 한 번 실행한다. 표준 라이브러리만 쓰고, 리뷰 원문은 받지 않고 집계(키워드·건수)만 받는다. ES 비밀번호는 실행할 때 입력창으로 넣는다(코드·기록에 남기지 않는다).
자세한 옵션은 스크립트 맨 위 설명에 있다. 만든 `a4_keywords.tsv`는 `analysis\data\`에 둔다.

## 4) 실행
```powershell
cd analysis\notebooks
python -m jupyter lab
```
`Kernel → Restart & Run All` 후 저장한다. 결과 PNG와 `summary.json`은 `analysis/results/<분석>/`에 생긴다.
실행 결과를 `executed/`에 올릴 때는 파일 크기가 1MB 아래인지, 출력에 키·내부 경로가 없는지 확인한다(`executed/README.md`).
