# 충북 고등학교 방어교육 - 중앙서버 이미지
# 호스트의 도커 소켓을 연결해서, 이 컨테이너 안에서 팀 컨테이너를 `docker exec` 로 채점합니다.

# 도커 CLI 실행 파일만 가져오기 (도커 엔진은 호스트 것을 사용)
FROM docker:27-cli AS dockercli

FROM python:3.12-slim
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Seoul

WORKDIR /app
COPY server.py ./
COPY static ./static
COPY tests ./tests
COPY scripts ./scripts
COPY problems ./problems
# 기본 설정(실제로는 docker-compose.yml 에서 ./config.json 을 덮어씌웁니다)
COPY config.json ./config.json

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/state', timeout=3)" || exit 1

CMD ["python3", "server.py", "-c", "/app/config.json", "--state", "/data/state.json"]
