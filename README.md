# suho_high
..
# 충북 고등학교 방어교육 · 중앙서버

우분투 실습 서버에서 도커로 실행합니다. 중앙서버도 컨테이너로 뜨고, 호스트의 도커에 연결해서 팀 문제 컨테이너를 `docker exec`로 채점합니다.

```
 우분투 호스트 (실습 서버)
 ├─ suho-central      중앙서버 컨테이너 (8080) ──docker.sock──┐
 ├─ round1-team01     팀 문제 컨테이너 (SSH 2201)  ◀── docker exec 로 채점
 ├─ round1-team02     팀 문제 컨테이너 (SSH 2202)  ◀──┘
 └─ ...
```

## 폴더 구성

```
central-dashboard/
├─ server.py            중앙서버 (타이머·점수·준비·채점·인터뷰)
├─ config.json          대회 설정 (팀, 팀 코드, 라운드, 채점기 명령, 인터뷰 질문)
├─ Dockerfile           중앙서버 이미지
├─ docker-compose.yml   중앙서버 실행 설정
├─ scripts/teams.sh     팀 문제 컨테이너 한꺼번에 띄우기/점검/정리
├─ problems/
│   └─ round1/           예시 문제 (U-24/U-25 파일 권한)
│       ├─ docker/       Dockerfile + check.py(채점기, 컨테이너 안 root 전용)
│       ├─ docs/         01 학생 문제 · 02 도커 생성 · 03 정답지 · 04 채점 기준 · 05 정답 안내
│       └─ verify.sh     문제 검증 (정답 8점·부분점수·채점기 비공개 등 21개 확인)
├─ static/
│   ├─ index.html       전광판        →  http://<서버IP>:8080/
│   ├─ team.html        학생팀 페이지  →  http://<서버IP>:8080/team
│   ├─ admin.html       운영자 페이지  →  http://<서버IP>:8080/admin
│   └─ md.js            문제 문서(마크다운) 표시기
└─ tests/
    ├─ test_server.py   서버 기능 자동검증 (44개 테스트)
    └─ fake_check.py    테스트용 가짜 채점기
```

## 처음 한 번: 우분투에 도커 설치

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
sudo docker compose version        # 버전이 나오면 OK
```

## 중앙서버 실행 (도커)

```bash
cd central-dashboard
nano config.json                   # 비밀번호·팀 코드 바꾸기 (아래 참고)
sudo docker compose up -d --build  # 처음 또는 server.py 를 고쳤을 때
sudo docker compose logs -f        # 로그 보기 (Ctrl+C 로 빠져나옴)
```

- 접속: 전광판 `http://<서버IP>:8080/`, 팀 `/team`, 운영자 `/admin`
- 실습망 IP에만 열려면: `CENTRAL_BIND=192.168.100.10 sudo -E docker compose up -d`
- `config.json`을 고친 뒤: `sudo docker compose restart`
- 중지: `sudo docker compose down` (점수는 `./data/state.json`에 남습니다)
- 대회를 처음부터 다시: `sudo docker compose down && sudo rm ./data/state.json && sudo docker compose up -d`
- 컨테이너 안에서 자동검증 돌리기: `sudo docker compose run --rm central python3 -m unittest -v tests.test_server`

도커 없이 바로 실행해도 됩니다(우분투 기본 python3 사용): `sudo python3 server.py`
(채점에 docker 명령을 쓰므로 sudo 또는 docker 그룹 권한이 필요합니다.)

## 팀 문제 컨테이너 띄우기 (라운드마다)

```bash
sudo ./scripts/teams.sh up    round1 cjusmnam/suholab:round01-v1.3.1   # 6팀 한꺼번에
sudo ./scripts/teams.sh check round1      # 시작 전 점검: 모두 running 인지
# → 운영자 페이지에서 "화면에 띄우기" → 준비 완료 받기 → "시작"
sudo ./scripts/teams.sh down  round1      # 라운드가 끝나면 정리(포트 반납)
```

- 컨테이너 이름은 `config.json`의 `container_name` 규칙(`round1-team01` …)으로 만들어져서 채점기가 바로 찾아갑니다.
- 팀 SSH 포트는 `2200 + 팀 순번`(team01 → 2201)이고 `LAB_IP`(기본 192.168.100.40)에만 열립니다.
  바꾸려면: `sudo LAB_IP=10.0.0.5 PORT_BASE=3000 ./scripts/teams.sh up round1 이미지`
- `/srv/suholab/keys/team01` 처럼 팀별 키 폴더가 있으면 컨테이너의 `/etc/ssh/student-keys`로 읽기 전용 연결됩니다(노션 초안과 같은 방식).
- SSH 없이 쓰는 문제면 `NO_SSH=1`을 붙이세요.

## 문제 넣기 (라운드1 예시 참고)

문제 하나 = `problems/<라운드>/` 폴더 하나입니다. 새 라운드는 `round1` 폴더를 복사해서 고치면 됩니다.

```bash
IMAGE=cjusmnam/suholab:round01-v2.0.0
sudo docker build -t "$IMAGE" problems/round1/docker        # 1. 이미지 빌드
SKIP_BUILD=1 sudo -E ./problems/round1/verify.sh "$IMAGE"   # 2. 문제 검증 (전부 [OK] 확인)
sudo ./scripts/teams.sh up round1 "$IMAGE"                  # 3. 팀 컨테이너 실행
```

`config.json` 의 라운드에 아래를 적으면 연결됩니다.

| 항목 | 설명 |
|---|---|
| `problem_file` | 학생 문제 문서. **시작을 누르는 순간** 모든 팀 페이지에 동시에 나타남 |
| `solution_file` | 정답 안내 문서. 라운드 종료 후 운영자가 **정답 안내 공개**를 눌러야 나타남(공개되면 인터뷰 답변 마감) |
| `grader` | 컨테이너 안 채점기 실행 명령 (`docker exec -u root {container} python3 /root/grader/check.py`) |

문제 문서 안의 `{port}` `{ip}` `{team_name}` `{container}` 는 팀마다 자동으로 바뀝니다
(포트 = `lab.ssh_port_base` + 팀 순번, `teams.sh` 가 여는 포트와 같음).
문서 파일을 고치면 서버를 다시 켜지 않아도 바로 반영됩니다. 운영자 페이지의 **문제 미리보기**로 팀 화면을 미리 볼 수 있습니다.

`docs/` 의 마크다운 파일은 노션에서 **가져오기 → Markdown** 으로 그대로 올릴 수 있습니다.

## config.json 바꿀 곳

| 항목 | 설명 |
|---|---|
| `admin_token` | 운영자 비밀번호. 영문·숫자·기호만 가능(한글 불가) |
| `lab` | 실습망 IP(`ip`), 팀 SSH 포트 시작값(`ssh_port_base`), 팀 키 폴더(`key_dir`). 팀 페이지 접속 안내와 `teams.sh` 가 같이 사용 |
| `teams[].code` | 팀 코드. 팀마다 다르게, 운영자 비밀번호와도 다르게. 학생팀에게 종이로 나눠주세요 |
| `teams[].id` | 영문 id. 컨테이너 이름에 들어갑니다 |
| `container_name` | 팀 컨테이너 이름 규칙. 기본 `{round}-{team}` → `round1-team01` |
| `rounds[].grader` | 채점 명령(목록). `{container}`, `{team}`, `{round}`가 자동으로 바뀝니다 |
| `rounds[].score_pattern` | 채점기 출력에서 점수를 찾는 패턴. 기본은 `Auto score: 8/8` 형식 |
| `rounds[].max_checks` | 팀이 채점을 요청할 수 있는 횟수(기본 1) |
| `rounds[].show_check_detail` | 채점 후 팀에게 [PASS]/[FAIL] 줄을 보여줄지 |
| `rounds[].interview` | `question`(채점 후 팀에게 공개), `expected`(운영자만 봄) |
| `rounds[].points` | **라운드 배점**(예: 80/100/120). 있으면 라운드 점수 = 자동채점 비율 × 배점, 인터뷰는 점수 대신 감점제. 없으면 기존 방식(자동 + 인터뷰) |
| `rounds[].scoring` | `proportional`(기본: 8점 중 6점이면 배점의 6/8) 또는 `all_or_nothing`(8/8일 때만 배점 전부, 아니면 0) |
| `rounds[].interview_penalty` | 인터뷰를 못 했을 때 깎는 비율. 기본 `0.5`(50%) → 120점이면 60점 |
| `rounds[].auto_check_on_end` | `true`면 시간이 끝나거나 운영자가 종료할 때, 아직 채점 요청을 안 한 팀을 자동으로 채점 |

잘못된 설정(한글 비밀번호, 팀 코드 중복 등)이 있으면 서버가 켜지지 않고 무엇이 틀렸는지 알려줍니다.

### 문제(도커)와 연결할 때

- 팀 컨테이너 이름을 `container_name` 규칙에 맞춰 실행하세요. 예: `docker run -d --name round1-team01 ...`
- 채점기는 마지막 줄에 `Auto score: <점수>/<만점>`을 출력하면 됩니다(지금 check1.py 형식 그대로).
- 채점기는 `docker exec -u root`로 실행되므로, 학생이 읽을 수 없게 root 전용 위치(예: `/root/grader/check.py`, 권한 0700)에 두는 걸 권장합니다. 지금 round1 설정은 노션 초안에 맞춰 `/home/round1/check1.py`로 되어 있습니다.
- 채점기가 고장 나서 점수를 못 찾거나, 시간 초과되거나, 만점을 넘는 점수가 나오면 그 팀의 기회는 차감되지 않고 운영자 기록에 빨간색으로 남습니다.

## 운영 순서 (운영자 페이지)

1. 라운드를 고르고 **화면에 띄우기** → 전광판과 팀 화면이 그 라운드로 바뀝니다.
2. 팀들이 팀 페이지에서 **준비 완료**를 누릅니다(전광판에 표시).
3. **▶ 시작** → 모든 팀 타이머가 동시에 움직입니다. 시간이 끝나면 자동 종료.
4. 팀이 **채점 요청**(1회) → 점수가 바로 전광판에 반영됩니다.
   `auto_check_on_end` 가 켜진 라운드는 끝날 때 요청하지 않은 팀을 자동으로 채점합니다(기록에 "종료 시 자동 채점").
5. 채점한 팀(또는 라운드가 끝난 뒤 모든 팀)에게 인터뷰 질문이 열립니다 → 팀이 답변 → 운영자가 **인터뷰 채점**.
   배점(`points`) 라운드는 점수 대신 **통과 / 감점 50% / 판정 취소** 버튼으로 판정합니다(감점이면 라운드 점수의 50%를 깎음).
6. 인터뷰를 다 받았으면 **정답 안내 공개** → 팀 화면에 해설이 나타납니다.

문제가 생겼을 때:
- **채점 실행**: 운영자가 시간·횟수 제한 없이 그 팀을 채점합니다.
- **기회 되돌리기**: 그 팀의 채점 기록을 지워 다시 요청할 수 있게 합니다(점수는 남음).
- **초기화**: 타이머와 준비 상태만 되돌리거나, 점수·채점 기록·답변까지 모두 지울 수 있습니다.

## 순위 규칙

총점이 높은 순. 같으면 그 점수에 먼저 도달한 팀이 위입니다.
종료 시 자동 채점된 팀은 '라운드 종료 시각'에 도달한 것으로 봅니다(스스로 제출한 팀이 동점이면 위).
인터뷰 판정(통과/감점)을 바꿔도 도달 시각은 바뀌지 않습니다.

## 서버 기능 자동검증

서버 코드를 고칠 때마다 돌려서 전부 OK인지 확인하세요(도커 없이 가짜 채점기로 확인합니다, 약 10초).

```bash
cd central-dashboard
python3 -m unittest -v tests.test_server
```

확인하는 것: 비밀번호·팀 코드 인증, 다른 팀 행세 불가, 전광판에 답변·채점 출력·코드 비노출,
타이머(시작·연장·종료·자동 종료·재시작 금지), 준비 완료 규칙, 채점 1회 제한, 동시에 5번 눌러도 1번만 실행,
채점기 고장 시 기회 미차감, 운영자 강제 채점·기회 되돌리기, 인터뷰 열림 조건·채점 후 수정 금지,
점수 범위·0.5점 단위, 동점 순위, 서버 재시작 후 상태 유지, 잘못된 설정 거부,
라운드 배점(비율·전부 아니면 0), 인터뷰 감점 50%·판정 취소·판정 후 답변 잠금, 종료 시 자동 채점
(시간 종료·운영자 종료·이미 채점한 팀 제외·채점기 고장 기록·서버가 꺼진 동안 끝난 라운드), 자동 채점 동점 순서.

## API

운영자 API는 헤더 `X-Admin-Token`, 팀 API는 헤더 `X-Team-Token`(팀 코드)이 필요합니다.

| 주소 | 설명 |
|---|---|
| `GET /api/state` | 전광판 정보(누구나) |
| `GET /api/team/state` | 우리 팀 정보 |
| `POST /api/team/ready` `{"ready": true}` | 준비 완료/취소 (시작 전만) |
| `POST /api/team/check` | 채점 요청 |
| `POST /api/team/answer` `{"text": "..."}` | 인터뷰 답변 (운영자 채점 전까지 수정 가능) |
| `GET /api/admin/state` | 운영자용 전체 정보(답변·채점 출력 포함) |
| `POST /api/admin/round/select` `{"round"}` | 화면에 띄울 라운드 |
| `POST /api/admin/round/start` `{"round", "duration_min"}` | 시작 |
| `POST /api/admin/round/end` `{"round"}` | 종료 |
| `POST /api/admin/round/extend` `{"round", "minutes"}` | 시간 조정(음수면 단축) |
| `POST /api/admin/round/reset` `{"round", "clear_scores"}` | 초기화 |
| `POST /api/admin/score` `{"team", "round", "auto", "interview", "penalty"}` | 점수 입력(보낸 항목만, null이면 삭제). `penalty`: 배점 라운드의 인터뷰 판정 true=감점 / false=통과 / null=취소 |
| `POST /api/admin/ready` `{"team", "round", "ready"}` | 팀 준비 상태 변경 |
| `POST /api/admin/check/run` `{"team", "round"}` | 강제 채점 |
| `POST /api/admin/check/reset` `{"team", "round"}` | 채점 기회 되돌리기 |

## 주의

- 중앙서버 컨테이너에는 호스트의 도커 소켓이 연결되어 있어서, 사실상 호스트 관리자 권한을 가집니다.
  운영자 비밀번호를 길고 어렵게 정하고, `config.json`은 운영자만 고칠 수 있게 두세요(`sudo chmod 600 config.json`).
  학생 문제 컨테이너에는 도커 소켓을 절대 연결하지 마세요.
- HTTP(암호화 없음)이므로 실습망 안에서만 쓰세요.
- 학생 PC에서는 `/`와 `/team`만 열게 하고, 운영자 비밀번호는 알려주지 마세요.
