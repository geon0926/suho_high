#!/usr/bin/env python3
"""중앙서버 기능 자동검증 (마인드맵: 자동검증 > 서버 기능 검증)

실제 도커 없이 가짜 채점기(tests/fake_check.py)로 서버의 모든 규칙을 확인합니다.
실행 (central-dashboard 폴더에서):
    python3 -m unittest -v tests.test_server
    또는  python3 tests/test_server.py

서버 코드를 고칠 때마다 돌려서 전부 OK 인지 확인하세요.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"
FAKE = Path(__file__).resolve().parent / "fake_check.py"
ADMIN = "admin-test-token"


def make_config(**over):
    cfg = {
        "title": "테스트 대회", "host": "127.0.0.1", "port": 0,
        "admin_token": ADMIN, "grader_timeout_sec": 2, "container_name": "{round}-{team}",
        "lab": {"ip": "10.9.8.7", "ssh_port_base": 3000},
        "teams": [{"id": f"team0{i}", "name": f"{i}팀", "code": f"code-{i}"} for i in range(1, 7)],
        "rounds": [
            {"id": "round1", "title": "라운드1", "duration_min": 30, "max_auto": 8, "max_interview": 2,
             "max_checks": 1, "show_check_detail": True,
             "grader": [sys.executable, str(FAKE), "{team}", "{round}"],
             "interview": {"question": "비밀질문-Q1", "expected": "비밀예상답-E1"},
             "problem_file": "docs/problem.md", "solution_file": "docs/solution.md"},
            {"id": "round2", "title": "라운드2", "duration_min": 30, "max_auto": 8, "max_interview": 2,
             "max_checks": 2, "grader": [sys.executable, str(FAKE), "{team}", "{round}"],
             "interview": {"question": "질문2", "expected": ""}},
        ],
    }
    cfg.update(over)
    return cfg


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """테스트마다 새 서버를 띄웁니다(상태 파일도 새로)."""

    def __init__(self, config=None, scores=None, state_dir=None):
        self.dir = state_dir or tempfile.mkdtemp(prefix="dash-test-")
        self.cfg_path = os.path.join(self.dir, "config.json")
        self.state_path = os.path.join(self.dir, "state.json")
        os.makedirs(os.path.join(self.dir, "docs"), exist_ok=True)
        with open(os.path.join(self.dir, "docs", "problem.md"), "w", encoding="utf-8") as f:
            f.write("# 비밀문제-P1\n접속: ssh -p {port} suho1@{ip} ({team_name}, {container})\n")
        with open(os.path.join(self.dir, "docs", "solution.md"), "w", encoding="utf-8") as f:
            f.write("# 비밀정답안내-S1\n")
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(config or make_config(), f, ensure_ascii=False)
        self.scores = scores or {}
        self.proc = None

    def start(self):
        self.port = free_port()
        env = dict(os.environ, FAKE_GRADER_SCORES=json.dumps(self.scores))
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER), "-c", self.cfg_path, "--state", self.state_path, "--port", str(self.port)],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/state", timeout=0.5)
                return self
            except Exception:
                if self.proc.poll() is not None:
                    raise RuntimeError("서버가 시작되지 않음: " + self.proc.stdout.read().decode())
                time.sleep(0.05)
        raise RuntimeError("서버 시작 시간 초과")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(5)
        if self.proc and self.proc.stdout:
            self.proc.stdout.close()

    # ----- 요청 도우미: (상태코드, JSON) -----
    def req(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def admin(self, action, body=None, token=ADMIN):
        return self.req("POST", "/api/admin/" + action, body or {}, {"X-Admin-Token": token})

    def team(self, n, action, body=None):
        return self.req("POST", "/api/team/" + action, body or {}, {"X-Team-Token": f"code-{n}"})

    def team_state(self, n):
        return self.req("GET", "/api/team/state", headers={"X-Team-Token": f"code-{n}"})[1]

    def admin_state(self):
        return self.req("GET", "/api/admin/state", headers={"X-Admin-Token": ADMIN})[1]

    def public(self):
        return self.req("GET", "/api/state")[1]

    def team_row(self, tid, snap=None):
        return next(t for t in (snap or self.public())["teams"] if t["id"] == tid)


class Base(unittest.TestCase):
    scores = {}

    def setUp(self):
        self.s = Server(scores=self.scores).start()

    def tearDown(self):
        self.s.stop()

    def ok(self, res, msg=""):
        self.assertEqual(res[0], 200, f"{msg} 기대: 200, 실제: {res}")
        return res[1]

    def fail_with(self, res, code, msg=""):
        self.assertEqual(res[0], code, f"{msg} 기대: {code}, 실제: {res}")
        self.assertIn("error", res[1])


class T01_Auth(Base):
    def test_admin_wrong_token(self):
        self.fail_with(self.s.admin("login", token="wrong"), 401)
        self.fail_with(self.s.admin("round/start", {"round": "round1"}, token=""), 401)
        self.fail_with(self.s.req("GET", "/api/admin/state"), 401)

    def test_team_wrong_code(self):
        self.fail_with(self.s.req("POST", "/api/team/login", {}, {"X-Team-Token": "nope"}), 401)
        self.fail_with(self.s.req("GET", "/api/team/state"), 401)

    def test_admin_token_is_not_team_code(self):
        self.fail_with(self.s.req("POST", "/api/team/check", {}, {"X-Team-Token": ADMIN}), 401)

    def test_team_code_is_not_admin_token(self):
        self.fail_with(self.s.req("POST", "/api/admin/score", {"team": "team01", "round": "round1", "auto": 8},
                                  {"X-Admin-Token": "code-1"}), 401)

    def test_team_cannot_pick_other_team(self):
        """팀 API 는 body 에 다른 팀을 적어도 자기 팀에만 적용돼야 함."""
        self.ok(self.s.team(1, "ready", {"team": "team02", "ready": True}))
        snap = self.s.public()
        self.assertTrue(self.s.team_row("team01", snap)["scores"]["round1"]["ready"])
        self.assertFalse(self.s.team_row("team02", snap)["scores"]["round1"]["ready"])


class T02_NoLeak(Base):
    def test_public_state_hides_secrets(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        self.ok(s.team(1, "check"))
        self.ok(s.team(1, "answer", {"text": "비밀답변-A1"}))
        text = json.dumps(s.public(), ensure_ascii=False)
        for secret in ("code-1", ADMIN, "비밀답변-A1", "비밀질문-Q1", "비밀예상답-E1", "[PASS]", "fake grader",
                       "비밀문제-P1", "비밀정답안내-S1"):
            self.assertNotIn(secret, text, f"전광판 API 에 '{secret}' 가 노출됨")

    def test_team_state_hides_expected_and_others(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(2, "check")
        s.team(2, "answer", {"text": "2팀비밀답"})
        text = json.dumps(s.team_state(1), ensure_ascii=False)
        self.assertNotIn("비밀예상답-E1", text)
        self.assertNotIn("2팀비밀답", text)
        self.assertNotIn("비밀질문-Q1", text, "채점 전인데 인터뷰 질문이 보임")

    def test_pages_and_404(self):
        for path in ("/", "/team", "/admin", "/md.js"):
            r = urllib.request.urlopen(f"http://127.0.0.1:{self.s.port}{path}")
            self.assertTrue(r.headers["Content-Type"].startswith(("text/html", "text/javascript")))
        for path in ("/config.json", "/../config.json", "/static/../server.py", "/state.json"):
            self.assertEqual(self.s.req("GET", path)[0], 404, path)


class T03_Timer(Base):
    def test_lifecycle(self):
        s = self.s
        self.ok(s.admin("round/start", {"round": "round1", "duration_min": 10}))
        r1 = s.public()["rounds"][0]
        self.assertEqual(r1["status"], "running")
        self.assertAlmostEqual(r1["ends_at"] - r1["started_at"], 600, delta=1)
        self.fail_with(s.admin("round/start", {"round": "round2"}), 409, "두 라운드 동시 진행")
        self.fail_with(s.admin("round/start", {"round": "round1"}), 409, "중복 시작")
        self.ok(s.admin("round/extend", {"round": "round1", "minutes": 5}))
        self.fail_with(s.admin("round/extend", {"round": "round1", "minutes": -100}), 400, "음수 남은 시간")
        r1 = s.public()["rounds"][0]
        self.assertAlmostEqual(r1["ends_at"] - r1["started_at"], 900, delta=1)
        self.ok(s.admin("round/end", {"round": "round1"}))
        self.assertEqual(s.public()["rounds"][0]["status"], "ended")
        self.fail_with(s.admin("round/start", {"round": "round1"}), 409, "종료 후 재시작")
        self.ok(s.admin("round/reset", {"round": "round1"}))
        self.ok(s.admin("round/start", {"round": "round1"}))

    def test_auto_expire(self):
        s = self.s
        self.ok(s.admin("round/start", {"round": "round1", "duration_min": 0.02}))  # 1.2초
        time.sleep(1.5)
        self.assertEqual(s.public()["rounds"][0]["status"], "ended")
        self.fail_with(s.team(1, "check"), 409, "종료 후 채점")

    def test_bad_inputs(self):
        s = self.s
        self.fail_with(s.admin("round/start", {"round": "nope"}), 400)
        for d in (0, -1, 601, "abc", True):
            self.fail_with(s.admin("round/start", {"round": "round1", "duration_min": d}), 400, f"duration={d}")
        self.fail_with(s.admin("round/end", {"round": "round1"}), 409, "진행 전 종료")

    def test_select_round(self):
        s = self.s
        self.assertEqual(s.public()["current_round"], "round1")
        self.ok(s.admin("round/select", {"round": "round2"}))
        self.assertEqual(s.public()["current_round"], "round2")
        self.assertEqual(s.team_state(1)["round"]["id"], "round2", "팀 화면도 같은 라운드")
        s.admin("round/start", {"round": "round2"})
        self.fail_with(s.admin("round/select", {"round": "round1"}), 409, "진행 중 다른 라운드 띄우기")


class T04_Ready(Base):
    def test_ready_flow(self):
        s = self.s
        self.ok(s.team(1, "ready", {"ready": True}))
        self.ok(s.team(2, "ready", {"ready": True}))
        self.ok(s.team(2, "ready", {"ready": False}))
        self.assertEqual(s.public()["rounds"][0]["ready_count"], 1)
        self.ok(s.admin("ready", {"team": "team03", "round": "round1", "ready": True}))
        self.assertEqual(s.public()["rounds"][0]["ready_count"], 2)
        s.admin("round/start", {"round": "round1"})
        self.fail_with(s.team(4, "ready", {"ready": True}), 409, "시작 후 준비")

    def test_reset_clears_ready(self):
        s = self.s
        s.team(1, "ready", {"ready": True})
        s.admin("round/reset", {"round": "round1"})
        self.assertEqual(s.public()["rounds"][0]["ready_count"], 0)


class T05_Check(Base):
    scores = {"team02": 6.5, "team03": "fail", "team04": "slow", "team05": "hang", "team06": "over"}

    def test_before_start_rejected(self):
        self.fail_with(self.s.team(1, "check"), 409)

    def test_once_only(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        d = self.ok(s.team(1, "check"))
        self.assertEqual(d["check"]["score"], 8)
        self.assertTrue(any(l.startswith("[PASS]") for l in d["check"]["lines"]))
        self.fail_with(s.team(1, "check"), 409, "두 번째 채점")
        self.assertEqual(self.s.team_row("team01")["scores"]["round1"]["auto"], 8)

    def test_max_checks_2(self):
        s = self.s
        s.admin("round/start", {"round": "round2"})
        self.ok(s.team(1, "check"))
        self.ok(s.team(1, "check"))
        self.fail_with(s.team(1, "check"), 409, "세 번째 채점")

    def test_decimal_score(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        self.assertEqual(self.ok(s.team(2, "check"))["check"]["score"], 6.5)

    def test_grader_failures_do_not_consume(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        for n, why in ((3, "점수 없음"), (5, "시간 초과"), (6, "만점 초과")):
            self.fail_with(s.team(n, "check"), 502, why)
            st = s.team_state(n)
            self.assertEqual(st["checks_left"], 1, f"{why}: 기회가 차감됨")
            self.assertFalse(st["checking"], f"{why}: 잠금이 안 풀림")
            self.assertIsNone(self.s.team_row(f"team0{n}")["scores"]["round1"].get("auto"))
        logs = [l["msg"] for l in s.admin_state()["log"]]
        self.assertEqual(sum("[채점 오류]" in m for m in logs), 3)

    def test_double_click_only_one_runs(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        results = []
        threads = [threading.Thread(target=lambda: results.append(s.team(4, "check"))) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(r[0] for r in results)
        self.assertEqual(codes, [200, 409, 409, 409, 409], f"동시 요청 결과: {results}")
        checks = s.admin_state()
        row = self.s.team_row("team04", checks)
        self.assertEqual(len(row["scores"]["round1"]["checks"]), 1, "채점기가 두 번 이상 실행됨")

    def test_admin_force_and_reset(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(1, "check")
        s.admin("round/end", {"round": "round1"})
        d = self.ok(s.admin("check/run", {"team": "team02", "round": "round1"}), "종료 후 운영자 채점")
        self.assertTrue(d["check"]["ok"])
        self.assertEqual(self.s.team_row("team02")["scores"]["round1"]["auto"], 6.5)
        # 기회 되돌리기 → 진행 중이면 팀이 다시 요청 가능
        s.admin("round/reset", {"round": "round2"})
        s.admin("round/start", {"round": "round2"})
        s.team(1, "check"); s.team(1, "check")
        self.fail_with(s.team(1, "check"), 409)
        self.ok(s.admin("check/reset", {"team": "team01", "round": "round2"}))
        self.ok(s.team(1, "check"), "되돌린 뒤 재채점")

    def test_score_lands_on_dashboard(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(2, "check")
        row = s.team_row("team02")
        self.assertEqual(row["total"], 6.5)
        self.assertTrue(row["scores"]["round1"]["checked"])


class T06_Interview(Base):
    def test_flow(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        self.fail_with(s.team(1, "answer", {"text": "미리 답"}), 409, "채점 전 답변")
        self.assertFalse(s.team_state(1)["interview"]["open"])
        s.team(1, "check")
        st = s.team_state(1)
        self.assertTrue(st["interview"]["open"])
        self.assertEqual(st["interview"]["question"], "비밀질문-Q1")
        self.ok(s.team(1, "answer", {"text": "첫 답"}))
        self.ok(s.team(1, "answer", {"text": "고친 답"}))
        adm = s.team_row("team01", s.admin_state())
        self.assertEqual(adm["scores"]["round1"]["answer"]["text"], "고친 답")
        self.ok(s.admin("score", {"team": "team01", "round": "round1", "interview": 2}))
        self.fail_with(s.team(1, "answer", {"text": "채점 후 수정"}), 409, "채점 후 수정")
        self.assertEqual(s.team_row("team01")["total"], 10)

    def test_opens_for_everyone_after_round_end(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.admin("round/end", {"round": "round1"})
        self.assertTrue(s.team_state(3)["interview"]["open"], "채점 안 한 팀도 종료 후 인터뷰 가능")
        self.ok(s.team(3, "answer", {"text": "답"}))

    def test_answer_validation(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(1, "check")
        self.fail_with(s.team(1, "answer", {"text": "   "}), 400, "빈 답변")
        self.fail_with(s.team(1, "answer", {"text": "가" * 2001}), 400, "너무 긴 답변")


class T07_Score(Base):
    def test_validation(self):
        s = self.s
        base = {"team": "team01", "round": "round1"}
        self.fail_with(s.admin("score", {**base, "auto": 9}), 400, "만점 초과")
        self.fail_with(s.admin("score", {**base, "auto": -1}), 400, "음수")
        self.fail_with(s.admin("score", {**base, "auto": 7.3}), 400, "0.5 단위 아님")
        self.fail_with(s.admin("score", {**base, "interview": 2.5}), 400, "인터뷰 만점 초과")
        self.fail_with(s.admin("score", {**base, "auto": "abc"}), 400)
        self.fail_with(s.admin("score", {"team": "nope", "round": "round1", "auto": 1}), 400)
        self.ok(s.admin("score", {**base, "auto": 7.5, "interview": 1}))
        self.assertEqual(s.team_row("team01")["total"], 8.5)
        self.ok(s.admin("score", {**base, "auto": None}))
        self.assertEqual(s.team_row("team01")["total"], 1)

    def test_ranking_tiebreak(self):
        s = self.s
        s.admin("score", {"team": "team03", "round": "round1", "auto": 6})
        time.sleep(0.05)
        s.admin("score", {"team": "team01", "round": "round1", "auto": 6})
        time.sleep(0.05)
        s.admin("score", {"team": "team02", "round": "round1", "auto": 8})
        order = [t["id"] for t in s.public()["teams"]][:3]
        self.assertEqual(order, ["team02", "team03", "team01"], "동점이면 먼저 달성한 팀이 위")

    def test_reset_with_clear(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(1, "check")
        s.admin("round/end", {"round": "round1"})
        s.admin("round/reset", {"round": "round1", "clear_scores": True})
        self.assertEqual(s.team_row("team01")["total"], 0)
        s.admin("round/start", {"round": "round1"})
        self.ok(s.team(1, "check"), "전부 초기화 후 다시 채점 가능")


class T08_Robustness(Base):
    def test_bad_requests(self):
        s = self.s
        h = {"X-Admin-Token": ADMIN}
        self.fail_with(s.req("POST", "/api/admin/score", headers=h, raw=b"not json"), 400)
        self.fail_with(s.req("POST", "/api/admin/score", headers=h, raw=b"[1,2]"), 400)
        self.fail_with(s.req("POST", "/api/admin/score", headers=h, raw=b"x" * 70000), 413)
        self.fail_with(s.req("POST", "/api/admin/nope", {}, h), 404)
        self.fail_with(s.req("POST", "/api/other", {}), 404)

    def test_persistence_across_restart(self):
        s = self.s
        s.team(1, "ready", {"ready": True})
        s.admin("round/start", {"round": "round1"})
        s.team(2, "check")
        s.stop()
        s2 = Server(scores=self.scores, state_dir=s.dir)
        s2.start()
        try:
            self.assertEqual(s2.public()["rounds"][0]["status"], "running")
            self.assertEqual(s2.team_row("team02")["total"], 8)
            self.fail_with(s2.team(2, "check"), 409, "재시작 후에도 1회 제한 유지")
        finally:
            s2.stop()


class T085_ProblemDelivery(Base):
    def test_hidden_until_start_then_per_team(self):
        s = self.s
        self.assertIsNone(s.team_state(1)["problem"], "시작 전에 문제가 보임")
        self.assertNotIn("비밀문제-P1", json.dumps(s.team_state(1), ensure_ascii=False))
        s.admin("round/start", {"round": "round1"})
        p1, p2 = s.team_state(1)["problem"], s.team_state(2)["problem"]
        self.assertIn("비밀문제-P1", p1)
        self.assertIn("ssh -p 3001 suho1@10.9.8.7 (1팀, round1-team01)", p1, "1팀 접속 정보")
        self.assertIn("ssh -p 3002 suho1@10.9.8.7 (2팀, round1-team02)", p2, "2팀 접속 정보")
        self.assertEqual(s.team_state(3)["lab"], {"ip": "10.9.8.7", "port": "3003"})
        s.admin("round/end", {"round": "round1"})
        self.assertIsNotNone(s.team_state(1)["problem"], "종료 후에도 문제는 계속 보임")

    def test_problem_file_edits_apply_live(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        with open(os.path.join(s.dir, "docs", "problem.md"), "w", encoding="utf-8") as f:
            f.write("수정된 문제")
        self.assertEqual(s.team_state(1)["problem"], "수정된 문제")

    def test_solution_reveal_rules(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        self.assertIsNone(s.team_state(1)["solution"])
        self.fail_with(s.admin("round/reveal", {"round": "round1", "revealed": True}), 409, "진행 중 공개")
        s.team(1, "check")
        self.ok(s.team(1, "answer", {"text": "공개 전 답"}))
        s.admin("round/end", {"round": "round1"})
        self.ok(s.admin("round/reveal", {"round": "round1", "revealed": True}))
        self.assertIn("비밀정답안내-S1", s.team_state(1)["solution"])
        self.assertNotIn("비밀정답안내-S1", json.dumps(s.public(), ensure_ascii=False))
        self.fail_with(s.team(1, "answer", {"text": "정답 보고 고친 답"}), 409, "공개 후 답변 수정")
        self.fail_with(s.team(2, "answer", {"text": "정답 보고 쓴 답"}), 409, "공개 후 새 답변")
        self.ok(s.admin("round/reveal", {"round": "round1", "revealed": False}))
        self.assertIsNone(s.team_state(1)["solution"])
        s.admin("round/reveal", {"round": "round1", "revealed": True})
        s.admin("round/reset", {"round": "round1"})
        self.assertIsNone(s.team_state(1)["solution"], "초기화하면 다시 비공개")
        self.fail_with(s.admin("round/reveal", {"round": "round2", "revealed": True}), 409, "정답 문서 없는 라운드")

    def test_preview_admin_only(self):
        s = self.s
        st, d = s.req("GET", "/api/admin/problem?round=round1&kind=problem&team=team02", headers={"X-Admin-Token": ADMIN})
        self.assertEqual(st, 200)
        self.assertIn("ssh -p 3002", d["text"])
        self.fail_with(s.req("GET", "/api/admin/problem?round=round1&kind=problem"), 401)
        self.fail_with(s.req("GET", "/api/admin/problem?round=round1&kind=problem", headers={"X-Team-Token": "code-1"}), 401)


class T09_ConfigValidation(unittest.TestCase):
    def run_with(self, cfg):
        s = Server(config=cfg)
        s.port = free_port()
        p = subprocess.run([sys.executable, str(SERVER), "-c", s.cfg_path, "--state", s.state_path,
                            "--port", str(s.port)], capture_output=True, timeout=5)
        return p.returncode, (p.stdout + p.stderr).decode()

    def test_rejects_bad_configs(self):
        bad = [
            ("한글 비밀번호", make_config(admin_token="운영자")),
            ("팀 코드 중복", make_config(teams=[{"id": "a", "name": "A", "code": "same"}, {"id": "b", "name": "B", "code": "same"}])),
            ("팀 코드 = 운영자 비밀번호", make_config(teams=[{"id": "a", "name": "A", "code": ADMIN}])),
            ("이상한 팀 id", make_config(teams=[{"id": "1 팀", "name": "A", "code": "c1"}])),
            ("grader 형식", make_config(rounds=[{"id": "r1", "grader": "docker exec x"}])),
            ("score_pattern 괄호 없음", make_config(rounds=[{"id": "r1", "score_pattern": "Auto score"}])),
            ("없는 문제 파일", make_config(rounds=[{"id": "r1", "problem_file": "docs/없는파일.md"}])),
        ]
        for name, cfg in bad:
            code, out = self.run_with(cfg)
            self.assertNotEqual(code, 0, f"{name}: 잘못된 설정인데 서버가 켜짐")
            self.assertIn("[오류]", out, name)


def points_config(**round1_over):
    """round1 = 배점제(120점, 인터뷰 감점 50%, 종료 시 자동 채점) / round2 = 기존 방식(자동+인터뷰 10점)."""
    cfg = make_config()
    cfg["rounds"][0].update({"points": 120, "interview_penalty": 0.5, "auto_check_on_end": True}, **round1_over)
    return cfg


class PointsBase(Base):
    config_over = {}

    def setUp(self):
        self.s = Server(config=points_config(**self.config_over), scores=self.scores).start()

    def wait_for(self, cond, timeout=6, msg="조건"):
        end = time.time() + timeout
        while time.time() < end:
            snap = self.s.admin_state()
            if cond(snap):
                return snap
            time.sleep(0.2)
        self.fail(f"{msg}: {timeout}초 안에 이루어지지 않음")


class T10_Points(PointsBase):
    scores = {"team02": 6, "team03": 4}

    def test_round_max_and_total(self):
        snap = self.s.public()
        self.assertEqual(snap["rounds"][0]["max_round"], 120)
        self.assertEqual(snap["rounds"][1]["max_round"], 10, "배점 없는 라운드는 기존 방식(8+2)")
        self.assertEqual(snap["max_total"], 130)

    def test_proportional_score_and_penalty(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(1, "check")                       # 8/8 → 120
        s.team(2, "check")                       # 6/8 → 90
        self.assertEqual(s.team_row("team01")["total"], 120)
        self.assertEqual(s.team_row("team02")["total"], 90)
        self.ok(s.team(1, "answer", {"text": "답"}))
        self.ok(s.admin("score", {"team": "team01", "round": "round1", "penalty": True}))
        self.ok(s.admin("score", {"team": "team02", "round": "round1", "penalty": False}))
        self.assertEqual(s.team_row("team01")["total"], 60, "인터뷰 감점 50%")
        self.assertEqual(s.team_row("team02")["total"], 90, "인터뷰 통과는 감점 없음")
        st = s.team_state(1)
        self.assertEqual(st["score"]["total"], 60)
        self.assertTrue(st["score"]["penalty"])
        self.assertTrue(st["interview"]["graded"])
        self.fail_with(s.team(1, "answer", {"text": "판정 후 수정"}), 409, "판정 후 답변 수정")
        self.ok(s.admin("score", {"team": "team01", "round": "round1", "penalty": None}))
        self.assertEqual(s.team_row("team01")["total"], 120, "판정 취소하면 원래 점수")

    def test_penalty_validation(self):
        s = self.s
        base = {"team": "team01", "round": "round1"}
        self.fail_with(s.admin("score", {**base, "interview": 2}), 400, "배점제 라운드에 인터뷰 점수")
        self.fail_with(s.admin("score", {**base, "penalty": "yes"}), 400, "penalty 형식")
        self.fail_with(s.admin("score", {"team": "team01", "round": "round2", "penalty": True}), 400,
                       "기존 방식 라운드에 penalty")
        self.ok(s.admin("score", {"team": "team01", "round": "round2", "auto": 8, "interview": 2}))
        self.assertEqual(s.team_row("team01")["total"], 10, "기존 방식 라운드는 그대로")

    def test_penalty_keeps_tiebreak_time(self):
        s = self.s
        s.admin("score", {"team": "team03", "round": "round1", "auto": 8})
        time.sleep(0.05)
        s.admin("score", {"team": "team01", "round": "round1", "auto": 8})
        time.sleep(0.05)
        s.admin("score", {"team": "team03", "round": "round1", "penalty": True})
        s.admin("score", {"team": "team03", "round": "round1", "penalty": False})
        order = [t["id"] for t in s.public()["teams"]][:2]
        self.assertEqual(order, ["team03", "team01"], "인터뷰 판정을 바꿔도 먼저 달성한 팀이 위")


class T11_AllOrNothing(PointsBase):
    scores = {"team02": 7.5}
    config_over = {"scoring": "all_or_nothing"}

    def test_only_full_marks_get_points(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.team(1, "check")
        s.team(2, "check")
        self.assertEqual(s.team_row("team01")["total"], 120)
        self.assertEqual(s.team_row("team02")["total"], 0, "7.5/8 이면 0점")


class T12_AutoCheckOnEnd(PointsBase):
    scores = {"team02": 6, "team03": "fail"}

    def all_graded(self, snap):
        return all(self.s.team_row(f"team0{n}", snap)["scores"]["round1"].get("checks") for n in range(1, 7))

    def test_timeout_grades_unchecked_teams(self):
        s = self.s
        s.admin("round/start", {"round": "round1", "duration_min": 0.02})     # 1.2초
        self.ok(s.team(1, "check"), "종료 전 직접 채점")
        snap = self.wait_for(self.all_graded, msg="종료 시 자동 채점")
        t1 = self.s.team_row("team01", snap)["scores"]["round1"]
        self.assertEqual(len(t1["checks"]), 1, "이미 채점한 팀은 다시 채점하지 않음")
        self.assertFalse(t1["checks"][0]["auto_end"])
        t2 = self.s.team_row("team02", snap)["scores"]["round1"]
        self.assertEqual(t2["auto"], 6)
        self.assertTrue(t2["checks"][0]["auto_end"])
        self.assertEqual(t2["total"], 90)
        t3 = self.s.team_row("team03", snap)["scores"]["round1"]
        self.assertFalse(t3["checks"][0]["ok"], "채점기 고장은 오류로 기록")
        self.assertTrue(any("종료 시 자동 채점" in l["msg"] for l in snap["log"]))
        self.ok(s.admin("check/run", {"team": "team03", "round": "round1"}), "고장 팀은 운영자가 다시 채점 가능")

    def test_admin_end_also_grades(self):
        s = self.s
        s.admin("round/start", {"round": "round1"})
        s.admin("round/end", {"round": "round1"})
        snap = self.wait_for(self.all_graded, msg="운영자 종료 후 자동 채점")
        self.assertEqual(self.s.team_row("team04", snap)["scores"]["round1"]["auto"], 8)
        ended_at = snap["rounds"][0]["ended_at"]
        for n in (1, 4, 5, 6):
            self.assertEqual(self.s.team_row(f"team0{n}", snap)["scores"]["round1"]["updated_at"], ended_at,
                             "자동 채점은 종료 시각에 제출한 것으로 기록(동점 순위가 우연에 좌우되지 않게)")
        order = [t["id"] for t in snap["teams"] if t["total"] == 120]
        self.assertEqual(order, ["team01", "team04", "team05", "team06"], "자동 채점 동점은 순서가 일정")

    def test_rounds_without_flag_are_not_auto_graded(self):
        s = self.s
        s.admin("round/start", {"round": "round2"})
        s.admin("round/end", {"round": "round2"})
        time.sleep(1.5)
        snap = s.admin_state()
        self.assertFalse(any(self.s.team_row(f"team0{n}", snap)["scores"]["round2"].get("checks")
                             for n in range(1, 7)), "auto_check_on_end 없는 라운드가 자동 채점됨")

    def test_round_ending_while_server_down_is_still_graded(self):
        s = self.s
        s.admin("round/start", {"round": "round1", "duration_min": 0.02})
        s.stop()                                   # 끝나기 전에 서버가 꺼짐
        time.sleep(1.5)                            # 꺼져 있는 동안 시간 종료
        s2 = Server(config=points_config(), scores=self.scores, state_dir=s.dir)
        s2.start()
        try:
            self.s = s2
            self.wait_for(self.all_graded, msg="재시작 후 자동 채점")
        finally:
            s2.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
