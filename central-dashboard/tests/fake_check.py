#!/usr/bin/env python3
"""테스트용 가짜 채점기. 실제 도커 없이 중앙서버를 시험할 때 씁니다.

사용: python3 fake_check.py <team> <round>
환경변수 FAKE_GRADER_SCORES 로 팀별 동작을 정합니다(JSON).
  {"team01": 8, "team02": 6.5, "team03": "fail", "team04": "slow", "team05": "hang", "team06": "over"}
  숫자  → 그 점수를 출력
  fail  → 점수 없이 오류 출력(채점기 고장 상황)
  slow  → 1.5초 뒤 6점 (동시에 두 번 누르기 시험용)
  hang  → 끝나지 않음(시간 초과 시험용)
  over  → 만점을 넘는 점수(잘못된 채점기 시험용)
설정이 없으면 8점입니다.
"""
import json
import os
import sys
import time

team = sys.argv[1] if len(sys.argv) > 1 else "?"
rnd = sys.argv[2] if len(sys.argv) > 2 else "?"
mode = json.loads(os.environ.get("FAKE_GRADER_SCORES", "{}")).get(team, 8)

if mode == "fail":
    print("Traceback: docker: container not found", file=sys.stderr)
    sys.exit(1)
if mode == "hang":
    time.sleep(3600)
if mode == "slow":
    time.sleep(1.5)
    mode = 6
if mode == "over":
    mode = 99

score = float(mode)
print(f"[{'PASS' if score >= 3 else 'FAIL'}] U-24 .profile mode 0644: {3 if score >= 3 else 0}/3")
print(f"[{'PASS' if score >= 6 else 'FAIL'}] U-25 service.conf mode 0664: {3 if score >= 6 else 0}/3")
print(f"(fake grader: team={team} round={rnd})")
print(f"Auto score: {score:g}/8")
sys.exit(0 if score == 8 else 1)
