#!/usr/bin/env python3
"""라운드1 채점기 (U-24 / U-25)

컨테이너 안 /root/grader/check.py 에 root 전용(0700)으로 설치됩니다.
중앙서버가  docker exec -u root <팀 컨테이너> python3 /root/grader/check.py  로 실행하고,
마지막 줄 'Auto score: X/8' 을 읽어 점수로 반영합니다.

배점 (자동 8점 + 인터뷰 2점은 운영자가 따로)
  U-24 .profile      그룹·기타 쓰기 제거 2점 / 필요한 권한(rw-r--r--) 유지 1점
  U-25 service.conf  기타 쓰기 제거 2점     / 필요한 권한(rw-rw-r--) 유지 1점
  소유권 유지         두 파일 모두 suho1:suho                     1점
  환영 문구 복구       .profile 이 원래 환영 문구 한 줄             0.5점
  서비스 설정 유지     service.conf 가 SERVICE_MODE=normal 한 줄    0.5점

'필요한 권한 유지' 점수는 쓰기 제거를 한 경우에만 줍니다(아무것도 안 하면 받지 못함).
"""
import grp
import pwd
import stat
import sys
from pathlib import Path

LAB = Path("/home/round1")
WELCOME = "WELCOME=수호랩 실습 서버에 오신 것을 환영합니다."
OWNER, GROUP = "suho1", "suho"
NO_EXEC_OR_SPECIAL = 0o7111          # 실행 권한과 setuid/setgid/sticky 는 없어야 함


def inspect(name):
    """(권한, 소유권OK, 내용) — 일반 파일이 아니면 (None, False, None)."""
    path = LAB / name
    try:
        info = path.lstat()                  # 심볼릭 링크로 바꿔치기한 경우를 걸러냄
        if not stat.S_ISREG(info.st_mode):
            return None, False, None
        owner_ok = (info.st_uid == pwd.getpwnam(OWNER).pw_uid
                    and info.st_gid == grp.getgrnam(GROUP).gr_gid)
        with path.open("rb") as f:
            content = f.read(4097)
        return stat.S_IMODE(info.st_mode), owner_ok, content.rstrip(b"\r\n")
    except (OSError, KeyError) as e:
        print(f"[ERROR] {path}: {e}")
        return None, False, None


def has(mode, bits):
    return mode is not None and mode & bits == bits


def lacks(mode, bits):
    return mode is not None and mode & bits == 0


def main():
    p_mode, p_owner, p_text = inspect(".profile")
    s_mode, s_owner, s_text = inspect("service.conf")

    u24_secure = lacks(p_mode, 0o022)                                  # 그룹·기타 쓰기 없음
    u24_usable = u24_secure and has(p_mode, 0o644) and lacks(p_mode, NO_EXEC_OR_SPECIAL)
    u25_secure = lacks(s_mode, 0o002)                                  # 기타 쓰기 없음
    u25_usable = u25_secure and has(s_mode, 0o664) and lacks(s_mode, NO_EXEC_OR_SPECIAL)

    checks = [
        ("U-24 .profile 그룹·기타 쓰기 권한 제거", u24_secure, 2),
        ("U-24 .profile 필요한 권한 유지", u24_usable, 1),
        ("U-25 service.conf 기타 사용자 쓰기 권한 제거", u25_secure, 2),
        ("U-25 service.conf 필요한 권한 유지", u25_usable, 1),
        ("두 파일 소유권 suho1:suho 유지", p_owner and s_owner, 1),
        (".profile 환영 문구 복구", p_text == WELCOME.encode("utf-8"), 0.5),
        ("service.conf 설정값 유지", s_text == b"SERVICE_MODE=normal", 0.5),
    ]

    total = 0
    for label, passed, points in checks:
        earned = points if passed else 0
        total += earned
        print(f"[{'PASS' if passed else 'FAIL'}] {label}: {earned:g}/{points:g}")
    print(f"Auto score: {total:g}/8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
