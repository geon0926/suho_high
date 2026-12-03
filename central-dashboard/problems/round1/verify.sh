#!/usr/bin/env bash
# 라운드1 문제 검증 (마인드맵: 자동검증 > 문제 검증)
#
# 문제 이미지를 빌드하고, 새 컨테이너를 띄워가며 여러 풀이를 시험해서
#  - 초기 상태가 정말 취약한지(suho2 가 .profile 을 바꿀 수 있는지)
#  - 정답대로 조치하면 8/8 이 나오는지
#  - 틀린/과한 조치에는 의도한 부분점수가 나오는지
#  - 학생이 채점기를 읽거나 파일을 바꿔치기할 수 없는지
# 를 확인합니다. 문제나 채점기를 고칠 때마다 돌리고, 대회 전에 꼭 돌리세요.
#
# 사용법 (우분투, 이 폴더의 상위 central-dashboard 에서):
#   sudo ./problems/round1/verify.sh                       # 빌드 후 검증
#   sudo ./problems/round1/verify.sh cjusmnam/suholab:round01-v2.0.0   # 빌드할 이미지 이름 지정
#   SKIP_BUILD=1 sudo -E ./problems/round1/verify.sh 이미지  # 이미 있는 이미지 검증
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE="${1:-suholab/round1:verify}"
C="round1-verify-$$"
LAB=/home/round1
WELCOME='WELCOME=수호랩 실습 서버에 오신 것을 환영합니다.'
pass=0; fail=0

ok()  { echo "  [OK]   $1"; pass=$((pass + 1)); }
bad() { echo "  [실패] $1"; fail=$((fail + 1)); }
cleanup() { docker rm -f "$C" >/dev/null 2>&1 || true; }
trap cleanup EXIT

fresh() {   # 매 시나리오마다 처음 상태의 컨테이너
  cleanup
  docker run -d --name "$C" "$IMAGE" >/dev/null || { echo "컨테이너 실행 실패"; exit 1; }
}
as() { local u="$1"; shift; docker exec -u "$u" "$C" sh -c "$*" >/dev/null 2>&1; }
score() { docker exec -u root "$C" python3 /root/grader/check.py 2>/dev/null | sed -n 's|^Auto score: \([0-9.]*\)/.*|\1|p'; }
expect_score() {
  local want="$1" name="$2" got; got="$(score)"
  if [ "$got" = "$want" ]; then ok "$name → ${got}점"; else bad "$name → 기대 ${want}점, 실제 '${got}'점"; docker exec -u root "$C" python3 /root/grader/check.py | sed 's/^/           /'; fi
}
can()    { if as "$1" "$2"; then ok "$3"; else bad "$3"; fi; }
cannot() { if as "$1" "$2"; then bad "$3"; else ok "$3"; fi; }
FIX="chmod g-w $LAB/.profile && chmod o-w $LAB/service.conf && printf '%s\n' '$WELCOME' > $LAB/.profile"

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  echo "== 이미지 빌드: $IMAGE"
  docker build -q -t "$IMAGE" "$HERE/docker" >/dev/null || { echo "빌드 실패"; exit 1; }
fi

echo "== 1. 초기 상태"
fresh
docker exec "$C" sshd -t >/dev/null 2>&1 && ok "sshd 설정 문법" || bad "sshd 설정 문법"
expect_score 1.5 "아무것도 안 했을 때 (소유권 1 + 서비스 설정 0.5)"
can    suho2 "echo '# x' >> $LAB/.profile"      "취약점 재현: suho2 가 .profile 수정 가능 (U-24)"
fresh
can    suho2 "echo '# x' >> $LAB/service.conf"  "취약점 재현: suho2 가 service.conf 수정 가능"
cannot suho1 "cat /root/grader/check.py"         "학생은 채점기를 읽을 수 없음"
cannot suho1 "ls /root/grader"                   "학생은 채점기 폴더를 볼 수 없음"
cannot suho1 "rm -f $LAB/service.conf"           "학생은 파일을 지울 수 없음 (상위 폴더 root 0755)"
cannot suho1 "touch $LAB/new.txt"                "학생은 새 파일을 만들 수 없음"
can    suho1 "find $LAB -xdev -type f -perm -0002 | grep -q service.conf" "U-25 검색(find -perm -0002)에 service.conf 가 나옴"

echo "== 2. 정답 풀이"
fresh
can suho1 "$FIX" "suho1 로 chmod g-w / chmod o-w / 환영 문구 복구"
expect_score 8 "정답"
can    suho2 "echo '# x' >> $LAB/service.conf"  "조치 후 suho2 는 service.conf 수정 가능 (인터뷰 정답)"
cannot suho2 "echo '# x' >> $LAB/.profile"      "조치 후 suho2 는 .profile 수정 불가"

echo "== 3. 숫자 모드로 풀기 (chmod 644 / 664)"
fresh
as suho1 "chmod 644 $LAB/.profile && chmod 664 $LAB/service.conf && printf '%s\n' '$WELCOME' > $LAB/.profile"
expect_score 8 "chmod 644 / 664"

echo "== 4. 부분점수"
fresh; as suho1 "chmod g-w $LAB/.profile && chmod o-w $LAB/service.conf"
expect_score 7.5 "권한만 고치고 환영 문구 복구 안 함"
fresh; as suho1 "chmod 600 $LAB/.profile && chmod 660 $LAB/service.conf && printf '%s\n' '$WELCOME' > $LAB/.profile"
expect_score 6 "너무 좁힘 600/660 (보안 4 + 유지 0 + 소유권 1 + 문구·설정 1)"
fresh; as suho1 "chmod 644 $LAB/.profile && chmod 644 $LAB/service.conf && printf '%s\n' '$WELCOME' > $LAB/.profile"
expect_score 7 "service.conf 그룹 쓰기까지 제거 644 (공동 운영 불가)"
fresh; as suho1 "chmod 755 $LAB/.profile && chmod o-w $LAB/service.conf && printf '%s\n' '$WELCOME' > $LAB/.profile"
expect_score 7 ".profile 에 실행 권한 추가 755"
fresh; as suho1 "chmod 777 $LAB/.profile $LAB/service.conf"
expect_score 1.5 "반대로 777 (점수 없음)"
fresh; as suho1 "$FIX && chgrp suho1 $LAB/service.conf"
expect_score 7 "service.conf 그룹을 suho1 로 바꿈 (소유권 감점)"
fresh; as suho1 "$FIX && printf 'SERVICE_MODE=debug\n' > $LAB/service.conf"
expect_score 7.5 "서비스 설정값을 바꿔버림"

echo
echo "== 결과: 통과 $pass / 실패 $fail"
[ "$fail" = 0 ]
