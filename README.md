# 새 SCM (1단계)

협력사 발주 조회·확인용 새 SCM입니다. 기존 SCM(hypt-scm.co.kr)과 함께 돌리며, SAP Business One(HANA)에서는 **읽기만** 합니다.

- 설계서: 「새 SCM 1단계 설계서」(Claude 프로젝트 문서)
- 구성: Python 3.12 · Django 5.2 LTS · PostgreSQL 17 · HTMX · Pico CSS · Docker Compose · Caddy(HTTPS)

## 1단계에 들어 있는 것

| 구분 | 내용 |
| --- | --- |
| 로그인 보안 | 비밀번호 10자 이상 + 영문·숫자·특수문자, 흔한 비밀번호·아이디와 비슷한 비밀번호 금지, 최근 3개 재사용 금지, 180일마다 변경, 첫 로그인 때 강제 변경 |
| 잠금 | 5회 연속 실패 시 30분 잠금 (django-axes). 시스템관리자가 즉시 해제 |
| 기록 | 로그인 성공·실패·잠김·로그아웃 이력, 발주 확인·계정 변경 등 주요 동작 기록. 대시보드에 '지난 로그인 시각·IP, 그 뒤 실패 횟수' 표시 |
| 세션 | 30분 동안 동작이 없으면 로그아웃 |
| 대시보드 | 역할별 카드(외주업체·구매관리자·시스템관리자). 카드를 누르면 걸러진 목록으로 이동 |
| 발주 | 목록(검색·필터·엑셀), 상세, 외주업체 확인, 구매관리자 확인 취소(사유 필수), SAP에서 바뀌면 '재확인 필요' + 바뀐 내용 표시 |
| 도면 | 구매관리자가 발주 상세에서 품목별 도면을 개정 번호와 함께 올림(PDF, DWG, DXF, 이미지, STEP 등, 50MB까지). 그 품목 발주를 받은 외주업체만 내려받음. 새 개정이 올라오면 확인된 미결 발주는 '재확인 필요'. 올리기·내려받기·사용 중지 모두 기록 |
| 작업지시 | 외주업체·구매관리자 목록 조회 |
| 구매분석 | 구매관리자 전용. 업체별 기간 구매금액과 직전(또는 작년) 같은 기간 대비 증감, 업체·품목별 단가변동(변경 전·후 단가, 인상/인하율). 엑셀 내려받기 |
| 관리 | 사용자 관리(임시 비밀번호 발급, 거래처 연결, 잠금 해제, 외주업체 계정 엑셀로 한꺼번에 만들기), 접속 기록, SAP 연동 상태 |
| 데이터 범위 | 외주업체는 연결된 거래처 데이터만 서버에서 꺼냄 (다른 회사 발주 주소를 직접 쳐도 '없음') |

OTP(2단계 인증)는 1단계에서 뺐습니다.

협력사 역할은 **외주업체** 하나입니다. 한 업체가 발주(공급)와 작업지시(생산)를 함께 받는 경우가 많아, 연결된 거래처에 발주가 있으면 발주를, 작업지시가 있으면 작업지시를 보여줍니다.

## 추가 기능 (견적 비교·단가 계약, 업체 평가, 알림, 자동 발주 제안)

| 구분 | 내용 |
| --- | --- |
| 견적 비교 | 업체가 품목별 단가를 넣을 수 있음. 견적문의 상세에 업체별 비교표(품목별 최저가, 최저 대비 %, 납기, 유효기간), 업체 선정과 사유 |
| 단가 계약 (`contracts/`) | 업체·품목별 계약 단가와 기간. 선정한 견적으로 바로 등록, 새 계약이면 앞 계약 자동 종료, 계약 단가와 다른 발주 찾기. 외주업체는 자기 계약만 조회 |
| 업체 평가 (`evaluation/`) | 납기 준수율(ERP 입고일 기준) 50 + 불량률(구매 반품 ÷ 입고) 30 + 단가 인상률(단가변동과 같은 계산) 20 → 점수, A~D 등급, 업체별 상세, 엑셀 |
| 자동 발주 제안 (`/mrp/auto/`) | 구매 품목의 최근 사용량(OINM), 재고, 미입고, 최소 재고, 리드타임, MOQ로 발주점 아래 품목을 업체별 구매요청 초안으로. 매일 아침 하나씩 자동 생성 |
| 승인 | 구매 승인권자가 있으면 구매 MRP·자동 발주 제안은 승인 요청 → 승인/반려 → 발주 입력 완료 |
| 알림 (`notify/alerts.py`) | 발주 변경(업체), 발주 거부·견적 회신(구매), 승인 요청·결과, 매일 납기 임박·지연(업체)과 구매 요약. 메일 + 카카오 알림톡(대행사 계약 후 `KAKAO_PROVIDER`) |

새로 읽는 ERP 표: ORPD/RPD1(구매 반품, 동기화), OINM(재고 거래, 자동 발주 제안 계산 때만), OITM.MinLevel. 모두 읽기만 합니다.
이미 운영 중인 서버는 반영 뒤 `sync_sap --full`을 한 번 돌려 입고·반품 1년 치를 가져옵니다.

## 폴더 구조

```
accounts/   사용자, 비밀번호 규칙, 로그인 이력, 사용자 관리 화면
sap/        SAP 복사본 표, 동기화(sync.py), 읽기 창구(sources/: mock, hana)
orders/     발주 확인 기록, 발주·작업지시 화면
analysis/   구매분석(업체별 구매금액, 단가변동). 발주 복사본만 읽음
dashboard/  역할별 대시보드, 연동 상태 화면
templates/  화면
tests/      자동 테스트
docker/     Caddy 설정, 백업 스크립트
```

## SAP 연동 구조

```
SAP HANA (읽기 전용) ──► sources/hana.py ─┐
                                           ├─► mapping.py ─► sync.py ─► 자체 DB 복사본 표
테스트 데이터 JSON  ──► sources/mock.py ──┘
```

두 창구 모두 SAP 표준 열 이름(OCRD, OITM, OPOR, POR1, OWOR) 그대로 돌려주므로, 서버가 준비되면 `.env`에서 `SAP_SOURCE=hana`로 바꾸기만 하면 됩니다.

- 처음: 최근 365일 발주 전체 복사
- 이후: 5분마다 SAP 수정일(UpdateDate) 기준으로 바뀐 문서만
- 실패해도 화면은 마지막 복사본으로 계속 열리고, 3번 연속 실패하면 관리자 대시보드에 빨간 표시

회사 HANA에서 확인한 내용 (2026-12-08, 읽기 전용 접속 시험):

- 회사 스키마는 `HYPT08`이고 OCRD, OITM, OPOR/POR1, OPDN/PDN1, OWOR 모두 읽을 수 있습니다.
- 작업지시의 외주업체는 `OWOR.U_OSBPCD`입니다. `OWOR.CardCode`는 고객이라 쓰지 않습니다. 외주업체가 지정된 작업지시만 가져오며, 지금 SAP에는 385건뿐이고 가장 최근이 2024년 8월입니다.
- OITM에는 규격 열이 따로 없고 품목명(ItemName)에 들어 있어 `SAP_ITEM_SPEC_FIELD`는 비워 둡니다.
- OWOR에 UpdateDate가 있어 바뀐 작업지시만 읽습니다.
- OWOR에 기존 SCM이 쓰는 UDF(SCM전송여부, SCM상태)가 있습니다. 새 SCM은 SAP를 읽기만 하므로 이 값을 바꾸지 않습니다. 기존 SCM을 끄기 전에 이 값을 누가 대신 쓸지 정해야 합니다.
- 접속 정보는 `.env`에만 두고 저장소에 올리지 않습니다.

## 개발 환경에서 돌리기 (서버 없이)

PostgreSQL이 설치된 PC에서:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DJANGO_DEBUG=1            # 개발 모드
createdb scm                     # 또는 POSTGRES_* 환경 변수로 기존 DB 지정

python manage.py migrate
python manage.py mock_sap generate   # SAP 모양 테스트 데이터 만들기
python manage.py sync_sap            # 테스트 데이터 → 자체 DB 복사
python manage.py seed_demo           # 역할별 데모 계정 (비밀번호 Demo!2026scm)
python manage.py runserver
```

데모 계정: `admin`(시스템관리자), `buyer`(구매관리자), `planner`(생산관리자, 조회만), `vendor1`(외주업체, 발주와 작업지시를 둘 다 받는 곳)

SAP에서 발주가 바뀐 상황 흉내: `python manage.py mock_sap simulate` 후 `python manage.py sync_sap`

SAP에서 납품서대로 입고한 상황 흉내: `python manage.py mock_sap receive D2612-0001` 후 `python manage.py sync_sap`

### 납품서 자동 입고 완료

새 SCM은 SAP에 아무것도 쓰지 않습니다. SAP 입고(OPDN/PDN1)를 읽어서 새 SCM 안의 납품서 상태만 바꿉니다.

- 입고 줄의 발주번호·발주 줄(BaseEntry/BaseLine)이 같은 납품서에 수량을 나눠 넣고, 모든 품목이 다 들어오면 `입고 완료`로 바꿉니다. 일부만 들어오면 `일부 입고`로 보입니다.
- SAP 입고 때 공급업체 참조번호(NumAtCard)에 납품서 번호를 넣으면(바코드 스캔) 그 납품서에 먼저 맞춥니다. 없으면 먼저 만든 납품서부터 맞춥니다. 납품서를 만들기 전 날짜의 입고는 맞추지 않습니다.
- SAP에서 입고를 취소하면 맞췄던 수량을 되돌리고, 자동으로 완료됐던 납품서는 다시 `납품 예정`이 됩니다.

테스트: `pytest`

## 서버에 설치하기 (Ubuntu 24.04 + Docker)

```bash
git clone https://github.com/gtkiim/new-scm.git /opt/new-scm && cd /opt/new-scm
cp .env.example .env && nano .env     # 비밀번호, 주소, HANA 정보 입력
docker compose up -d --build
docker compose exec app python manage.py createsuperuser   # 첫 관리자
```

그 다음 관리자 계정은 `/django-admin/`에서 역할을 `시스템관리자`로 바꾼 뒤, 나머지 계정은 새 SCM의 '사용자' 화면에서 만듭니다.

HANA 연결 확인: `docker compose exec app python manage.py check_hana`

백업: `crontab -e`에 `30 2 * * * BACKUP_DIR=/srv/scm/backups /srv/scm/app/docker/backup.sh` (14일 보관, `BACKUP_REMOTE_DIR`을 주면 NAS에도 복사)

## 아직 남은 일

- [ ] 서버 준비 후 Docker로 실제 설치·HTTPS 확인 (Docker 구성은 서버에서 처음 검증)
- [ ] HANA 접속 정보 받아 `check_hana` → 실제 데이터로 동기화 검증
- [ ] 위 'HANA 연결 후 확인할 것' 3가지 값 맞추기
- [ ] 파일럿 협력사 계정 만들기

## 외부 접속

지금 구성: 방화벽(AXGATE)에서 80/443을 192.168.0.148로 넘기고, Caddy가 `scm-hypt.co.kr` 인증서를 Let's Encrypt에서 자동으로 받고 갱신합니다.

- `.env`: `SCM_DOMAIN=scm-hypt.co.kr`, (선택) `SCM_INTERNAL_ADDR=192.168.0.148`, `DJANGO_ALLOWED_HOSTS`와 `DJANGO_CSRF_TRUSTED_ORIGINS`에 쓰는 주소 모두
- 접속 IP: Caddy가 넣는 `X-Forwarded-For` (`accounts/ip.py`)

### 예비: Cloudflare Tunnel

포트를 열 수 없는 곳에 옮길 때를 위해 남겨 둔 선택 사항입니다. `.env`에 `COMPOSE_PROFILES=tunnel`과 `CLOUDFLARE_TUNNEL_TOKEN=`(Cloudflare 화면에서 복사, 서버에만)을 넣으면 `cloudflared`가 함께 뜨고, Cloudflare 터널의 공개 주소는 서비스 `HTTP`, URL `app:8000`으로 연결합니다. 이때 접속 IP는 `CF-Connecting-IP`를 씁니다.

## 구매 MRP / 생산 MRP

구매관리자가 상위품목(여러 개)과 필요수량·필요일을 넣으면 SAP BOM을 펼쳐 업체별 구매오더 초안을 만듭니다. SAP에는 쓰지 않고, 초안(화면·엑셀)을 보고 B1에서 직접 발주합니다. 지금은 구매품만 다룹니다(반제품 다단계 전개 없음).

- 계산 때마다 SAP에서 바로 읽음: BOM(OITT/ITT1, 품목 줄만), 품목 마스터(OITM)의 재고 `OnHand`, 미입고 `OnOrder`, 기본 공급업체, MOQ, 주문 배수, 리드타임, 최근 구매단가
- 구매 MRP(`/mrp/`, 번호 M…)는 하위품목 중 조달방법(`OITM.PrcrmntMtd`)이 구매(B)인 것만 업체별 구매오더 초안으로
- 생산 MRP(`/mrp/production/`, 번호 P…)는 조달방법이 생산(M)인 것만 사내 생산오더 초안으로 (업체·단가 없음)
- 대상이 아닌 부족 품목은 계산 내역에만 표시
- 상위품목 재고를 먼저 빼고 남은 수량만 전개 → 하위품목별 합계 → 부족분 = 소요량 - 재고 - 미입고 → 정수 올림, MOQ, 배수 → 발주 마감일 = 필요일 - 리드타임
- 품목 마스터 열 이름은 `.env`의 `SAP_ITEM_VENDOR_FIELD`(기본 `CardCode`), `SAP_ITEM_MOQ_FIELD`(`MinOrdrQty`), `SAP_ITEM_MULTIPLE_FIELD`(`OrdrMulti`), `SAP_ITEM_LEAD_FIELD`(`LeadTime`), `SAP_ITEM_PRICE_FIELD`(`LastPurPrc`). 회사가 사용자 필드(U_...)에 넣어 두었다면 바꿉니다.
- 확인: `python manage.py check_hana --mrp` 가 BOM 하위품목 10개의 업체·MOQ·배수·리드타임·단가·재고를 보여 줍니다.

## 새 발주 메일 알림

SAP에 새 발주가 생기면(동기화 때 처음 보는 미결 발주) 그 거래처에 연결된 **사용 중인 외주업체 계정의 이메일**로 알림을 보냅니다.

- 맨 처음 전체 복사 때는 옛 발주라 보내지 않습니다. 같은 발주는 같은 사람에게 한 번만 보냅니다.
- 메일은 대기열(`notify.Outbox`)에 쌓였다가 동기화가 끝난 뒤 보내고, 실패하면 다음 동기화 때 다시 보냅니다(최대 5번).
- `.env`의 `EMAIL_HOST` 등이 비어 있으면 보내지 않고 sync 로그에만 찍습니다. 메일 비밀번호는 서버의 `.env`에만 둡니다.
