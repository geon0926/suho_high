#!/usr/bin/env python3
"""충북 고등학교 방어교육 - 중앙서버

파이썬 3.8+ 기본 라이브러리만 사용합니다(추가 설치 없음).

실행:  python3 server.py                 (config.json 사용)
       python3 server.py -c 다른설정.json --state 다른상태.json

페이지:
  /        전광판(타이머 + 팀 점수) - 프로젝터용, 읽기 전용
  /team    학생팀 페이지 - 준비 완료(Ready), 채점 요청(Check), 인터뷰 답변 (팀 코드 필요)
  /admin   운영자 페이지 - 라운드 진행, 점수·인터뷰 채점 (운영자 비밀번호 필요)

API 목록은 README.md 를 보세요.
"""

import argparse
import hmac
import json
import os
import re
import subprocess
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_BODY = 64 * 1024
LOG_KEEP = 300
ANSWER_MAX = 2000
OUTPUT_LINES = 40

PAGES = {
    "/": "index.html", "/index.html": "index.html",
    "/admin": "admin.html", "/admin.html": "admin.html",
    "/team": "team.html", "/team.html": "team.html",
}
SCRIPTS = {"/md.js": "md.js"}
DEFAULT_PATTERN = r"Auto score:\s*([0-9]+(?:\.[0-9]+)?)"
SCORING_MODES = ("proportional", "all_or_nothing")
TICK_SEC = 0.5          # 라운드 자동 종료·종료 시 자동 채점을 확인하는 간격


def round_max(cfg):
    """라운드 만점. points 가 있으면 그 값(배점제), 없으면 자동+인터뷰 만점(기존 방식)."""
    if cfg.get("points") is not None:
        return float(cfg["points"])
    return float(cfg.get("max_auto", 8)) + float(cfg.get("max_interview", 2))


def round_total(cfg, entry):
    """저장된 점수(entry)로 라운드 점수를 계산합니다. 점수가 없으면 None.

    배점제(points 설정):  자동채점 비율 × 배점 (all_or_nothing 이면 만점일 때만 배점 전부)
                          인터뷰 감점(penalty=true)이면 interview_penalty 비율만큼 깎음 (기본 50%)
    기존 방식:             자동채점 + 인터뷰 점수
    """
    if not entry:
        return None
    if cfg.get("points") is None:
        return entry.get("auto", 0) + entry.get("interview", 0)
    auto = entry.get("auto")
    if auto is None:
        return 0.0
    points, max_auto = float(cfg["points"]), float(cfg.get("max_auto", 8))
    if cfg.get("scoring", "proportional") == "all_or_nothing":
        earned = points if auto >= max_auto else 0.0
    else:
        earned = points * auto / max_auto
    if entry.get("penalty"):
        earned *= 1 - float(cfg.get("interview_penalty", 0.5))
    return round(earned, 2)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _number(value, name):
    if isinstance(value, bool):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} 값이 숫자가 아닙니다.")
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} 값이 숫자가 아닙니다.")
    if n != n or n in (float("inf"), float("-inf")):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} 값이 올바르지 않습니다.")
    return n


def validate_config(config, base_dir=Path(".")):
    """설정 실수를 서버 시작 전에 잡습니다. (오류 목록, 경고 목록)"""
    errors, warnings = [], []

    def ascii_secret(value, label):
        value = str(value or "")
        if not value or not value.isascii() or not value.isprintable() or " " in value:
            errors.append(f"{label} 는 공백 없는 영문·숫자·기호로 정하세요(한글 불가).")
        elif value.startswith("CHANGE-ME"):
            warnings.append(f"{label} 를 실제 값으로 바꾸세요.")

    ascii_secret(config.get("admin_token"), "admin_token")
    ids, codes = set(), set()
    for t in config.get("teams", []):
        tid = t.get("id")
        if not tid or not re.fullmatch(r"[A-Za-z0-9_-]+", tid):
            errors.append(f"팀 id '{tid}' 는 영문·숫자·_·- 로만 정하세요.")
        if tid in ids:
            errors.append(f"팀 id '{tid}' 가 중복됩니다.")
        ids.add(tid)
        ascii_secret(t.get("code"), f"팀 {tid} 의 code")
        if t.get("code") in codes:
            errors.append(f"팀 {tid} 의 code 가 다른 팀과 같습니다.")
        if t.get("code") == config.get("admin_token"):
            errors.append(f"팀 {tid} 의 code 가 admin_token 과 같습니다.")
        codes.add(t.get("code"))
    rids = set()
    for r in config.get("rounds", []):
        rid = r.get("id")
        if not rid or not re.fullmatch(r"[A-Za-z0-9_-]+", rid):
            errors.append(f"라운드 id '{rid}' 는 영문·숫자·_·- 로만 정하세요.")
        if rid in rids:
            errors.append(f"라운드 id '{rid}' 가 중복됩니다.")
        rids.add(rid)
        g = r.get("grader")
        if g is not None and (not isinstance(g, list) or not g or not all(isinstance(x, str) for x in g)):
            errors.append(f"라운드 {rid} 의 grader 는 [\"명령\", \"인자\", ...] 형태의 목록이어야 합니다.")
        for key in ("problem_file", "solution_file"):
            if r.get(key) and not (base_dir / r[key]).is_file():
                errors.append(f"라운드 {rid} 의 {key} 파일이 없습니다: {base_dir / r[key]}")
        if r.get("points") is not None:
            p = r["points"]
            if isinstance(p, bool) or not isinstance(p, (int, float)) or p <= 0:
                errors.append(f"라운드 {rid} 의 points(배점)는 0보다 큰 숫자여야 합니다.")
        if r.get("scoring", "proportional") not in SCORING_MODES:
            errors.append(f"라운드 {rid} 의 scoring 은 {' 또는 '.join(SCORING_MODES)} 입니다.")
        ip = r.get("interview_penalty", 0.5)
        if isinstance(ip, bool) or not isinstance(ip, (int, float)) or not 0 <= ip <= 1:
            errors.append(f"라운드 {rid} 의 interview_penalty(감점 비율)는 0~1 사이 숫자입니다(0.5 = 50%).")
        if not isinstance(r.get("auto_check_on_end", False), bool):
            errors.append(f"라운드 {rid} 의 auto_check_on_end 는 true 또는 false 입니다.")
        if r.get("auto_check_on_end") and not r.get("grader"):
            errors.append(f"라운드 {rid} 는 auto_check_on_end 를 쓰려면 grader 가 필요합니다.")
        try:
            pat = re.compile(r.get("score_pattern", DEFAULT_PATTERN))
            if pat.groups < 1:
                errors.append(f"라운드 {rid} 의 score_pattern 에 점수를 잡는 괄호 ( ) 가 필요합니다.")
        except re.error as e:
            errors.append(f"라운드 {rid} 의 score_pattern 이 잘못됐습니다: {e}")
    if not ids:
        errors.append("teams 가 비어 있습니다.")
    if not rids:
        errors.append("rounds 가 비어 있습니다.")
    return errors, warnings


class Store:
    """대회 상태를 메모리에 두고 state.json 에 저장합니다."""

    def __init__(self, config, state_path, base_dir=Path(".")):
        self.config = config
        self.base_dir = Path(base_dir)
        self.state_path = Path(state_path)
        self.lock = threading.Lock()
        self.teams = {t["id"]: t for t in config["teams"]}
        self.rounds = {r["id"]: r for r in config["rounds"]}
        self.pending_auto = []      # 종료 시 자동 채점 대기열 [(팀, 라운드)]
        self.state = self._load()
        # 서버가 꺼져 있는 동안 끝난 라운드도 자동 채점이 빠지지 않게 합니다.
        with self.lock:
            self._refresh(time.time())
            for rid, r in self.state["rounds"].items():
                if r["status"] == "ended":
                    self._queue_auto_checks(rid)
            self._save()

    # ---------- 저장/불러오기 ----------
    @staticmethod
    def _empty_round():
        return {"status": "ready", "started_at": None, "ends_at": None, "ended_at": None, "revealed": False}

    def _load(self):
        state = {"rounds": {}, "scores": {}, "progress": {}, "log": [], "active": None}
        if self.state_path.exists():
            with self.state_path.open(encoding="utf-8") as f:
                state.update(json.load(f))
        for rid in self.rounds:
            state["rounds"].setdefault(rid, self._empty_round())
            state["rounds"][rid].setdefault("revealed", False)
        for tid in self.teams:
            state["scores"].setdefault(tid, {})
            state["progress"].setdefault(tid, {})
            for p in state["progress"][tid].values():
                p["checking"] = False   # 채점 도중 서버가 꺼졌던 경우 잠금 해제
        return state

    def _save(self):
        tmp = self.state_path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.state_path)

    def _log(self, message):
        self.state["log"].append({"at": time.time(), "msg": message})
        del self.state["log"][:-LOG_KEEP]

    # ---------- 공통 도우미 ----------
    def _rt(self, rid):
        return self.rounds[rid].get("title", rid)

    def _tn(self, tid):
        return self.teams[tid].get("name", tid)

    def _get_round(self, rid):
        if rid not in self.rounds:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"없는 라운드입니다: {rid}")
        return self.state["rounds"][rid]

    def _check_team(self, tid):
        if tid not in self.teams:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"없는 팀입니다: {tid}")

    def _prog(self, tid, rid):
        return self.state["progress"][tid].setdefault(
            rid, {"ready_at": None, "checks": [], "checking": False, "answer": None})

    def _ok_checks(self, tid, rid):
        p = self.state["progress"][tid].get(rid)
        return [c for c in (p or {}).get("checks", []) if c.get("ok")]

    def _refresh(self, now):
        """시간이 다 된 라운드를 자동으로 종료합니다."""
        changed = False
        for rid, r in self.state["rounds"].items():
            if r["status"] == "running" and r["ends_at"] is not None and now >= r["ends_at"]:
                r["status"] = "ended"
                r["ended_at"] = r["ends_at"]
                self._log(f"{self._rt(rid)} 시간 종료(자동)")
                self._queue_auto_checks(rid)
                changed = True
        if changed:
            self._save()

    def _queue_auto_checks(self, rid):
        """종료된 라운드에서 아직 채점하지 않은 팀을 자동 채점 대기열에 넣습니다(auto_check_on_end).

        라운드당 한 번만 넣습니다(auto_checked 표시). 실제 채점은 tick() 이 잠금 밖에서 실행합니다.
        """
        cfg, r = self.rounds[rid], self.state["rounds"][rid]
        if not cfg.get("auto_check_on_end") or r.get("auto_checked"):
            return
        r["auto_checked"] = True
        todo = [tid for tid in self.teams if not self._ok_checks(tid, rid)]
        self.pending_auto.extend((tid, rid) for tid in todo)
        self._log(f"{self._rt(rid)} 종료 시 자동 채점: {len(todo)}팀" if todo
                  else f"{self._rt(rid)} 종료 시 자동 채점: 모든 팀이 이미 채점함")

    def tick(self):
        """백그라운드에서 주기적으로 호출: 시간 종료 처리 + 종료 시 자동 채점 실행."""
        with self.lock:
            self._refresh(time.time())
            todo, self.pending_auto = self.pending_auto, []
        for tid, rid in todo:
            threading.Thread(target=self._auto_check, args=(tid, rid), daemon=True).start()

    def _auto_check(self, tid, rid):
        try:
            self.run_check(tid, rid, auto=True)
        except Exception as e:  # 어떤 경우에도 백그라운드 작업은 멈추지 않게
            with self.lock:
                self._log(f"[채점 오류] {self._tn(tid)} · {self._rt(rid)} 종료 시 자동 채점 실패: {e}")
                self._save()

    def _current_round(self):
        """지금 보여줄 라운드: 진행 중 > 운영자가 띄운 라운드 > 첫 라운드."""
        rs = self.state["rounds"]
        running = [rid for rid in self.rounds if rs[rid]["status"] == "running"]
        if running:
            return running[0]
        if self.state.get("active") in self.rounds:
            return self.state["active"]
        return next(iter(self.rounds))

    def select_round(self, rid):
        with self.lock:
            self._refresh(time.time())
            self._get_round(rid)
            running = [x for x, v in self.state["rounds"].items() if v["status"] == "running"]
            if running and running[0] != rid:
                raise ApiError(HTTPStatus.CONFLICT, f"진행 중인 라운드가 있습니다: {self._rt(running[0])}")
            self.state["active"] = rid
            self._log(f"화면에 {self._rt(rid)} 표시")
            self._save()

    def _interview_open(self, tid, rid):
        q = (self.rounds[rid].get("interview") or {}).get("question")
        if not q:
            return False
        return bool(self._ok_checks(tid, rid)) or self.state["rounds"][rid]["status"] == "ended"

    # ---------- 문제 전달 ----------
    def _lab_info(self, tid):
        lab = self.config.get("lab") or {}
        idx = list(self.teams).index(tid) + 1
        return {"ip": str(lab.get("ip", "실습서버IP")), "port": str(int(lab.get("ssh_port_base", 2200)) + idx)}

    def _container(self, tid, rid):
        name = self.teams[tid].get("container") or self.config.get("container_name", "{round}-{team}")
        return name.replace("{round}", rid).replace("{team}", tid)

    def _doc(self, rid, key, tid):
        """문제/정답 안내 문서를 읽어 팀별 값({port} 등)을 채웁니다. 매번 파일을 읽으므로 고치면 바로 반영."""
        rel = self.rounds[rid].get(key)
        if not rel:
            return None
        try:
            text = (self.base_dir / rel).read_text(encoding="utf-8")
        except OSError as e:
            self._log(f"[문서 오류] {self._rt(rid)} {key}: {e}")
            return f"(문서를 읽을 수 없습니다. 운영자에게 알려주세요.)"
        lab = self._lab_info(tid)
        values = {"{team}": tid, "{team_name}": self._tn(tid), "{round}": rid,
                  "{container}": self._container(tid, rid), "{ip}": lab["ip"], "{port}": lab["port"]}
        for k, v in values.items():
            text = text.replace(k, v)
        return text

    def reveal_solution(self, rid, revealed):
        with self.lock:
            self._refresh(time.time())
            r = self._get_round(rid)
            if not self.rounds[rid].get("solution_file"):
                raise ApiError(HTTPStatus.CONFLICT, "이 라운드에는 정답 안내 문서(solution_file)가 없습니다.")
            if revealed and r["status"] != "ended":
                raise ApiError(HTTPStatus.CONFLICT, "정답 안내는 라운드가 종료된 뒤에 공개할 수 있습니다.")
            r["revealed"] = bool(revealed)
            self._log(f"{self._rt(rid)} 정답 안내 {'공개' if revealed else '비공개로 전환'}")
            self._save()

    def preview_doc(self, rid, kind, tid=None):
        with self.lock:
            self._get_round(rid)
            tid = tid if tid in self.teams else next(iter(self.teams))
            key = {"problem": "problem_file", "solution": "solution_file"}.get(kind)
            if not key:
                raise ApiError(HTTPStatus.BAD_REQUEST, "kind 는 problem 또는 solution 입니다.")
            return {"text": self._doc(rid, key, tid), "team": tid}

    def team_by_code(self, code):
        code = (code or "").encode("utf-8")
        found = None
        for tid, t in self.teams.items():
            if hmac.compare_digest(code, str(t.get("code", "")).encode("utf-8")):
                found = tid
        return found

    def current_round(self):
        with self.lock:
            self._refresh(time.time())
            return self._current_round()

    # ---------- 라운드 진행 ----------
    def start_round(self, rid, duration_min=None):
        with self.lock:
            now = time.time()
            self._refresh(now)
            r = self._get_round(rid)
            others = [x for x, v in self.state["rounds"].items() if x != rid and v["status"] == "running"]
            if others:
                raise ApiError(HTTPStatus.CONFLICT, f"이미 진행 중인 라운드가 있습니다: {self._rt(others[0])}")
            if r["status"] == "running":
                raise ApiError(HTTPStatus.CONFLICT, "이미 진행 중입니다.")
            if r["status"] == "ended":
                raise ApiError(HTTPStatus.CONFLICT, "종료된 라운드입니다. 다시 하려면 먼저 초기화하세요.")
            minutes = _number(duration_min if duration_min is not None
                              else self.rounds[rid].get("duration_min", 30), "duration_min")
            if not 0 < minutes <= 600:
                raise ApiError(HTTPStatus.BAD_REQUEST, "진행 시간은 0분 초과 600분 이하로 입력하세요.")
            r.update(status="running", started_at=now, ends_at=now + minutes * 60, ended_at=None)
            self.state["active"] = rid
            ready = sum(1 for tid in self.teams if self._prog(tid, rid)["ready_at"])
            self._log(f"{self._rt(rid)} 시작 ({minutes:g}분, 준비 완료 {ready}/{len(self.teams)}팀)")
            self._save()

    def end_round(self, rid):
        with self.lock:
            now = time.time()
            self._refresh(now)
            r = self._get_round(rid)
            if r["status"] != "running":
                raise ApiError(HTTPStatus.CONFLICT, "진행 중인 라운드가 아닙니다.")
            r.update(status="ended", ended_at=now)
            self._log(f"{self._rt(rid)} 종료(운영자)")
            self._queue_auto_checks(rid)
            self._save()

    def extend_round(self, rid, minutes):
        with self.lock:
            now = time.time()
            self._refresh(now)
            r = self._get_round(rid)
            if r["status"] != "running":
                raise ApiError(HTTPStatus.CONFLICT, "진행 중인 라운드만 시간을 바꿀 수 있습니다.")
            minutes = _number(minutes, "minutes")
            new_end = r["ends_at"] + minutes * 60
            if new_end <= now:
                raise ApiError(HTTPStatus.BAD_REQUEST, "줄인 뒤 남은 시간이 0 이하가 됩니다.")
            r["ends_at"] = new_end
            self._log(f"{self._rt(rid)} 시간 {'연장' if minutes >= 0 else '단축'} {abs(minutes):g}분")
            self._save()

    def reset_round(self, rid, clear_scores=False):
        with self.lock:
            self._get_round(rid)
            if any(self.state["progress"][tid].get(rid, {}).get("checking") for tid in self.teams):
                raise ApiError(HTTPStatus.CONFLICT, "채점이 진행 중인 팀이 있습니다. 잠시 후 다시 하세요.")
            self.state["rounds"][rid] = self._empty_round()
            self.pending_auto = [x for x in self.pending_auto if x[1] != rid]
            for tid in self.teams:
                p = self.state["progress"][tid].get(rid)
                if p:
                    p["ready_at"] = None
                if clear_scores:
                    self.state["scores"][tid].pop(rid, None)
                    self.state["progress"][tid].pop(rid, None)
            self._log(f"{self._rt(rid)} 초기화" + (" (점수·채점·인터뷰 답변 삭제)" if clear_scores else " (준비 상태만 해제)"))
            self._save()

    # ---------- Ready ----------
    def set_ready(self, tid, rid, ready, by_admin=False):
        with self.lock:
            self._check_team(tid)
            r = self._get_round(rid)
            if r["status"] != "ready":
                raise ApiError(HTTPStatus.CONFLICT, "준비 완료는 라운드 시작 전에만 할 수 있습니다.")
            p = self._prog(tid, rid)
            p["ready_at"] = time.time() if ready else None
            who = "운영자" if by_admin else "팀"
            self._log(f"{self._tn(tid)} · {self._rt(rid)} 준비 {'완료' if ready else '취소'} ({who})")
            self._save()

    # ---------- Check (채점) ----------
    def reserve_check(self, tid, rid, force=False, auto=False):
        """채점 기회를 먼저 잡아둡니다(동시에 두 번 누르는 것 방지). 실패하면 ApiError.

        auto=True (종료 시 자동 채점): 라운드가 종료 상태이고, 그 팀이 아직 채점하지 않았을 때만 실행.
        조건이 안 맞으면 오류 대신 None 을 돌려줍니다(이미 채점한 팀은 건너뜀).
        """
        with self.lock:
            now = time.time()
            self._refresh(now)
            self._check_team(tid)
            r = self._get_round(rid)
            cfg = self.rounds[rid]
            p = self._prog(tid, rid)
            if auto:
                if r["status"] != "ended" or p["checking"] or self._ok_checks(tid, rid) or not cfg.get("grader"):
                    return None
                force = True
            if p["checking"]:
                raise ApiError(HTTPStatus.CONFLICT, "이미 채점 중입니다. 잠시 기다리세요.")
            if not cfg.get("grader"):
                raise ApiError(HTTPStatus.CONFLICT, "이 라운드에는 채점기가 설정되지 않았습니다.")
            if not force:
                if r["status"] != "running":
                    raise ApiError(HTTPStatus.CONFLICT,
                                   "라운드가 아직 시작되지 않았습니다." if r["status"] == "ready" else "라운드가 종료되어 채점할 수 없습니다.")
                limit = int(cfg.get("max_checks", 1))
                if len(self._ok_checks(tid, rid)) >= limit:
                    raise ApiError(HTTPStatus.CONFLICT, f"채점은 {limit}회만 할 수 있습니다. 이미 사용했습니다.")
            p["checking"] = True
            self._save()
            container = self.teams[tid].get("container") or self.config.get("container_name", "{round}-{team}")
            container = container.replace("{round}", rid).replace("{team}", tid)
            cmd = [part.replace("{container}", container).replace("{round}", rid).replace("{team}", tid)
                   for part in cfg["grader"]]
            return {"cmd": cmd, "requested_at": now, "force": force and not auto, "auto": auto}

    def finish_check(self, tid, rid, ticket, result):
        with self.lock:
            p = self._prog(tid, rid)
            p["checking"] = False
            auto = ticket.get("auto", False)
            record = {"at": ticket["requested_at"], "ok": result["ok"], "score": result.get("score"),
                      "lines": result.get("lines", []), "by_admin": ticket["force"], "auto_end": auto}
            if not result["ok"]:
                record["error"] = result.get("error", "")
            p["checks"].append(record)
            who = " (운영자 실행)" if ticket["force"] else " (종료 시 자동 채점)" if auto else ""
            if result["ok"]:
                entry = dict(self.state["scores"][tid].get(rid, {}))
                entry["auto"] = result["score"]
                # 종료 시 자동 채점은 '라운드 종료 시각'에 제출한 것으로 봅니다.
                # (채점이 끝난 순서는 우연이므로 동점 순위에 쓰지 않음 → 스스로 제출한 팀이 동점일 때 위)
                ended_at = self.state["rounds"][rid].get("ended_at")
                entry["updated_at"] = ended_at if auto and ended_at else time.time()
                self.state["scores"][tid][rid] = entry
                self._log(f"{self._tn(tid)} · {self._rt(rid)} 채점 {result['score']:g}점" + who)
            else:
                self._log(f"[채점 오류] {self._tn(tid)} · {self._rt(rid)}{who}: {result.get('error', '')}"
                          " (기회는 차감되지 않음)")
            self._save()
            return record

    def run_check(self, tid, rid, force=False, auto=False):
        ticket = self.reserve_check(tid, rid, force, auto)
        if ticket is None:       # 종료 시 자동 채점에서 건너뛴 팀(이미 채점함 등)
            return None
        try:
            result = run_grader(ticket["cmd"], self.rounds[rid], float(self.config.get("grader_timeout_sec", 60)))
        except Exception as e:  # 어떤 경우에도 잠금은 풀어야 함
            result = {"ok": False, "error": f"채점기 실행 중 예외: {e}"}
        return self.finish_check(tid, rid, ticket, result)

    def reset_checks(self, tid, rid):
        with self.lock:
            self._check_team(tid)
            self._get_round(rid)
            p = self._prog(tid, rid)
            if p["checking"]:
                raise ApiError(HTTPStatus.CONFLICT, "채점 중에는 되돌릴 수 없습니다.")
            n = len(p["checks"])
            p["checks"] = []
            self._log(f"{self._tn(tid)} · {self._rt(rid)} 채점 기회 되돌림 (기록 {n}건 삭제, 점수는 유지)")
            self._save()

    # ---------- 인터뷰 ----------
    def submit_answer(self, tid, rid, text):
        with self.lock:
            self._refresh(time.time())
            self._check_team(tid)
            self._get_round(rid)
            text = str(text or "").strip()
            if not text:
                raise ApiError(HTTPStatus.BAD_REQUEST, "답변을 입력하세요.")
            if len(text) > ANSWER_MAX:
                raise ApiError(HTTPStatus.BAD_REQUEST, f"답변은 {ANSWER_MAX}자 이하로 입력하세요.")
            if not self._interview_open(tid, rid):
                raise ApiError(HTTPStatus.CONFLICT, "채점(Check)을 마친 뒤에 인터뷰가 열립니다.")
            done = self.state["scores"][tid].get(rid, {})
            if "interview" in done or "penalty" in done:
                raise ApiError(HTTPStatus.CONFLICT, "이미 인터뷰 채점이 끝나 답변을 바꿀 수 없습니다.")
            if self.state["rounds"][rid].get("revealed"):
                raise ApiError(HTTPStatus.CONFLICT, "정답 안내가 공개되어 더 이상 답변할 수 없습니다.")
            p = self._prog(tid, rid)
            first = p["answer"] is None
            p["answer"] = {"text": text, "at": time.time()}
            self._log(f"{self._tn(tid)} · {self._rt(rid)} 인터뷰 답변 {'제출' if first else '수정'}")
            self._save()

    # ---------- 점수 (운영자 직접 입력) ----------
    def set_score(self, tid, rid, data):
        with self.lock:
            self._check_team(tid)
            self._get_round(rid)
            cfg = self.rounds[rid]
            points_mode = cfg.get("points") is not None
            if points_mode and data.get("interview") not in (None, ""):
                raise ApiError(HTTPStatus.BAD_REQUEST,
                               "이 라운드는 인터뷰 감점제입니다. interview 점수 대신 penalty(true/false)를 보내세요.")
            if not points_mode and "penalty" in data:
                raise ApiError(HTTPStatus.BAD_REQUEST, "penalty(인터뷰 감점)는 배점(points)을 쓰는 라운드에서만 씁니다.")
            limits = {"auto": cfg.get("max_auto", 8), "interview": cfg.get("max_interview", 2)}
            entry = dict(self.state["scores"][tid].get(rid, {}))
            changes, score_changed = [], False
            for key, label in (("auto", "자동채점"), ("interview", "인터뷰")):
                if key not in data:
                    continue
                value = data[key]
                if value is None or value == "":
                    if key in entry:
                        entry.pop(key)
                        changes.append(f"{label} 삭제")
                        score_changed = True
                    continue
                value = _number(value, key)
                if not 0 <= value <= limits[key]:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"{label} 점수는 0~{limits[key]:g}점입니다.")
                if round(value * 2) != value * 2:
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"{label} 점수는 0.5점 단위로 입력하세요.")
                if entry.get(key) != value:
                    entry[key] = value
                    changes.append(f"{label} {value:g}")
                    score_changed = True
            if "penalty" in data:
                value = data["penalty"]
                ratio = float(cfg.get("interview_penalty", 0.5))
                if value is None:
                    if "penalty" in entry:
                        entry.pop("penalty")
                        changes.append("인터뷰 판정 취소")
                elif isinstance(value, bool):
                    if entry.get("penalty") is not value:
                        entry["penalty"] = value
                        changes.append(f"인터뷰 감점 {ratio * 100:g}% 적용" if value else "인터뷰 통과(감점 없음)")
                else:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "penalty 는 true(감점) / false(통과) / null(판정 취소) 중 하나입니다.")
            if not changes:
                return False
            # 동점 순위는 '그 점수에 먼저 도달한 시각' 기준이라, 인터뷰 판정만 바꾼 경우에는 시각을 그대로 둡니다.
            if score_changed or "updated_at" not in entry:
                entry["updated_at"] = time.time()
            if "auto" not in entry and "interview" not in entry and "penalty" not in entry:
                self.state["scores"][tid].pop(rid, None)
            else:
                self.state["scores"][tid][rid] = entry
            self._log(f"{self._tn(tid)} · {self._rt(rid)} 점수 입력(운영자): " + ", ".join(changes))
            self._save()
            return True

    # ---------- 화면용 상태 ----------
    def _ranked_teams(self):
        teams = []
        for tid, cfg in self.teams.items():
            per, total, last = {}, 0, 0
            for rid in self.rounds:
                e = self.state["scores"][tid].get(rid)
                p = self.state["progress"][tid].get(rid) or {}
                item = {"ready": bool(p.get("ready_at")), "checked": bool(self._ok_checks(tid, rid)),
                        "checking": bool(p.get("checking")), "answered": bool(p.get("answer"))}
                if e:
                    s = round_total(self.rounds[rid], e)
                    item.update(auto=e.get("auto"), interview=e.get("interview"), penalty=e.get("penalty"),
                                total=s, updated_at=e.get("updated_at"))
                    total += s
                    last = max(last, e.get("updated_at") or 0)
                per[rid] = item
            teams.append({"id": tid, "name": cfg.get("name", tid), "scores": per,
                          "total": round(total, 2), "last_update": last})
        # 총점 높은 순, 같으면 마지막 점수 반영이 빠른 팀이 위
        teams.sort(key=lambda t: (-t["total"], t["last_update"] or float("inf"), t["id"]))
        for i, t in enumerate(teams, 1):
            t["rank"] = i
        return teams

    def _public_rounds(self):
        out = []
        for rid, cfg in self.rounds.items():
            st = self.state["rounds"][rid]
            out.append({
                "id": rid, "title": cfg.get("title", rid),
                "duration_min": cfg.get("duration_min", 30),
                "max_auto": cfg.get("max_auto", 8), "max_interview": cfg.get("max_interview", 2),
                "points": cfg.get("points"), "max_round": round_max(cfg),
                "scoring": cfg.get("scoring", "proportional"),
                "interview_penalty": cfg.get("interview_penalty", 0.5),
                "auto_check_on_end": bool(cfg.get("auto_check_on_end")),
                "max_checks": int(cfg.get("max_checks", 1)),
                "ready_count": sum(1 for tid in self.teams
                                   if (self.state["progress"][tid].get(rid) or {}).get("ready_at")),
                **st,
            })
        return out

    def snapshot(self):
        """누구나 보는 전광판 정보. 인터뷰 답변·채점 출력·팀 코드는 넣지 않습니다."""
        with self.lock:
            now = time.time()
            self._refresh(now)
            rounds = self._public_rounds()
            return {
                "title": self.config.get("title", "대시보드"),
                "server_time": now,
                "current_round": self._current_round(),
                "rounds": rounds,
                "teams": self._ranked_teams(),
                "team_count": len(self.teams),
                "max_total": sum(r["max_round"] for r in rounds),
            }

    def admin_snapshot(self):
        snap = self.snapshot()
        with self.lock:
            for r in snap["rounds"]:
                cfg = self.rounds[r["id"]]
                r["interview"] = cfg.get("interview") or {}
                r["has_grader"] = bool(cfg.get("grader"))
                r["has_problem"] = bool(cfg.get("problem_file"))
                r["has_solution"] = bool(cfg.get("solution_file"))
            for t in snap["teams"]:
                for rid, item in t["scores"].items():
                    p = self.state["progress"][t["id"]].get(rid) or {}
                    item["checks"] = p.get("checks", [])
                    item["answer"] = p.get("answer")
            snap["log"] = list(reversed(self.state["log"][-60:]))
        return snap

    def team_snapshot(self, tid):
        with self.lock:
            now = time.time()
            self._refresh(now)
            rid = self._current_round()
            cfg = self.rounds[rid]
            r = self.state["rounds"][rid]
            p = self.state["progress"][tid].get(rid) or {}
            limit = int(cfg.get("max_checks", 1))
            used = len(self._ok_checks(tid, rid))
            detail = cfg.get("show_check_detail", True)
            checks = [{"at": c["at"], "ok": c["ok"], "score": c.get("score"), "auto_end": c.get("auto_end", False),
                       "lines": c.get("lines", []) if detail else []} for c in p.get("checks", [])]
            score = self.state["scores"][tid].get(rid, {})
            iv = cfg.get("interview") or {}
            open_ = self._interview_open(tid, rid)
            ranked = self._ranked_teams()
            me = next(t for t in ranked if t["id"] == tid)
            return {
                "title": self.config.get("title", "대시보드"),
                "server_time": now,
                "team": {"id": tid, "name": self._tn(tid), "rank": me["rank"], "total": me["total"],
                         "team_count": len(self.teams)},
                "round": {"id": rid, "title": cfg.get("title", rid), "duration_min": cfg.get("duration_min", 30),
                          "max_auto": cfg.get("max_auto", 8), "max_interview": cfg.get("max_interview", 2),
                          "points": cfg.get("points"), "max_round": round_max(cfg),
                          "interview_penalty": cfg.get("interview_penalty", 0.5),
                          "auto_check_on_end": bool(cfg.get("auto_check_on_end")), **r},
                "ready": bool(p.get("ready_at")),
                "ready_count": sum(1 for x in self.teams if (self.state["progress"][x].get(rid) or {}).get("ready_at")),
                "team_count": len(self.teams),
                "checking": bool(p.get("checking")),
                "checks": checks,
                "checks_left": max(0, limit - used),
                "max_checks": limit,
                "can_check": r["status"] == "running" and used < limit and not p.get("checking") and bool(cfg.get("grader")),
                "score": {"auto": score.get("auto"), "interview": score.get("interview"),
                          "penalty": score.get("penalty"), "total": round_total(cfg, score)},
                "problem": self._doc(rid, "problem_file", tid) if r["status"] in ("running", "ended") else None,
                "solution": self._doc(rid, "solution_file", tid) if r.get("revealed") else None,
                "lab": self._lab_info(tid),
                "interview": {
                    "open": open_,
                    "question": iv.get("question") if open_ else None,
                    "answer": p.get("answer"),
                    "graded": "interview" in score or "penalty" in score,
                },
            }


def run_grader(cmd, round_cfg, timeout):
    """채점기를 실행하고 출력에서 점수를 찾습니다. 셸을 거치지 않습니다."""
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return {"ok": False, "error": f"채점 명령을 찾을 수 없습니다: {cmd[0]}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"채점기가 {timeout:g}초 안에 끝나지 않았습니다."}
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    lines = [ln[:300] for ln in out.splitlines() if ln.strip()][:OUTPUT_LINES]
    matches = re.findall(round_cfg.get("score_pattern", DEFAULT_PATTERN), out)
    if not matches:
        detail = (err.strip() or out.strip() or f"종료 코드 {proc.returncode}")[:300]
        return {"ok": False, "error": f"출력에서 점수를 찾지 못했습니다: {detail}", "lines": lines}
    m = matches[-1]
    try:
        score = float(m[0] if isinstance(m, tuple) else m)
    except ValueError:
        return {"ok": False, "error": f"점수 형식이 이상합니다: {m}", "lines": lines}
    max_auto = round_cfg.get("max_auto", 8)
    if not 0 <= score <= max_auto:
        return {"ok": False, "error": f"점수 {score:g} 가 만점 {max_auto:g} 범위를 벗어났습니다.", "lines": lines}
    return {"ok": True, "score": score, "lines": lines}


def make_handler(store, admin_token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SuhoCentral/1.1"

        def log_message(self, fmt, *args):
            if "/state" in self.path:
                return  # 화면 폴링 로그는 생략
            super().log_message(fmt, *args)

        # ----- 응답 -----
        def _send(self, status, body, ctype):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status, obj):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ApiError(HTTPStatus.BAD_REQUEST, "Content-Length 가 올바르지 않습니다.")
            if length < 0 or length > MAX_BODY:
                raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "요청이 너무 큽니다.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ApiError(HTTPStatus.BAD_REQUEST, "JSON 형식이 아닙니다.")
            if not isinstance(data, dict):
                raise ApiError(HTTPStatus.BAD_REQUEST, "JSON 객체를 보내세요.")
            return data

        def _admin(self):
            token = self.headers.get("X-Admin-Token", "")
            if not hmac.compare_digest(token.encode("utf-8", "replace"), admin_token.encode("utf-8")):
                raise ApiError(HTTPStatus.UNAUTHORIZED, "운영자 비밀번호가 틀렸습니다.")

        def _team(self):
            tid = store.team_by_code(self.headers.get("X-Team-Token", ""))
            if not tid:
                raise ApiError(HTTPStatus.UNAUTHORIZED, "팀 코드가 틀렸습니다.")
            return tid

        # ----- GET -----
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            try:
                if path == "/api/state":
                    return self._json(HTTPStatus.OK, store.snapshot())
                if path == "/api/admin/state":
                    self._admin()
                    return self._json(HTTPStatus.OK, store.admin_snapshot())
                if path == "/api/team/state":
                    return self._json(HTTPStatus.OK, store.team_snapshot(self._team()))
                if path == "/api/admin/problem":
                    self._admin()
                    from urllib.parse import parse_qs, urlsplit
                    q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                    return self._json(HTTPStatus.OK, store.preview_doc(q.get("round"), q.get("kind", "problem"), q.get("team")))
                if path in SCRIPTS:
                    body = (STATIC_DIR / SCRIPTS[path]).read_bytes()
                    return self._send(HTTPStatus.OK, body, "text/javascript; charset=utf-8")
                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                    return
                if path in PAGES:
                    body = (STATIC_DIR / PAGES[path]).read_bytes()
                    return self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
                raise ApiError(HTTPStatus.NOT_FOUND, "없는 주소입니다.")
            except ApiError as e:
                self._json(e.status, {"error": e.message})

        # ----- POST -----
        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                if path.startswith("/api/admin/"):
                    self._admin()
                    data = self._body()
                    result = self._admin_post(path[len("/api/admin/"):], data)
                elif path.startswith("/api/team/"):
                    tid = self._team()
                    data = self._body()
                    result = self._team_post(path[len("/api/team/"):], tid, data)
                else:
                    raise ApiError(HTTPStatus.NOT_FOUND, "없는 주소입니다.")
                self._json(HTTPStatus.OK, {"ok": True, **(result or {})})
            except ApiError as e:
                self._json(e.status, {"error": e.message})

        def _admin_post(self, action, d):
            rid, tid = d.get("round"), d.get("team")
            if action == "login":
                return None
            if action == "round/select":
                return store.select_round(rid)
            if action == "round/start":
                return store.start_round(rid, d.get("duration_min"))
            if action == "round/end":
                return store.end_round(rid)
            if action == "round/extend":
                return store.extend_round(rid, d.get("minutes", 5))
            if action == "round/reveal":
                return store.reveal_solution(rid, bool(d.get("revealed", True)))
            if action == "round/reset":
                return store.reset_round(rid, bool(d.get("clear_scores")))
            if action == "score":
                return {"changed": store.set_score(tid, rid, d)}
            if action == "ready":
                return store.set_ready(tid, rid, bool(d.get("ready", True)), by_admin=True)
            if action == "check/run":
                return {"check": store.run_check(tid, rid, force=True)}
            if action == "check/reset":
                return store.reset_checks(tid, rid)
            raise ApiError(HTTPStatus.NOT_FOUND, "없는 주소입니다.")

        def _team_post(self, action, tid, d):
            if action == "login":
                return None
            rid = store.current_round()
            if action == "ready":
                return store.set_ready(tid, rid, bool(d.get("ready", True)))
            if action == "check":
                c = store.run_check(tid, rid)
                rcfg = store.rounds[rid]
                if not c["ok"]:
                    raise ApiError(HTTPStatus.BAD_GATEWAY,
                                   "채점기 실행에 실패했습니다. 기회는 차감되지 않았으니 운영자에게 알려주세요.")
                return {"check": {"ok": True, "score": c["score"],
                                  "lines": c["lines"] if rcfg.get("show_check_detail", True) else []}}
            if action == "answer":
                return store.submit_answer(tid, rid, d.get("text"))
            raise ApiError(HTTPStatus.NOT_FOUND, "없는 주소입니다.")

    return Handler


def background_loop(store):
    """화면을 아무도 안 보고 있어도 시간 종료와 종료 시 자동 채점이 제때 일어나게 합니다."""
    while True:
        try:
            store.tick()
        except Exception as e:
            print("[백그라운드 오류]", e, flush=True)
        time.sleep(TICK_SEC)


def main():
    ap = argparse.ArgumentParser(description="방어교육 중앙서버")
    ap.add_argument("-c", "--config", default=str(BASE_DIR / "config.json"))
    ap.add_argument("--state", default=str(BASE_DIR / "state.json"))
    ap.add_argument("--port", type=int, help="config.json 의 port 대신 사용")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        config = json.load(f)
    base_dir = Path(args.config).resolve().parent
    errors, warnings = validate_config(config, base_dir)
    for w in warnings:
        print("[경고]", w)
    if errors:
        for e in errors:
            print("[오류]", e)
        raise SystemExit("config.json 을 고친 뒤 다시 실행하세요.")

    store = Store(config, args.state, base_dir)
    threading.Thread(target=background_loop, args=(store,), daemon=True).start()
    host = config.get("host", "0.0.0.0")
    port = args.port or int(config.get("port", 8080))
    httpd = ThreadingHTTPServer((host, port), make_handler(store, str(config["admin_token"])))
    httpd.daemon_threads = True
    print(f"중앙서버 실행 중:  http://{host}:{port}/   (팀: /team, 운영자: /admin)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")


if __name__ == "__main__":
    main()
