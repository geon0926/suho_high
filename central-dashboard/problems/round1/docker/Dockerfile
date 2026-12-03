# 라운드1 · U-24/U-25 파일 권한 실습 이미지
#
# 시나리오: 공용 실습 서버의 /home/round1 에 개인 설정(.profile)과 공동 서비스 설정(service.conf)이 있다.
# 권한이 너무 넓게 열려 있어서, 같은 그룹의 suho2 가 .profile 의 환영 문구를 몰래 바꿔 놓았다.
#
# 초기 상태
#   /home/round1              root:root  0755  (학생은 파일을 만들거나 지우거나 바꿔치기할 수 없음)
#   /home/round1/.profile     suho1:suho 0664  (U-24 취약: 그룹 쓰기)   ← 환영 문구가 변조되어 있음
#   /home/round1/service.conf suho1:suho 0666  (U-25 취약: world writable)
#   /root/grader/check.py     root:root  0700  (채점기, 학생은 읽을 수 없음. 중앙서버가 docker exec -u root 로 실행)
#
# 접속: SSH 공개키 인증, suho1(조치 담당)·suho2(결과 검증 담당) 두 계정만 허용
#   키 파일은 호스트 폴더를 /etc/ssh/student-keys 에 읽기 전용으로 연결합니다(파일명 = 계정명: suho1, suho2).

FROM ubuntu:24.04

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        openssh-server python3 nano less \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub

# 실습 계정, 공용 그룹, 초기(취약) 상태
RUN groupadd suho \
    && useradd --create-home --user-group --shell /bin/bash --groups suho suho1 \
    && useradd --create-home --user-group --shell /bin/bash --groups suho suho2 \
    && install -d -o root -g root -m 0755 /home/round1 \
    && printf '%s\n' 'WELCOME=이 서버는 suho2가 접수했다 ㅋㅋ' > /home/round1/.profile \
    && printf '%s\n' 'SERVICE_MODE=normal' > /home/round1/service.conf \
    && chown suho1:suho /home/round1/.profile /home/round1/service.conf \
    && chmod 0664 /home/round1/.profile \
    && chmod 0666 /home/round1/service.conf

# 채점기: root 전용 위치에 두어 학생이 내용을 볼 수 없게 함
COPY check.py /root/grader/check.py
RUN chown -R root:root /root/grader \
    && chmod 0700 /root/grader \
    && chmod 0700 /root/grader/check.py \
    && python3 -c "import ast; ast.parse(open('/root/grader/check.py', encoding='utf-8').read())"

# SSH 설정 (Ubuntu 는 sshd_config.d 를 먼저 읽으므로 아래 값이 우선 적용됨)
RUN printf '%s\n' \
        'PasswordAuthentication no' \
        'KbdInteractiveAuthentication no' \
        'PubkeyAuthentication yes' \
        'PermitRootLogin no' \
        'AllowUsers suho1 suho2' \
        'AuthorizedKeysFile /etc/ssh/student-keys/%u' \
        'DisableForwarding yes' \
        'PermitUserEnvironment no' \
        > /etc/ssh/sshd_config.d/00-suholab.conf

ENV LANG=C.UTF-8
EXPOSE 22

# 컨테이너마다 호스트 키를 새로 만들고 SSH 서버 실행
CMD ["sh", "-ec", "mkdir -p /run/sshd && ssh-keygen -A >/dev/null && exec /usr/sbin/sshd -D -e"]
