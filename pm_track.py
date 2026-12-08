"""PM 공정관리 — 마일스톤 · 기한 · 주간보고 (app.py 에서 호출).

구글 시트 `pms_db` 안의 시트 4개를 사용한다.
  PM_Projects    프로젝트 1건 = 1행 (계약번호 기준)
  PM_Milestones  마일스톤 1건 = 1행 (계약번호 + 순번)
  PM_Weekly      주간보고 1건 = 1행 (계약번호 + 보고주 월요일)
  PM_Templates   표준 마일스톤 (템플릿 + 순번)

날짜는 모두 'YYYY-MM-DD' 문자열(RAW)로 저장한다.
"""

from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# ---------------------------------------------------------------------------
# 시트 · 컬럼 정의
# ---------------------------------------------------------------------------

SHEET_PROJECTS = "PM_Projects"
SHEET_MS = "PM_Milestones"
SHEET_WEEKLY = "PM_Weekly"
SHEET_TPL = "PM_Templates"
PM_SYSTEM_SHEETS = [SHEET_PROJECTS, SHEET_MS, SHEET_WEEKLY, SHEET_TPL]

MENU_DASHBOARD = "PM 대시보드"
MENU_PROJECT = "PM 공정관리"
MENU_SETUP = "PM 기준정보"

PROJECT_COLS = [
    "계약번호", "프로젝트명", "담당PM", "부PM", "사업유형", "설치유형", "발주처",
    "공동도급", "분담메모", "계약금액(억)", "계약일", "계약준공일", "계약종료일",
    "개발행위만료", "발전허가만료", "지원사업만료", "관리상태", "비고", "수정일",
]
MS_COLS = [
    "계약번호", "순번", "단계", "항목", "종류", "수행", "계획일", "실적일",
    "기준항목", "관계", "간격(일)", "검토자", "증빙", "메모", "키", "수정일",
]
WEEKLY_COLS = ["계약번호", "보고주", "금주", "차주", "이슈·지원요청", "작성자", "저장시각"]
TPL_COLS = ["템플릿", "순번", "단계", "항목", "종류", "수행", "기준항목", "관계", "간격(일)", "키", "설명"]

SHEET_COLS = {
    SHEET_PROJECTS: PROJECT_COLS,
    SHEET_MS: MS_COLS,
    SHEET_WEEKLY: WEEKLY_COLS,
    SHEET_TPL: TPL_COLS,
}

KINDS = ["기준", "필수", "돈"]
ACTORS = ["우리", "설계", "시공", "발주처", "한전", "인허가청"]
RELATIONS = ["", "선행", "기한"]
STATES = ["진행", "보류", "준공", "관리종료", "취소"]
ACTIVE_STATES = ["진행", "보류"]
STAGES = ["인수인계", "인허가", "설계·발주", "시공", "검사", "준공·정산", "수금", "상시"]

# 기준항목으로 쓸 수 있는 프로젝트 필드 (마일스톤이 아닌 계약·인허가 날짜)
PROJECT_DATE_FIELDS = ["계약일", "계약준공일", "계약종료일", "개발행위만료", "발전허가만료", "지원사업만료"]
EXPIRY_FIELDS = [
    ("계약종료일", "계약기간 종료"),
    ("개발행위만료", "개발행위허가 만료"),
    ("발전허가만료", "발전사업허가 준비기간 만료"),
    ("지원사업만료", "지원사업 기간 만료"),
]
FINISH_KEY = "FINISH"
SOON_DAYS = 7
EXPIRY_WARN_DAYS = 60
EXPIRY_ALERT_DAYS = 30

# 상태 → (등급, 색). 등급 2=빨강, 1=노랑, 0=정상
COLOR_RED = "#E24B4A"
COLOR_AMBER = "#EF9F27"
COLOR_GREEN = "#1D9E75"
COLOR_GRAY = "#888780"
COLOR_PURPLE = "#534AB7"
COLOR_LEAD = "#B5D4F4"

# ---------------------------------------------------------------------------
# 표준 마일스톤 (처음 실행 시 PM_Templates 에 기록, 이후 화면에서 수정)
# ---------------------------------------------------------------------------

def _t(tpl, no, stage, item, kind, actor, ref="", rel="", gap="", key="", desc=""):
    return [tpl, no, stage, item, kind, actor, ref, rel, gap, key, desc]


DEFAULT_TEMPLATES = [
    # EPC 기본 — 모든 프로젝트 공통
    _t("EPC 기본", 10, "인수인계", "계약 핵심조건 정리", "필수", "우리", "계약일", "기한", 7, desc="계약기간·지체상금·하자보증·성능보증 요약"),
    _t("EPC 기본", 20, "인수인계", "공동도급 책임 분담표", "필수", "우리", "계약일", "기한", 14, desc="단독 수행이면 실적일에 계약일 입력"),
    _t("EPC 기본", 30, "인수인계", "승인 실행예산", "필수", "우리", "계약일", "기한", 14),
    _t("EPC 기본", 40, "인허가", "발전사업허가", "기준", "우리"),
    _t("EPC 기본", 50, "인허가", "개발행위허가", "기준", "인허가청"),
    _t("EPC 기본", 60, "인허가", "계통연계 신청", "기준", "한전"),
    _t("EPC 기본", 70, "설계·발주", "구조안전 검토", "필수", "설계", "착공", "기한", -14),
    _t("EPC 기본", 80, "설계·발주", "직병렬 검토 (인버터 입력조건)", "필수", "우리", "기자재 발주", "기한", -7, desc="모듈 Voc 저온보정·MPPT 범위·입력전류 확인, 설계사 회신 보관"),
    _t("EPC 기본", 90, "설계·발주", "수배전반 사양·한전 협의 확인", "필수", "우리", "기자재 발주", "기한", -7),
    _t("EPC 기본", 100, "설계·발주", "도면 최종 승인본 확인", "필수", "우리", "착공", "기한", -7),
    _t("EPC 기본", 110, "설계·발주", "기자재 발주", "기준", "우리"),
    _t("EPC 기본", 120, "시공", "착공", "기준", "시공"),
    _t("EPC 기본", 130, "시공", "모듈·인버터 입고", "기준", "우리", "기자재 발주", "선행", 42, desc="간격 = 표준 납기(일)"),
    _t("EPC 기본", 140, "시공", "수배전반 입고", "기준", "우리", "기자재 발주", "선행", 56, desc="간격 = 표준 납기(일)"),
    _t("EPC 기본", 150, "시공", "기성 청구", "돈", "우리"),
    _t("EPC 기본", 160, "검사", "정밀안전진단", "기준", "시공"),
    _t("EPC 기본", 170, "검사", "사용전검사 서류 준비", "필수", "우리", "사용전검사", "기한", -7),
    _t("EPC 기본", 180, "검사", "사용전검사", "기준", "우리", "수배전반 입고", "선행", 7),
    _t("EPC 기본", 190, "검사", "한전 연계", "기준", "한전", "사용전검사", "선행", 5),
    _t("EPC 기본", 200, "준공·정산", "펀치리스트 종결", "필수", "시공", "준공", "기한", -7),
    _t("EPC 기본", 210, "준공·정산", "준공", "기준", "우리", "한전 연계", "선행", 7, key=FINISH_KEY),
    _t("EPC 기본", 220, "준공·정산", "잔금 청구", "돈", "우리", "준공", "선행", 7),
    _t("EPC 기본", 230, "준공·정산", "하자보증증권 발행", "필수", "우리", "준공", "기한", 14),
    _t("EPC 기본", 240, "수금", "잔금 수금", "돈", "발주처", "잔금 청구", "선행", 30),
    _t("EPC 기본", 250, "상시", "계약기간 종료 검토", "필수", "우리", "계약종료일", "기한", -30, desc="변경계약 체결 또는 준공 완료를 확인하면 실적일 입력"),
    # 추가 세트
    _t("RPS", 215, "준공·정산", "설비확인 신청", "기준", "우리", "준공", "선행", 7),
    _t("RPS", 216, "준공·정산", "공급인증서 발급", "기준", "우리", "설비확인 신청", "선행", 30),
    _t("지원사업", 45, "인허가", "지원사업 신청·선정", "기준", "우리"),
    _t("지원사업", 255, "상시", "지원사업 기간 연장 판단", "필수", "우리", "지원사업만료", "기한", -60),
    _t("지원사업", 245, "수금", "보조금 정산", "돈", "우리", "준공", "선행", 30),
    _t("PPA·자가소비", 65, "인허가", "PPA 계약", "기준", "발주처"),
    _t("PPA·자가소비", 185, "검사", "계량기 봉인", "기준", "한전", "사용전검사", "선행", 7),
    _t("PPA·자가소비", 186, "검사", "역송병렬 신청", "필수", "우리", "한전 연계", "기한", -30),
    _t("공공·수상", 41, "인허가", "개발행위 심의", "기준", "인허가청"),
    _t("공공·수상", 42, "인허가", "설계심의·내역 확정", "기준", "발주처", "개발행위 심의", "선행", 30),
    _t("공공·수상", 43, "인허가", "계약금액 변경", "돈", "발주처", "설계심의·내역 확정", "선행", 30),
    _t("공공·수상", 55, "인허가", "산지전용·도로점용 허가", "기준", "인허가청"),
    _t("공공·수상", 115, "설계·발주", "공사계획 신고", "필수", "우리", "착공", "기한", -14),
]
BASE_TEMPLATE = "EPC 기본"

# ---------------------------------------------------------------------------
# 값 변환
# ---------------------------------------------------------------------------

def to_date(v) -> Optional[dt.date]:
    """시트 문자열·엑셀 값·Timestamp → date. 비었거나 해석 불가면 None."""
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.date()
    if isinstance(v, float) and pd.isna(v):
        return None
    if isinstance(v, (int, float)):
        n = int(v)
        if 19000101 <= n <= 21001231:
            s = str(n)
            try:
                return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            except ValueError:
                return None
        if 20000 < n < 80000:  # 엑셀 일련번호
            return dt.date(1899, 12, 30) + dt.timedelta(days=n)
        return None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "nat", "-"):
        return None
    s = s.replace(".", "-").replace("/", "-").replace(" ", "")
    s = s.strip("-")
    parts = [p for p in s.split("-") if p]
    try:
        if len(parts) >= 3:
            y, m, d = int(parts[0][:4]), int(parts[1]), int(parts[2][:2])
            if y < 100:
                y += 2000
            return dt.date(y, m, d)
        digits = "".join(c for c in s if c.isdigit())
        if len(digits) == 8:
            return dt.date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None
    return None


def to_int(v, default=None):
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return default
        s = str(v).strip()
        if not s:
            return default
        return int(float(s))
    except (TypeError, ValueError):
        return default


def cell_str(v) -> str:
    """시트에 기록할 문자열."""
    if v is None:
        return ""
    if isinstance(v, float) and pd.isna(v):
        return ""
    if isinstance(v, (dt.date, dt.datetime, pd.Timestamp)):
        d = to_date(v)
        return d.isoformat() if d else ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v)
    return "" if s in ("nan", "None", "NaT") else s


def monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def fmt_d(d: Optional[dt.date]) -> str:
    return d.strftime("%y.%m.%d") if d else ""


def today_kst() -> dt.date:
    return (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()


def now_kst_str() -> str:
    return (dt.datetime.utcnow() + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")

# ---------------------------------------------------------------------------
# 일정 계산 엔진
# ---------------------------------------------------------------------------

@dataclass
class Resolved:
    due: Optional[dt.date]        # 기한(당초 계획)
    expected: Optional[dt.date]   # 예상(실적 있으면 실적)
    actual: Optional[dt.date]


def resolve_schedule(ms: pd.DataFrame, project: dict) -> dict[str, Resolved]:
    """항목명 → 기한/예상/실적.

    관계='선행' : 기한 = 계획일 또는 (기준항목 기한 + 간격)
                  예상 = 기한 + 기준항목이 밀린 일수  → 앞 일정이 밀리면 함께 밀림
    관계='기한' : 기한 = 계획일 또는 (기준항목 예상 + 간격) → 기준 날짜를 따라 움직이는 마감
    기준항목은 다른 마일스톤 항목명 또는 프로젝트 날짜 필드(계약일 등).
    """
    rows = {}
    for _, r in ms.iterrows():
        name = str(r.get("항목", "")).strip()
        if name and name not in rows:
            rows[name] = r
    out: dict[str, Resolved] = {}
    visiting: set[str] = set()

    def ref_dates(ref: str) -> tuple[Optional[dt.date], Optional[dt.date]]:
        if ref in rows:
            rr = resolve(ref)
            return (rr.due or rr.expected), (rr.expected or rr.due)
        if ref in PROJECT_DATE_FIELDS:
            d = to_date(project.get(ref))
            return d, d
        return None, None

    def resolve(name: str) -> Resolved:
        if name in out:
            return out[name]
        r = rows[name]
        actual = to_date(r.get("실적일"))
        plan = to_date(r.get("계획일"))
        if name in visiting:  # 순환 참조 — 계획일만 사용
            return Resolved(plan, actual or plan, actual)
        visiting.add(name)
        ref = str(r.get("기준항목", "") or "").strip()
        rel = str(r.get("관계", "") or "").strip()
        gap = to_int(r.get("간격(일)"), 0)
        due, expected = plan, None
        if ref and rel in ("선행", "기한"):
            ref_due, ref_exp = ref_dates(ref)
            if rel == "선행":
                # 앞 일정이 기한보다 늦어진 만큼(slip)만 뒤로 민다.
                # 계획일을 직접 넣은 경우(예: 업체 확정 납기)는 표준 간격보다 그 날짜를 우선한다.
                slip = max(0, (ref_exp - ref_due).days) if (ref_exp and ref_due) else 0
                if due is None:
                    if ref_due:
                        due = ref_due + dt.timedelta(days=gap)
                    elif ref_exp:
                        due = ref_exp + dt.timedelta(days=gap)
                expected = due + dt.timedelta(days=slip) if due else None
            else:
                if due is None and ref_exp:
                    due = ref_exp + dt.timedelta(days=gap)
                expected = due
        else:
            expected = due
        if actual:
            expected = actual
        res = Resolved(due, expected, actual)
        out[name] = res
        visiting.discard(name)
        return res

    for n in rows:
        resolve(n)
    return out


def item_status(kind: str, res: Resolved, today: dt.date) -> tuple[str, int]:
    """(상태 문구, 등급 0/1/2)."""
    if res.actual:
        late = (res.actual - res.due).days if res.due else 0
        return ("완료" if late <= 0 else f"완료(+{late}일)"), 0
    target = res.expected or res.due
    if target is None:
        return "날짜 미정", 0
    if target < today:
        days = (today - target).days
        if kind == "필수":
            return f"기한 지남 {days}일", 2
        return f"지연 {days}일", 1
    if res.due and res.expected and res.expected > res.due:
        return f"밀림 +{(res.expected - res.due).days}일", 1
    left = (target - today).days
    if left <= SOON_DAYS:
        return f"D-{left}", 0
    return "예정", 0


def compute_project(ms: pd.DataFrame, project: dict, today: dt.date) -> pd.DataFrame:
    """마일스톤 표 + 기한일/예상일/상태/등급 컬럼."""
    df = ms.copy()
    if df.empty:
        for c in ("기한일", "예상일", "상태", "등급", "선행시작"):
            df[c] = []
        return df
    df["_no"] = df["순번"].apply(lambda v: to_int(v, 9999))
    df = df.sort_values("_no", kind="stable").drop(columns="_no").reset_index(drop=True)
    res = resolve_schedule(df, project)
    dues, exps, states, levels, leads = [], [], [], [], []
    for _, r in df.iterrows():
        name = str(r.get("항목", "")).strip()
        rr = res.get(name) or Resolved(None, None, None)
        stt, lvl = item_status(str(r.get("종류", "")), rr, today)
        dues.append(rr.due)
        exps.append(rr.expected)
        states.append(stt)
        levels.append(lvl)
        lead = None
        ref = str(r.get("기준항목", "") or "").strip()
        if str(r.get("관계", "")).strip() == "선행" and ref in res:
            ref_r = res[ref]
            lead = ref_r.expected or ref_r.due
        leads.append(lead)
    df["기한일"] = dues
    df["예상일"] = exps
    df["상태"] = states
    df["등급"] = levels
    df["선행시작"] = leads
    return df


def project_alerts(project: dict, computed: pd.DataFrame, today: dt.date) -> list[dict]:
    """계약 준공 여유 · 만료 임박 경고."""
    alerts = []
    finish = None
    if not computed.empty:
        fin = computed[computed["키"].astype(str).str.upper() == FINISH_KEY]
        if not fin.empty:
            finish = fin.iloc[0]["예상일"] or fin.iloc[0]["기한일"]
    contract_finish = to_date(project.get("계약준공일"))
    if finish and contract_finish:
        slack = (contract_finish - finish).days
        if slack < 0:
            alerts.append({"구분": "계약 준공 초과", "날짜": contract_finish, "내용": f"예상 준공 {fmt_d(finish)} — {-slack}일 초과", "등급": 2})
    contract_end = to_date(project.get("계약종료일"))
    if finish and contract_end and finish > contract_end:
        alerts.append({"구분": "계약기간 초과", "날짜": contract_end, "내용": f"예상 준공 {fmt_d(finish)}이 계약기간을 넘김", "등급": 2})
    for field, label in EXPIRY_FIELDS:
        d = to_date(project.get(field))
        if not d:
            continue
        left = (d - today).days
        if left < 0:
            alerts.append({"구분": label, "날짜": d, "내용": f"{-left}일 지남", "등급": 2})
        elif left <= EXPIRY_ALERT_DAYS:
            alerts.append({"구분": label, "날짜": d, "내용": f"D-{left}", "등급": 2})
        elif left <= EXPIRY_WARN_DAYS:
            alerts.append({"구분": label, "날짜": d, "내용": f"D-{left}", "등급": 1})
    return alerts


def finish_slack(project: dict, computed: pd.DataFrame) -> tuple[Optional[dt.date], Optional[int]]:
    if computed.empty:
        return None, None
    fin = computed[computed["키"].astype(str).str.upper() == FINISH_KEY]
    if fin.empty:
        return None, None
    finish = fin.iloc[0]["예상일"] or fin.iloc[0]["기한일"]
    cf = to_date(project.get("계약준공일"))
    if finish and cf:
        return finish, (cf - finish).days
    return finish, None


def build_from_templates(templates: pd.DataFrame, chosen: list[str], key: str) -> list[list[str]]:
    """선택한 템플릿 세트로 PM_Milestones 행 생성."""
    t = templates[templates["템플릿"].isin(chosen)].copy()
    t["_no"] = t["순번"].apply(lambda v: to_int(v, 9999))
    t = t.sort_values("_no", kind="stable").drop_duplicates(subset=["항목"], keep="first")
    stamp = now_kst_str()
    rows = []
    for _, r in t.iterrows():
        rows.append([
            key, cell_str(r["_no"]), cell_str(r["단계"]), cell_str(r["항목"]), cell_str(r["종류"]),
            cell_str(r["수행"]), "", "", cell_str(r["기준항목"]), cell_str(r["관계"]),
            cell_str(r["간격(일)"]), "", "", cell_str(r.get("설명", "")), cell_str(r["키"]), stamp,
        ])
    return rows

# ---------------------------------------------------------------------------
# 구글 시트 입출력
# ---------------------------------------------------------------------------

@dataclass
class SheetIO:
    sh: object
    safe_call: Callable
    read_values: Callable          # (spreadsheet, worksheet) -> list[list]
    refresh: Callable              # (worksheet name) -> None, 캐시 비우기

    def ensure(self) -> None:
        """PM 시트 4개가 없으면 만든다 (세션당 1회 확인)."""
        if st.session_state.get("pmt_sheets_ready"):
            return
        titles = [ws.title for ws in self.safe_call(self.sh.worksheets)]
        created = False
        for name, cols in SHEET_COLS.items():
            if name in titles:
                continue
            ws = self.safe_call(self.sh.add_worksheet, title=name, rows="300", cols=str(len(cols) + 2))
            rows = [cols]
            if name == SHEET_TPL:
                rows += [[cell_str(v) for v in r] for r in DEFAULT_TEMPLATES]
            self.safe_call(ws.update, values=rows, range_name="A1", value_input_option="RAW")
            created = True
        if created:
            self.refresh(None)
        st.session_state["pmt_sheets_ready"] = True

    def load(self, name: str) -> pd.DataFrame:
        cols = SHEET_COLS[name]
        try:
            values = self.read_values("pms_db", name)
        except Exception:
            values = []
        if not values:
            return pd.DataFrame(columns=cols)
        header = [str(h).strip() for h in values[0]]
        body = [list(r) + [""] * (len(header) - len(r)) for r in values[1:]]
        df = pd.DataFrame(body, columns=header) if body else pd.DataFrame(columns=header)
        for c in cols:
            if c not in df.columns:
                df[c] = ""
        df = df[cols].fillna("")
        df = df[df[cols[0]].astype(str).str.strip() != ""].reset_index(drop=True)
        return df

    def _fresh_values(self, ws) -> list[list]:
        return self.safe_call(ws.get_all_values)

    def _write_all(self, ws, rows: list[list]) -> None:
        need = len(rows) + 20
        if ws.row_count < need:
            self.safe_call(ws.add_rows, need - ws.row_count)
        self.safe_call(ws.clear)
        self.safe_call(ws.update, values=rows, range_name="A1", value_input_option="RAW")

    def replace_rows(self, name: str, match: Callable[[list], bool], new_rows: list[list]) -> None:
        """match(row)==True 인 행을 지우고 new_rows 를 붙인다.
        저장 직전에 시트를 새로 읽으므로, 다른 프로젝트 행(다른 PM이 방금 저장한 내용 포함)은 그대로 남는다."""
        cols = SHEET_COLS[name]
        ws = self.safe_call(self.sh.worksheet, name)
        values = self._fresh_values(ws)
        header = [str(h).strip() for h in values[0]] if values else cols
        idx = {h: i for i, h in enumerate(header)}
        kept = []
        for r in values[1:]:
            r = list(r) + [""] * (len(header) - len(r))
            row = [r[idx[c]] if c in idx else "" for c in cols]
            if not str(row[0]).strip():
                continue
            if match(row):
                continue
            kept.append(row)
        out = [cols] + kept + [[cell_str(v) for v in r] for r in new_rows]
        self._write_all(ws, out)
        self.refresh(name)

    def write_table(self, name: str, df: pd.DataFrame) -> None:
        cols = SHEET_COLS[name]
        ws = self.safe_call(self.sh.worksheet, name)
        rows = [cols] + [[cell_str(r.get(c, "")) for c in cols] for _, r in df.iterrows()]
        self._write_all(ws, rows)
        self.refresh(name)

# ---------------------------------------------------------------------------
# 공통 데이터 묶음
# ---------------------------------------------------------------------------

def load_all(io_: SheetIO):
    io_.ensure()
    projects = io_.load(SHEET_PROJECTS)
    ms = io_.load(SHEET_MS)
    weekly = io_.load(SHEET_WEEKLY)
    tpl = io_.load(SHEET_TPL)
    return projects, ms, weekly, tpl


def project_label(p) -> str:
    pm = str(p.get("담당PM", "")).strip() or "미지정"
    return f"{p['계약번호']} · {p['프로젝트명']} ({pm})"


def compute_all(projects: pd.DataFrame, ms: pd.DataFrame, today: dt.date) -> dict:
    """계약번호 → {project, computed, alerts, finish, slack}."""
    out = {}
    groups = {k: g for k, g in ms.groupby("계약번호")} if not ms.empty else {}
    for _, p in projects.iterrows():
        key = str(p["계약번호"]).strip()
        pdict = p.to_dict()
        comp = compute_project(groups.get(key, pd.DataFrame(columns=MS_COLS)), pdict, today)
        fin, slack = finish_slack(pdict, comp)
        out[key] = {
            "project": pdict,
            "computed": comp,
            "alerts": project_alerts(pdict, comp, today),
            "finish": fin,
            "slack": slack,
        }
    return out


def _level_badge(level: int) -> str:
    return {2: "🔴", 1: "🟡"}.get(level, "")


def _open_project(key: str) -> None:
    st.session_state["pmt_project"] = key
    st.session_state["selected_menu"] = MENU_PROJECT

# ---------------------------------------------------------------------------
# 화면 1: PM 대시보드
# ---------------------------------------------------------------------------

def render_dashboard(io_: SheetIO) -> None:
    today = today_kst()
    projects, ms, weekly, _ = load_all(io_)
    st.caption(f"기한·마일스톤 중심 팀 현황 · 기준일 {today.isoformat()} ({'월화수목금토일'[today.weekday()]})")
    if projects.empty:
        st.info("등록된 프로젝트가 없습니다. **PM 기준정보 → 통합관리 엑셀 가져오기**로 계약 목록을 불러오세요.")
        return

    c1, c2, c3 = st.columns([1.2, 1.6, 2.2])
    with c1:
        pms = sorted({str(x).strip() or "미지정" for x in projects["담당PM"]})
        pm_sel = st.selectbox("담당자", ["전체"] + pms, key="pmt_dash_pm")
    with c2:
        st_sel = st.multiselect("관리상태", STATES, default=ACTIVE_STATES, key="pmt_dash_state")
    with c3:
        horizon = st.slider("다가오는 일정 범위(일)", 7, 60, 14, step=7, key="pmt_dash_horizon")

    view = projects.copy()
    view["_pm"] = view["담당PM"].astype(str).str.strip().replace("", "미지정")
    if st_sel:
        view = view[view["관리상태"].isin(st_sel) | (view["관리상태"].astype(str).str.strip() == "")]
    if pm_sel != "전체":
        view = view[view["_pm"] == pm_sel]
    data = compute_all(view, ms, today)

    issues, upcoming, alerts_rows, pm_rows = [], [], [], {}
    last_weekly = {}
    if not weekly.empty:
        for k, g in weekly.groupby("계약번호"):
            ds = [to_date(x) for x in g["보고주"]]
            ds = [d for d in ds if d]
            if ds:
                last_weekly[str(k)] = max(ds)
    for key, d in data.items():
        p, comp = d["project"], d["computed"]
        pm = str(p.get("담당PM", "")).strip() or "미지정"
        agg = pm_rows.setdefault(pm, {"담당": pm, "프로젝트": 0, "빨강": 0, "노랑": 0, "날짜 미정": 0, "마일스톤 없음": 0, "최근 주간보고": None})
        agg["프로젝트"] += 1
        lw = last_weekly.get(key)
        if lw and (agg["최근 주간보고"] is None or lw > agg["최근 주간보고"]):
            agg["최근 주간보고"] = lw
        if comp.empty:
            agg["마일스톤 없음"] += 1
        for _, r in comp.iterrows():
            lvl = int(r["등급"])
            if lvl == 2:
                agg["빨강"] += 1
            elif lvl == 1:
                agg["노랑"] += 1
            if r["상태"] == "날짜 미정" and str(r["종류"]) != "돈":
                agg["날짜 미정"] += 1
            if lvl > 0:
                issues.append({
                    "": _level_badge(lvl), "프로젝트": p["프로젝트명"], "항목": r["항목"], "수행": r["수행"],
                    "기한": r["기한일"], "예상": r["예상일"], "상태": r["상태"], "담당": pm, "_key": key, "_lvl": lvl,
                })
            tgt = r["예상일"] or r["기한일"]
            if not r["실적일"] and tgt and today <= tgt <= today + dt.timedelta(days=horizon):
                upcoming.append({"날짜": tgt, "프로젝트": p["프로젝트명"], "항목": r["항목"], "수행": r["수행"], "담당": pm, "상태": r["상태"], "_key": key})
        for a in d["alerts"]:
            alerts_rows.append({"": _level_badge(a["등급"]), "프로젝트": p["프로젝트명"], "구분": a["구분"], "날짜": a["날짜"], "내용": a["내용"], "담당": pm, "_key": key, "_lvl": a["등급"]})

    red_items = sum(1 for i in issues if i["_lvl"] == 2)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("관리 중 프로젝트", f"{len(data)}건")
    k2.metric("기한 지남 (필수)", f"{red_items}건")
    k3.metric(f"{horizon}일 내 마일스톤", f"{len(upcoming)}건")
    k4.metric("계약·인허가 기한 경고", f"{len(alerts_rows)}건")

    st.markdown("##### 담당자별 현황")
    if pm_rows:
        pm_df = pd.DataFrame(pm_rows.values()).sort_values(["빨강", "노랑"], ascending=False)
        st.dataframe(pm_df, hide_index=True, use_container_width=True,
                     column_config={"최근 주간보고": st.column_config.DateColumn(format="YY.MM.DD")})

    left, right = st.columns(2)
    with left:
        st.markdown("##### 조치 필요 (빨강·노랑)")
        if issues:
            idf = pd.DataFrame(issues).sort_values(["_lvl", "기한"], ascending=[False, True], na_position="last")
            st.dataframe(idf.drop(columns=["_key", "_lvl"]), hide_index=True, use_container_width=True, height=min(420, 38 + 35 * len(idf)),
                         column_config={"기한": st.column_config.DateColumn(format="YY.MM.DD"), "예상": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.success("기한이 지났거나 밀린 항목이 없습니다.")
    with right:
        st.markdown(f"##### 다가오는 일정 ({horizon}일)")
        if upcoming:
            udf = pd.DataFrame(upcoming).sort_values("날짜")
            st.dataframe(udf.drop(columns=["_key"]), hide_index=True, use_container_width=True, height=min(420, 38 + 35 * len(udf)),
                         column_config={"날짜": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.info("기간 안에 예정된 마일스톤이 없습니다.")

    st.markdown("##### 계약·인허가 기한 경고")
    if alerts_rows:
        adf = pd.DataFrame(alerts_rows).sort_values(["_lvl", "날짜"], ascending=[False, True])
        st.dataframe(adf.drop(columns=["_key", "_lvl"]), hide_index=True, use_container_width=True,
                     column_config={"날짜": st.column_config.DateColumn(format="YY.MM.DD")})
    else:
        st.caption("60일 안에 만료되는 계약·인허가 기한이 없습니다. (프로젝트 정보에 날짜가 입력된 건만 확인합니다)")

    st.divider()
    keys = list(data.keys())
    labels = {k: project_label(data[k]["project"]) for k in keys}
    o1, o2 = st.columns([4, 1])
    with o1:
        pick = st.selectbox("프로젝트 바로 열기", ["선택"] + keys, format_func=lambda k: labels.get(k, k), key="pmt_dash_open")
    with o2:
        st.write("")
        st.button("공정관리로 이동", key="pmt_dash_go", disabled=(pick == "선택"),
                  on_click=_open_project, args=(pick,), use_container_width=True)

# ---------------------------------------------------------------------------
# 화면 2: PM 공정관리 (프로젝트 상세)
# ---------------------------------------------------------------------------

def gantt_figure(comp: pd.DataFrame, project: dict, today: dt.date) -> Optional[go.Figure]:
    rows = comp.copy()
    if rows.empty:
        return None
    rows = rows.iloc[::-1].reset_index(drop=True)  # 위에서부터 순서대로
    labels = [f"{r['단계']} · {r['항목']}" for _, r in rows.iterrows()]
    fig = go.Figure()
    all_dates = []

    def add_bar(y, x0, x1, color, name, hover, width=0.5, opacity=1.0, showlegend=False):
        fig.add_trace(go.Bar(
            y=[y], x=[(pd.Timestamp(x1) - pd.Timestamp(x0)).total_seconds() * 1000 or 86400000],
            base=[pd.Timestamp(x0)], orientation="h", marker_color=color, opacity=opacity,
            width=width, name=name, showlegend=showlegend, hovertemplate=hover + "<extra></extra>",
        ))

    legend_done = set()
    for i, r in rows.iterrows():
        y = labels[i]
        due, exp, act, lead = r["기한일"], r["예상일"], to_date(r["실적일"]), r["선행시작"]
        for d in (due, exp, act, lead):
            if d:
                all_dates.append(d)
        if lead and (exp or due):
            end = exp or due
            if end > lead:
                add_bar(y, lead, end, COLOR_LEAD, "선행 대기(납기 등)", f"{r['항목']}<br>선행 {fmt_d(lead)} → {fmt_d(end)}",
                        width=0.35, showlegend="lead" not in legend_done)
                legend_done.add("lead")
        if act:
            fig.add_trace(go.Scatter(x=[act], y=[y], mode="markers", marker=dict(symbol="circle", size=12, color=COLOR_GREEN),
                                     name="완료(실적)", showlegend="done" not in legend_done,
                                     hovertemplate=f"{r['항목']}<br>실적 {fmt_d(act)}<extra></extra>"))
            legend_done.add("done")
            if due:
                fig.add_trace(go.Scatter(x=[due], y=[y], mode="markers", marker=dict(symbol="diamond-open", size=10, color=COLOR_GRAY),
                                         showlegend=False, hovertemplate=f"{r['항목']}<br>기한 {fmt_d(due)}<extra></extra>"))
            continue
        if due:
            fig.add_trace(go.Scatter(x=[due], y=[y], mode="markers", marker=dict(symbol="diamond-open", size=11, color=COLOR_GRAY, line=dict(width=2)),
                                     name="기한(당초 계획)", showlegend="due" not in legend_done,
                                     hovertemplate=f"{r['항목']}<br>기한 {fmt_d(due)}<extra></extra>"))
            legend_done.add("due")
        if due and exp and exp > due:
            add_bar(y, due, exp, COLOR_AMBER, "밀린 기간", f"{r['항목']}<br>{fmt_d(due)} → 예상 {fmt_d(exp)}",
                    width=0.5, opacity=0.85, showlegend="slip" not in legend_done)
            legend_done.add("slip")
        target = exp or due
        if target:
            color = {2: COLOR_RED, 1: COLOR_AMBER}.get(int(r["등급"]), "#378ADD")
            fig.add_trace(go.Scatter(x=[target], y=[y], mode="markers", marker=dict(symbol="diamond", size=11, color=color),
                                     name="예상", showlegend="exp" not in legend_done,
                                     hovertemplate=f"{r['항목']}<br>예상 {fmt_d(target)}<br>{r['상태']}<extra></extra>"))
            legend_done.add("exp")
    if not all_dates:
        return None
    lines = [(today, "오늘", COLOR_RED, "dash")]
    cf = to_date(project.get("계약준공일"))
    ce = to_date(project.get("계약종료일"))
    if cf:
        lines.append((cf, "계약 준공", COLOR_PURPLE, "solid"))
    if ce and ce != cf:
        lines.append((ce, "계약 종료", COLOR_PURPLE, "dot"))
    all_dates += [d for d, *_ in lines]
    x0 = min(all_dates) - dt.timedelta(days=7)
    x1 = max(all_dates) + dt.timedelta(days=10)
    for d, label, color, dash in lines:
        fig.add_shape(type="line", x0=d, x1=d, y0=0, y1=1, yref="paper", line=dict(color=color, width=2, dash=dash))
        fig.add_annotation(x=d, y=1.0, yref="paper", text=label, showarrow=False, yanchor="bottom",
                           font=dict(size=11, color=color))
    fig.update_layout(
        barmode="overlay", height=max(320, 26 * len(rows) + 110), margin=dict(l=10, r=10, t=36, b=10),
        xaxis=dict(type="date", range=[x0, x1], tickformat="%y.%m.%d", showgrid=True, gridcolor="rgba(0,0,0,0.06)"),
        yaxis=dict(categoryorder="array", categoryarray=labels, automargin=True, tickfont=dict(size=11)),
        legend=dict(orientation="h", yanchor="bottom", y=1.04, x=0, font=dict(size=11)),
        plot_bgcolor="white",
    )
    return fig


def _editor_frame(ms_proj: pd.DataFrame) -> pd.DataFrame:
    df = ms_proj.copy()
    if df.empty:
        df = pd.DataFrame(columns=MS_COLS)
    df["순번"] = df["순번"].apply(lambda v: to_int(v, None))
    df["간격(일)"] = df["간격(일)"].apply(lambda v: to_int(v, None))
    for c in ("계획일", "실적일"):
        df[c] = df[c].apply(to_date)
    df = df.sort_values("순번", kind="stable", na_position="last").reset_index(drop=True)
    return df[["순번", "단계", "항목", "종류", "수행", "계획일", "실적일", "기준항목", "관계", "간격(일)", "검토자", "증빙", "메모", "키"]]


def _milestone_editor(io_: SheetIO, key: str, ms_proj: pd.DataFrame, project: dict, today: dt.date) -> None:
    base = _editor_frame(ms_proj)
    ref_opts = [""] + PROJECT_DATE_FIELDS + [x for x in base["항목"].astype(str) if x]
    st.caption("PM은 **계획일·실적일·검토자·증빙**만 채우면 됩니다. 기준항목·관계·간격은 기한이 자동 계산되는 규칙입니다. "
               "관계 '선행' = 앞 일정이 밀리면 함께 밀림, '기한' = 기준 날짜에서 간격만큼 떨어진 마감.")
    edited = st.data_editor(
        base, key=f"pmt_editor_{key}", num_rows="dynamic", hide_index=True, use_container_width=True,
        height=min(760, 40 + 35 * (len(base) + 2)),
        column_config={
            "순번": st.column_config.NumberColumn(width="small", step=1),
            "단계": st.column_config.SelectboxColumn(options=STAGES, width="small"),
            "항목": st.column_config.TextColumn(width="medium", required=True),
            "종류": st.column_config.SelectboxColumn(options=KINDS, width="small"),
            "수행": st.column_config.SelectboxColumn(options=ACTORS, width="small"),
            "계획일": st.column_config.DateColumn(format="YY.MM.DD", width="small"),
            "실적일": st.column_config.DateColumn(format="YY.MM.DD", width="small"),
            "기준항목": st.column_config.SelectboxColumn(options=ref_opts, width="medium"),
            "관계": st.column_config.SelectboxColumn(options=RELATIONS, width="small"),
            "간격(일)": st.column_config.NumberColumn(width="small", step=1),
            "검토자": st.column_config.TextColumn(width="small"),
            "증빙": st.column_config.TextColumn(width="medium", help="문서번호·파일 위치·메일 날짜 등"),
            "메모": st.column_config.TextColumn(width="medium"),
            "키": st.column_config.TextColumn(width="small", help="준공 항목에 FINISH 를 넣으면 계약 준공 여유를 계산합니다"),
        },
    )
    prev = compute_project(_from_editor(edited, key), project, today)
    if not prev.empty:
        with st.expander("저장 전 상태 미리보기", expanded=False):
            st.dataframe(prev[["순번", "항목", "기한일", "예상일", "상태"]], hide_index=True, use_container_width=True,
                         column_config={"기한일": st.column_config.DateColumn(format="YY.MM.DD"),
                                        "예상일": st.column_config.DateColumn(format="YY.MM.DD")})
    if st.button("마일스톤 저장", type="primary", key=f"pmt_save_ms_{key}"):
        rows_df = _from_editor(edited, key)
        names = rows_df["항목"].astype(str).str.strip()
        if (names == "").any():
            st.error("항목명이 빈 행이 있습니다. 항목을 입력하거나 행을 삭제하세요.")
            return
        dup = names[names.duplicated()].unique().tolist()
        if dup:
            st.error(f"항목명이 중복되었습니다: {', '.join(dup)} — 기준항목 연결을 위해 항목명은 프로젝트 안에서 달라야 합니다.")
            return
        stamp = now_kst_str()
        rows_df["수정일"] = stamp
        new_rows = [[r.get(c, "") for c in MS_COLS] for _, r in rows_df.iterrows()]
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_MS, lambda row: str(row[0]).strip() == key, new_rows)
        st.session_state.pop(f"pmt_editor_{key}", None)
        st.success(f"{len(new_rows)}개 마일스톤을 저장했습니다.")
        st.rerun()


def _from_editor(edited: pd.DataFrame, key: str) -> pd.DataFrame:
    df = edited.copy()
    df = df[~(df["항목"].isna() & df["계획일"].isna() & df["실적일"].isna())] if not df.empty else df
    df["계약번호"] = key
    # 순번 비면 뒤에 붙임
    nums = [to_int(v, None) for v in df["순번"]]
    mx = max([n for n in nums if n is not None] or [0])
    fixed = []
    for n in nums:
        if n is None:
            mx += 10
            n = mx
        fixed.append(n)
    df["순번"] = fixed
    for c in MS_COLS:
        if c not in df.columns:
            df[c] = ""
    df = df[MS_COLS].copy()
    for c in MS_COLS:
        df[c] = df[c].apply(cell_str)
    return df.reset_index(drop=True)


def _weekly_panel(io_: SheetIO, key: str, weekly: pd.DataFrame, user_id: str) -> None:
    today = today_kst()
    wk_options = [monday(today) - dt.timedelta(weeks=i) for i in range(0, 8)]
    wk = st.selectbox("보고 주 (월요일)", wk_options, format_func=lambda d: f"{d.isoformat()} 주" + (" (이번 주)" if d == monday(today) else ""),
                      key=f"pmt_wk_{key}")
    mine = weekly[weekly["계약번호"].astype(str) == key].copy()
    mine["_d"] = mine["보고주"].apply(to_date)
    cur = mine[mine["_d"] == wk]
    prev = mine[mine["_d"] < wk].sort_values("_d")
    state_key = f"pmt_wk_text_{key}_{wk.isoformat()}"
    if state_key not in st.session_state:
        if not cur.empty:
            r = cur.iloc[-1]
            st.session_state[state_key] = (r["금주"], r["차주"], r["이슈·지원요청"])
        else:
            st.session_state[state_key] = ("", "", "")
    if not prev.empty and st.button("지난 보고 불러오기", key=f"pmt_wk_load_{key}",
                                    help=f"{prev.iloc[-1]['보고주']} 보고의 차주 계획을 금주 칸으로 가져옵니다"):
        p = prev.iloc[-1]
        st.session_state[state_key] = (p["차주"], "", p["이슈·지원요청"])
        for suffix in ("this", "next", "issue"):
            st.session_state.pop(f"pmt_wk_{suffix}_{key}_{wk.isoformat()}", None)
        st.rerun()
    this_v, next_v, issue_v = st.session_state[state_key]
    c1, c2 = st.columns(2)
    with c1:
        t = st.text_area("금주 진행", value=this_v, height=160, key=f"pmt_wk_this_{key}_{wk.isoformat()}")
    with c2:
        n = st.text_area("차주 계획", value=next_v, height=160, key=f"pmt_wk_next_{key}_{wk.isoformat()}")
    iss = st.text_area("이슈 · 지원 요청 (팀장·경영진에게 필요한 것)", value=issue_v, height=80, key=f"pmt_wk_issue_{key}_{wk.isoformat()}")
    if st.button("주간보고 저장", type="primary", key=f"pmt_wk_save_{key}"):
        row = [key, wk.isoformat(), t, n, iss, user_id, now_kst_str()]
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_WEEKLY, lambda r: str(r[0]).strip() == key and to_date(r[1]) == wk, [row])
        st.session_state.pop(state_key, None)
        st.success("저장했습니다.")
        st.rerun()
    if not mine.empty:
        st.markdown("###### 이전 보고")
        hist = mine.sort_values("_d", ascending=False)[["보고주", "금주", "차주", "이슈·지원요청", "작성자"]]
        st.dataframe(hist, hide_index=True, use_container_width=True)


def _project_form(io_: SheetIO, project: dict, is_new: bool = False) -> None:
    fkey = "pmt_pform_new" if is_new else f"pmt_pform_{project.get('계약번호', '')}"
    with st.form(fkey):
        c1, c2, c3 = st.columns(3)
        with c1:
            no = st.text_input("계약번호 *", value=str(project.get("계약번호", "")), disabled=not is_new)
            name = st.text_input("프로젝트명 *", value=str(project.get("프로젝트명", "")))
            pm = st.text_input("담당 PM", value=str(project.get("담당PM", "")))
            sub = st.text_input("부 PM", value=str(project.get("부PM", "")))
            state_v = str(project.get("관리상태", "")) or "진행"
            state = st.selectbox("관리상태", STATES, index=STATES.index(state_v) if state_v in STATES else 0)
        with c2:
            biz = st.text_input("사업 유형", value=str(project.get("사업유형", "")), help="예: 자가소비, RPS, 지원사업, 공공·수상")
            inst = st.text_input("설치 유형", value=str(project.get("설치유형", "")))
            client = st.text_input("발주처", value=str(project.get("발주처", "")))
            jv = st.selectbox("공동도급", ["", "단독", "공동(주관)", "공동(구성원)"],
                              index=["", "단독", "공동(주관)", "공동(구성원)"].index(str(project.get("공동도급", ""))) if str(project.get("공동도급", "")) in ["", "단독", "공동(주관)", "공동(구성원)"] else 0)
            amt = st.text_input("계약금액(억)", value=str(project.get("계약금액(억)", "")))
        with c3:
            dates = {}
            for f in PROJECT_DATE_FIELDS:
                dates[f] = st.date_input(f, value=to_date(project.get(f)), format="YYYY-MM-DD", key=f"{fkey}_{f}")
        share = st.text_area("공동도급 분담 (설계 / 시공 / 기자재 / 인허가 / 발주처 대응)", value=str(project.get("분담메모", "")), height=70)
        memo = st.text_area("비고", value=str(project.get("비고", "")), height=60)
        ok = st.form_submit_button("프로젝트 정보 저장", type="primary")
    if ok:
        no = no.strip()
        if not no or not name.strip():
            st.error("계약번호와 프로젝트명은 필수입니다.")
            return
        row = {
            "계약번호": no, "프로젝트명": name.strip(), "담당PM": pm.strip(), "부PM": sub.strip(), "사업유형": biz.strip(),
            "설치유형": inst.strip(), "발주처": client.strip(), "공동도급": jv, "분담메모": share, "계약금액(억)": amt.strip(),
            "관리상태": state, "비고": memo, "수정일": now_kst_str(),
        }
        for f, v in dates.items():
            row[f] = v
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_PROJECTS, lambda r: str(r[0]).strip() == no, [[row.get(c, "") for c in PROJECT_COLS]])
        st.success("저장했습니다.")
        if is_new:
            st.session_state["pmt_project"] = no
        st.rerun()


def render_project(io_: SheetIO, user_id: str = "") -> None:
    today = today_kst()
    projects, ms, weekly, tpl = load_all(io_)
    if projects.empty:
        st.info("등록된 프로젝트가 없습니다. **PM 기준정보** 메뉴에서 통합관리 엑셀을 가져오거나 프로젝트를 등록하세요.")
        return
    f1, f2 = st.columns([1, 3])
    with f1:
        pms = sorted({str(x).strip() or "미지정" for x in projects["담당PM"]})
        pm_f = st.selectbox("담당자", ["전체"] + pms, key="pmt_proj_pm")
    view = projects.copy()
    if pm_f != "전체":
        view = view[view["담당PM"].astype(str).str.strip().replace("", "미지정") == pm_f]
    view = view.sort_values(["관리상태", "계약번호"], key=lambda s: s.map(lambda v: STATES.index(v) if v in STATES else 9) if s.name == "관리상태" else s)
    keys = view["계약번호"].astype(str).tolist()
    labels = {str(r["계약번호"]): project_label(r) + ("" if r["관리상태"] in ("", "진행") else f" [{r['관리상태']}]") for _, r in view.iterrows()}
    want = st.session_state.get("pmt_project")
    if want in keys:
        st.session_state["pmt_proj_sel"] = want
        st.session_state.pop("pmt_project", None)
    with f2:
        if not keys:
            st.warning("해당 담당자의 프로젝트가 없습니다.")
            return
        key = st.selectbox("프로젝트", keys, format_func=lambda k: labels.get(k, k), key="pmt_proj_sel")
    p = projects[projects["계약번호"].astype(str) == key].iloc[0].to_dict()
    ms_proj = ms[ms["계약번호"].astype(str) == key]
    comp = compute_project(ms_proj, p, today)
    alerts = project_alerts(p, comp, today)
    finish, slack = finish_slack(p, comp)

    st.markdown(f"#### {p['프로젝트명']}")
    sub = " · ".join(x for x in [key, str(p.get("사업유형", "")), str(p.get("설치유형", "")), str(p.get("공동도급", "")), f"담당 {p.get('담당PM') or '미지정'}"] if x.strip())
    st.caption(sub)
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("계약 준공일", fmt_d(to_date(p.get("계약준공일"))) or "미입력")
    m2.metric("예상 준공", fmt_d(finish) or "미정")
    m3.metric("준공 여유", f"{slack}일" if slack is not None else "-",
              delta=None if slack is None else ("초과" if slack < 0 else None), delta_color="inverse")
    reds = int((comp["등급"] == 2).sum()) if not comp.empty else 0
    ambers = int((comp["등급"] == 1).sum()) if not comp.empty else 0
    m4.metric("빨강 / 노랑", f"{reds} / {ambers}")
    done = int(comp["실적일"].astype(str).str.strip().ne("").sum()) if not comp.empty else 0
    m5.metric("완료 마일스톤", f"{done} / {len(comp)}")
    for a in alerts:
        (st.error if a["등급"] == 2 else st.warning)(f"**{a['구분']}** {fmt_d(a['날짜'])} — {a['내용']}")

    if ms_proj.empty:
        st.info("이 프로젝트에는 아직 마일스톤이 없습니다. 표준 마일스톤으로 시작하세요.")
        tpl_names = [t for t in tpl["템플릿"].astype(str).unique().tolist() if t]
        if not tpl_names:
            st.warning("PM_Templates 시트가 비어 있습니다. PM 기준정보 → 표준 마일스톤에서 템플릿을 확인하세요.")
        else:
            c1, c2 = st.columns([1, 2])
            with c1:
                base = st.selectbox("기본 세트", tpl_names, index=tpl_names.index(BASE_TEMPLATE) if BASE_TEMPLATE in tpl_names else 0, key=f"pmt_tpl_base_{key}")
            with c2:
                extra = st.multiselect("추가 세트 (사업 유형에 맞게)", [t for t in tpl_names if t != base], key=f"pmt_tpl_extra_{key}")
            if st.button("표준 마일스톤 생성", type="primary", key=f"pmt_tpl_go_{key}"):
                rows = build_from_templates(tpl, [base] + extra, key)
                with st.spinner("생성 중…"):
                    io_.replace_rows(SHEET_MS, lambda r: str(r[0]).strip() == key, rows)
                st.success(f"{len(rows)}개 마일스톤을 만들었습니다. 계획일을 입력하세요.")
                st.rerun()

    tab_g, tab_e, tab_w, tab_i = st.tabs(["공정표", "마일스톤 입력", "주간보고", "프로젝트 정보"])
    with tab_g:
        fig = gantt_figure(comp, p, today)
        if fig is None:
            st.info("날짜가 입력된 마일스톤이 없습니다. **마일스톤 입력** 탭에서 계획일을 넣으면 공정표가 그려집니다.")
        else:
            st.plotly_chart(fig, use_container_width=True, config={"displaylogo": False})
        if not comp.empty:
            show = comp[["순번", "단계", "항목", "종류", "수행", "기한일", "예상일", "실적일", "상태", "검토자", "증빙"]].copy()
            show.insert(0, "", comp["등급"].map(lambda v: _level_badge(int(v))))
            show["실적일"] = show["실적일"].apply(to_date)
            st.dataframe(show, hide_index=True, use_container_width=True, height=min(700, 40 + 35 * len(show)),
                         column_config={c: st.column_config.DateColumn(format="YY.MM.DD") for c in ("기한일", "예상일", "실적일")})
    with tab_e:
        _milestone_editor(io_, key, ms_proj, p, today)
    with tab_w:
        _weekly_panel(io_, key, weekly, user_id)
    with tab_i:
        _project_form(io_, p)

# ---------------------------------------------------------------------------
# 화면 3: PM 기준정보 (엑셀 가져오기 · 표준 마일스톤 · 프로젝트 등록)
# ---------------------------------------------------------------------------

STATUS_MAP = {"진행": "진행", "미확인": "진행", "보류": "보류", "준공": "준공", "취소": "취소"}


def parse_integrated_workbook(file) -> tuple[pd.DataFrame, pd.DataFrame]:
    """통합관리 엑셀(xlsm/xlsx)의 DB_통합 · DB_PM주간 시트를 읽는다."""
    raw = file.read() if hasattr(file, "read") else file
    xl = pd.ExcelFile(io.BytesIO(raw), engine="openpyxl")
    if "DB_통합" not in xl.sheet_names:
        raise ValueError("DB_통합 시트가 없습니다. PM팀 통합관리 파일인지 확인하세요.")
    db = xl.parse("DB_통합", dtype=object)
    db = db[db["계약번호"].notna() & (db["계약번호"].astype(str).str.strip() != "")]
    wk = xl.parse("DB_PM주간", dtype=object) if "DB_PM주간" in xl.sheet_names else pd.DataFrame()
    if not wk.empty:
        wk = wk[wk["계약번호"].notna()]
    return db, wk


def split_pm(text: str) -> tuple[str, str]:
    """엑셀 담당 PM 칸 → (담당PM, 부PM).
    '이의천(12/18~)' → 이의천 / '유준희(~11/30), 박주현(11/30~)' → 박주현(현재 담당)
    '윤장한, 김진현, 서정민' → 윤장한 / 김진현, 서정민"""
    import re
    s = str(text or "").replace("\n", " ").strip()
    if not s or s in ("nan", "미지정"):
        return "", ""
    parts = [p.strip() for p in s.split(",") if p.strip()]
    current = [p for p in parts if re.search(r"\(\s*\d[^)]*~\s*\)", p)]  # '(12/18~)' 처럼 시작만 있는 쪽이 현재 담당
    ended = [p for p in parts if re.search(r"\(\s*~", p)]                # '(~11/30)' 은 이전 담당
    if current:
        main, others = current[0], [p for p in parts if p not in current and p not in ended]
    else:
        main, others = parts[0], [p for p in parts[1:] if p not in ended]
    clean = lambda p: re.sub(r"\(.*?\)", "", p).strip()
    return clean(main), ", ".join(clean(p) for p in others)


def plan_import(db: pd.DataFrame, existing: pd.DataFrame, include_states: list[str], overwrite_pm: bool) -> tuple[list[dict], dict]:
    """가져올 프로젝트 행과 요약."""
    ex = {str(r["계약번호"]).strip(): r.to_dict() for _, r in existing.iterrows()}
    src = db[db["구분"].astype(str).str.strip() == "진행매출"].copy() if "구분" in db.columns else db.copy()
    if "관리상태" in src.columns:
        src = src[src["관리상태"].astype(str).str.strip().isin(include_states)]
    out, n_new, n_upd = [], 0, 0
    stamp = now_kst_str()
    for _, r in src.iterrows():
        key = str(r["계약번호"]).strip()
        pm_src, pm_sub = split_pm(r.get("담당 PM", ""))
        amt = r.get("계약금액")
        try:
            amt_s = f"{float(amt) / 1e8:.2f}" if amt not in (None, "") and not pd.isna(amt) else ""
        except (TypeError, ValueError):
            amt_s = ""
        state = STATUS_MAP.get(str(r.get("관리상태", "")).strip(), "진행")
        finish = to_date(r.get("준공예정일"))
        if key in ex:
            row = dict(ex[key])
            n_upd += 1
        else:
            row = {c: "" for c in PROJECT_COLS}
            row["계약번호"] = key
            n_new += 1
        row["프로젝트명"] = str(r.get("계약명", "") or row.get("프로젝트명", "")).strip()
        if amt_s:
            row["계약금액(억)"] = amt_s
        if pm_src and (overwrite_pm or not str(row.get("담당PM", "")).strip()):
            row["담당PM"] = pm_src
            if pm_sub:
                row["부PM"] = pm_sub
        if not str(row.get("관리상태", "")).strip() or key not in ex:
            row["관리상태"] = state
        if finish and not str(row.get("계약준공일", "")).strip():
            row["계약준공일"] = finish.isoformat()
        row["수정일"] = stamp
        out.append(row)
    return out, {"신규": n_new, "갱신": n_upd, "대상": len(out)}


def plan_weekly_import(wk: pd.DataFrame, keys: set[str]) -> list[list]:
    """DB_PM주간 → PM_Weekly 행 (프로젝트별 보고일마다 1행)."""
    if wk.empty:
        return []
    rows = {}
    for _, r in wk.iterrows():
        key = str(r.get("계약번호", "")).strip()
        if key not in keys:
            continue
        d = to_date(r.get("보고일"))
        if not d:
            continue
        this_w = str(r.get("금주 진행내용", "") or "").strip()
        next_w = str(r.get("차주 계획", "") or "").strip()
        issue = "\n".join(x for x in [str(r.get("주요 이슈", "") or "").strip(), str(r.get("경영진 요청", "") or "").strip()] if x and x != "nan")
        if not (this_w or next_w or issue) or this_w == "nan":
            continue
        rows[(key, monday(d))] = [key, monday(d).isoformat(), this_w, "" if next_w == "nan" else next_w, issue,
                                  str(r.get("담당 PM", "") or "").strip(), "엑셀 가져오기"]
    return list(rows.values())


def render_setup(io_: SheetIO, is_admin: bool) -> None:
    projects, ms, weekly, tpl = load_all(io_)
    tabs = st.tabs(["통합관리 엑셀 가져오기", "표준 마일스톤", "프로젝트 등록", "프로젝트 목록"])
    with tabs[0]:
        st.caption("PM팀 통합관리 파일(.xlsm)의 **DB_통합** 시트에서 진행매출 계약을 프로젝트로 등록합니다. "
                   "이미 있는 프로젝트는 프로젝트명·계약금액만 갱신하고, PM이 입력한 날짜와 마일스톤은 건드리지 않습니다.")
        if not is_admin:
            st.warning("가져오기는 admin 계정만 실행할 수 있습니다.")
        up = st.file_uploader("통합관리 엑셀", type=["xlsm", "xlsx"], key="pmt_import_file")
        if up is not None:
            try:
                db, wk = parse_integrated_workbook(up)
            except Exception as e:
                st.error(f"파일을 읽지 못했습니다: {e}")
                return
            states_avail = sorted(db["관리상태"].dropna().astype(str).str.strip().unique().tolist()) if "관리상태" in db.columns else []
            c1, c2, c3 = st.columns([2, 1, 1])
            with c1:
                inc = st.multiselect("가져올 관리상태", states_avail, default=[s for s in states_avail if s in ("진행", "미확인", "보류")], key="pmt_import_states")
            with c2:
                ow = st.checkbox("담당 PM 덮어쓰기", value=False, key="pmt_import_ow", help="끄면 비어 있는 담당 PM만 채웁니다")
            with c3:
                wk_on = st.checkbox("주간보고도 가져오기", value=True, key="pmt_import_wk")
            rows, summ = plan_import(db, projects, inc, ow)
            st.write(f"대상 **{summ['대상']}건** — 신규 {summ['신규']}건, 갱신 {summ['갱신']}건")
            if rows:
                st.dataframe(pd.DataFrame(rows)[["계약번호", "프로젝트명", "담당PM", "관리상태", "계약금액(억)", "계약준공일"]],
                             hide_index=True, use_container_width=True, height=260)
            wrows = plan_weekly_import(wk, {r["계약번호"] for r in rows}) if wk_on else []
            if wk_on:
                st.caption(f"주간보고 {len(wrows)}건 (같은 계약번호·같은 주 보고는 엑셀 내용으로 바뀝니다)")
            if st.button("가져오기 실행", type="primary", disabled=not (is_admin and rows), key="pmt_import_go"):
                keys = {r["계약번호"] for r in rows}
                with st.spinner("프로젝트를 저장하는 중…"):
                    io_.replace_rows(SHEET_PROJECTS, lambda r: str(r[0]).strip() in keys,
                                     [[r.get(c, "") for c in PROJECT_COLS] for r in rows])
                    if wrows:
                        wkeys = {(r[0], r[1]) for r in wrows}
                        io_.replace_rows(SHEET_WEEKLY, lambda r: (str(r[0]).strip(), (to_date(r[1]) or dt.date.min).isoformat()) in wkeys, wrows)
                st.success(f"프로젝트 {len(rows)}건" + (f", 주간보고 {len(wrows)}건" if wrows else "") + "을 저장했습니다.")
    with tabs[1]:
        st.caption("새 프로젝트에 마일스톤을 만들 때 쓰는 표준 목록입니다. **간격(일)**이 표준 납기·검토 기간입니다 "
                   "(예: 수배전반 입고 = 기자재 발주 + 56일). 이미 만든 프로젝트에는 영향이 없습니다.")
        t = tpl.copy()
        t["순번"] = t["순번"].apply(lambda v: to_int(v, None))
        t["간격(일)"] = t["간격(일)"].apply(lambda v: to_int(v, None))
        t = t.sort_values(["템플릿", "순번"], kind="stable").reset_index(drop=True)
        ed = st.data_editor(
            t, key="pmt_tpl_editor", num_rows="dynamic", hide_index=True, use_container_width=True, height=560, disabled=not is_admin,
            column_config={
                "템플릿": st.column_config.TextColumn(width="small", required=True),
                "순번": st.column_config.NumberColumn(width="small", step=1),
                "단계": st.column_config.SelectboxColumn(options=STAGES, width="small"),
                "종류": st.column_config.SelectboxColumn(options=KINDS, width="small"),
                "수행": st.column_config.SelectboxColumn(options=ACTORS, width="small"),
                "관계": st.column_config.SelectboxColumn(options=RELATIONS, width="small"),
                "간격(일)": st.column_config.NumberColumn(width="small", step=1),
            },
        )
        b1, b2 = st.columns([1, 4])
        with b1:
            if st.button("표준 마일스톤 저장", type="primary", disabled=not is_admin, key="pmt_tpl_save"):
                ed = ed[ed["항목"].astype(str).str.strip().ne("") & ed["항목"].notna()]
                io_.write_table(SHEET_TPL, ed)
                st.success("저장했습니다.")
                st.rerun()
        with b2:
            if is_admin and st.button("기본값으로 되돌리기", key="pmt_tpl_reset"):
                io_.write_table(SHEET_TPL, pd.DataFrame(DEFAULT_TEMPLATES, columns=TPL_COLS))
                st.session_state.pop("pmt_tpl_editor", None)
                st.success("기본 목록으로 되돌렸습니다.")
                st.rerun()
    with tabs[2]:
        st.caption("통합관리 엑셀에 없는 프로젝트(수주 예정 건 등)를 직접 등록합니다.")
        _project_form(io_, {}, is_new=True)
    with tabs[3]:
        if projects.empty:
            st.info("등록된 프로젝트가 없습니다.")
        else:
            cnt = ms.groupby("계약번호").size() if not ms.empty else pd.Series(dtype=int)
            lst = projects.copy()
            lst["마일스톤"] = lst["계약번호"].map(cnt).fillna(0).astype(int)
            st.dataframe(lst[["계약번호", "프로젝트명", "담당PM", "관리상태", "계약금액(억)", "계약준공일", "계약종료일", "마일스톤", "수정일"]],
                         hide_index=True, use_container_width=True)
            if is_admin:
                with st.expander("프로젝트 삭제"):
                    del_key = st.selectbox("삭제할 프로젝트", ["선택"] + lst["계약번호"].astype(str).tolist(),
                                           format_func=lambda k: k if k == "선택" else project_label(lst[lst["계약번호"].astype(str) == k].iloc[0]),
                                           key="pmt_del_key")
                    conf = st.checkbox("마일스톤과 주간보고까지 영구 삭제합니다", key="pmt_del_conf")
                    if st.button("삭제", disabled=(del_key == "선택" or not conf), key="pmt_del_go"):
                        for sheet in (SHEET_MS, SHEET_WEEKLY, SHEET_PROJECTS):
                            io_.replace_rows(sheet, lambda r: str(r[0]).strip() == del_key, [])
                        st.success("삭제했습니다.")
                        st.rerun()
