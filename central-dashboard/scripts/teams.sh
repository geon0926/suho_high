#!/usr/bin/env bash
# 팀 문제 컨테이너를 한꺼번에 띄우고/내리고/확인하는 스크립트 (우분투 호스트에서 실행)
#
# 컨테이너 이름은 config.json 의 container_name 규칙(기본 {round}-{team})을 그대로 따릅니다.
# 그래야 중앙서버가 채점할 때 같은 이름으로 찾아갈 수 있습니다.
#
# 사용법:
#   sudo ./scripts/teams.sh up     round1 cjusmnam/suholab:round01-v1.3.1
#   sudo ./scripts/teams.sh check  round1        # 시작 전 점검: 모든 팀 컨테이너가 실행 중인지
#   sudo ./scripts/teams.sh status round1
#   sudo ./scripts/teams.sh down   round1        # 라운드가 끝나면 정리 (포트 반납)
#
# 실습망 IP·포트·키 폴더는 config.json 의 "lab" 값을 씁니다(팀 페이지에 보이는 접속 정보와 같아야 하므로).
# 환경변수로 덮어쓸 수 있습니다:
#   LAB_IP=192.168.100.40   학생 PC가 접속할 실습망 IP (SSH 포트를 이 IP에만 엽니다)
#   PORT_BASE=2200          팀 SSH 포트 = PORT_BASE + 팀 순번 (team01 → 2201, team02 → 2202 ...)
#   KEY_DIR=/srv/suholab/keys   팀별 SSH 공개키 폴더 (KEY_DIR/team01 이 있으면 읽기 전용으로 연결)
#   NO_SSH=1                SSH 포트를 열지 않음 (docker exec 로만 접속하는 문제일 때)
#   CONFIG=./config.json    중앙서버 설정 파일 위치
set -euo pipefail

cd "$(dirname "$0")/.."
CONFIG="${CONFIG:-./config.json}"
NO_SSH="${NO_SSH:-0}"

die() { echo "[오류] $*" >&2; exit 1; }
usage() { sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }

[ -f "$CONFIG" ] || die "설정 파일이 없습니다: $CONFIG"
command -v docker >/dev/null || die "docker 가 설치되어 있지 않습니다. (sudo apt install docker.io)"

lab() {  # config.json 의 lab.<키> 값 (없으면 두 번째 인자)
  python3 -c 'import json,sys; v=(json.load(open(sys.argv[1],encoding="utf-8")).get("lab") or {}).get(sys.argv[2]); print(sys.argv[3] if v is None else v)' "$CONFIG" "$1" "$2"
}
LAB_IP="${LAB_IP:-$(lab ip 192.168.100.40)}"
PORT_BASE="${PORT_BASE:-$(lab ssh_port_base 2200)}"
KEY_DIR="${KEY_DIR:-$(lab key_dir /srv/suholab/keys)}"

# config.json 에서 "순번 팀id 컨테이너이름" 목록을 만듭니다.
teams_for_round() {
  python3 - "$CONFIG" "$1" <<'PY'
import json, sys
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
rnd = sys.argv[2]
if rnd not in [r["id"] for r in cfg["rounds"]]:
    sys.exit(f"[오류] config.json 에 없는 라운드입니다: {rnd}")
default = cfg.get("container_name", "{round}-{team}")
for i, t in enumerate(cfg["teams"], 1):
    name = (t.get("container") or default).replace("{round}", rnd).replace("{team}", t["id"])
    print(i, t["id"], name)
PY
}

cmd="${1:-}"; round="${2:-}"
[ -n "$cmd" ] && [ -n "$round" ] || usage
list="$(teams_for_round "$round")" || exit 1

case "$cmd" in
  up)
    image="${3:-}"; [ -n "$image" ] || die "이미지를 적어주세요. 예: $0 up $round cjusmnam/suholab:round01-v1.3.1"
    echo "== 이미지 받기: $image"
    docker pull "$image" || docker image inspect "$image" >/dev/null || die "이미지를 받을 수 없습니다: $image"
    while read -r idx team name; do
      if docker container inspect "$name" >/dev/null 2>&1; then
        echo "-- $name 이미 있음 (건너뜀. 새로 만들려면 먼저 down)"; continue
      fi
      args=(run -d --name "$name" --hostname "$name" --restart unless-stopped
            --label "suholab.round=$round" --label "suholab.team=$team")
      if [ "$NO_SSH" != "1" ]; then
        port=$((PORT_BASE + idx))
        args+=(-p "$LAB_IP:$port:22")
        if [ -d "$KEY_DIR/$team" ]; then
          args+=(--mount "type=bind,src=$KEY_DIR/$team,dst=/etc/ssh/student-keys,readonly")
        else
          echo "   (주의) 키 폴더 없음: $KEY_DIR/$team → SSH 로그인 불가"
        fi
      fi
      docker "${args[@]}" "$image" >/dev/null
      echo "++ $name 실행$( [ "$NO_SSH" != "1" ] && echo "  (ssh -p $port suho1@$LAB_IP)")"
    done <<< "$list"
    ;;
  check)
    bad=0
    while read -r idx team name; do
      state="$(docker container inspect -f '{{.State.Status}}' "$name" 2>/dev/null || echo "없음")"
      if [ "$state" = "running" ]; then echo "OK   $name"; else echo "문제 $name ($state)"; bad=1; fi
    done <<< "$list"
    [ "$bad" = 0 ] && echo "== 모든 팀 컨테이너 실행 중. 운영자 페이지에서 시작해도 됩니다." || { echo "== 실행 중이 아닌 컨테이너가 있습니다."; exit 1; }
    ;;
  status)
    docker ps -a --filter "label=suholab.round=$round" --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
    ;;
  down)
    while read -r idx team name; do
      if docker container inspect "$name" >/dev/null 2>&1; then docker rm -f "$name" >/dev/null && echo "-- $name 삭제"; fi
    done <<< "$list"
    ;;
  *) usage ;;
esac
