"""PM 공정관리 — 게이트 · 마일스톤 · 주간보고 · 보고 장표 (app.py 에서 호출).

구글 시트 `pms_db` 안의 시트 6개를 사용한다.
  PM_Projects    프로젝트 1건 = 1행 (계약번호 기준)
  PM_Milestones  마일스톤·체크리스트 1건 = 1행 (계약번호 + 항목)
  PM_Weekly      주간보고 1건 = 1행 (계약번호 + 보고주 월요일)
  PM_Templates   표준 마일스톤·게이트 체크리스트 (템플릿 + 순번)
  PM_Gates       게이트 1건 = 1행 (계약번호 + 단계), 상태 = 요청 / 승인 / 반려
  PM_Users       로그인 아이디 ↔ 이름 · 역할

날짜는 모두 'YYYY-MM-DD' 문자열(RAW)로 저장한다.
화면은 통합관리 엑셀(PM_WebUI)과 같은 모양·번호 체계(03 상세관리, 04 DB 관리, 05 PM 대시보드, 06 주간보고 장표)를 쓴다.
"""

from __future__ import annotations

import datetime as dt
import html
import io
import re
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
SHEET_GATES = "PM_Gates"
SHEET_USERS = "PM_Users"
PM_SYSTEM_SHEETS = [SHEET_PROJECTS, SHEET_MS, SHEET_WEEKLY, SHEET_TPL, SHEET_GATES, SHEET_USERS]

# 메뉴 이름 = 통합관리 엑셀 화면 번호
MENU_PROJECT = "03 상세관리"
MENU_SETUP = "04 DB 관리"
MENU_DASHBOARD = "05 PM 대시보드"
MENU_REPORT = "06 주간보고 장표"
PM_MENUS = [MENU_PROJECT, MENU_SETUP, MENU_DASHBOARD, MENU_REPORT]

PROJECT_COLS = [
    "계약번호", "프로젝트명", "담당PM", "부PM", "사업유형", "설치유형", "발주처",
    "공동도급", "분담메모", "계약금액(억)", "계약일", "계약준공일", "계약종료일",
    "개발행위만료", "발전허가만료", "지원사업만료", "REC허가기한", "REC준공기한", "관리상태", "비고", "수정일", "동기화일",
]
MS_COLS = [
    "계약번호", "순번", "단계", "항목", "종류", "수행", "계획일", "실적일",
    "기준항목", "관계", "간격(일)", "검토자", "증빙", "메모", "키", "해당없음", "수정일",
]
# 통합관리 엑셀 DB_PM주간과 맞춘 칸: 공정률 = 실제 공정률(%), 이슈·지원요청 = 주요 이슈, 경영진요청 = 경영진 요청
WEEKLY_COLS = ["계약번호", "보고주", "금주", "차주", "이슈·지원요청", "작성자", "저장시각", "공정률", "경영진요청"]
TPL_COLS = ["템플릿", "순번", "단계", "항목", "종류", "수행", "기준항목", "관계", "간격(일)", "키", "설명", "적용"]
GATE_COLS = ["계약번호", "단계", "상태", "요청자", "요청일", "요청메모", "확인자", "확인일", "확인의견"]
USER_COLS = ["아이디", "이름", "역할"]

SHEET_COLS = {
    SHEET_PROJECTS: PROJECT_COLS,
    SHEET_MS: MS_COLS,
    SHEET_WEEKLY: WEEKLY_COLS,
    SHEET_TPL: TPL_COLS,
    SHEET_GATES: GATE_COLS,
    SHEET_USERS: USER_COLS,
}

KINDS = ["필수", "기준", "돈"]
ACTORS = ["우리", "설계", "시공", "발주처", "한전", "인허가청", "우리·설계", "우리·한전", "우리·구성사"]
RELATIONS = ["", "선행", "기한"]
STATES = ["진행", "보류", "준공", "관리종료", "취소"]
ACTIVE_STATES = ["진행", "보류"]
STAGES = ["인수인계", "인허가", "설계·발주", "시공", "검사", "준공·정산", "수금", "상시"]
GATE_STAGES = [s for s in STAGES if s != "상시"]   # 게이트로 넘는 단계
END_STAGE = "관리종료"                               # 마지막 게이트(수금)까지 승인된 상태
STAGE_NO = {s: "①②③④⑤⑥⑦"[i] for i, s in enumerate(GATE_STAGES)}
ROLE_LEAD = "팀장"
ROLES = [ROLE_LEAD, "PM"]
GATE_REQ, GATE_OK, GATE_NG = "요청", "승인", "반려"
RULE_COLS = ["순번", "단계", "항목", "종류", "수행", "기준항목", "관계", "간격(일)", "키"]  # 팀장만 바꾸는 칸

PROJECT_DATE_FIELDS = ["계약일", "계약준공일", "계약종료일", "개발행위만료", "발전허가만료", "지원사업만료", "REC허가기한", "REC준공기한"]

# REC 설비확인 기한 — 에너지공단 콜센터 확인(2026.12): 발전사업허가 2026년 안 + 준공 2027년 안이면 REC 설비확인·발급 가능.
# 넘기면 PPA 또는 중앙계약시장 검토. 판매용(발전사업 · 공공·수상) 프로젝트에 기본 적용, 프로젝트 정보에서 바꿀 수 있음.
REC_DEFAULTS = {"REC허가기한": "2026-12-31", "REC준공기한": "2027-12-31"}
REC_SOURCE = "에너지공단 확인(26.12): 허가 26년 내 · 준공 27년 내 → REC 설비확인 가능"
EXPIRY_DONE_BY = {"REC허가기한": "발전사업허가", "REC준공기한": "FINISH"}  # 이 항목 실적이 있으면 경고 안 함
EXPIRY_FIELDS = [
    ("REC허가기한", "REC 발전허가 기한"),
    ("REC준공기한", "REC 준공 기한"),
    ("계약종료일", "계약기간 종료"),
    ("개발행위만료", "개발행위허가 만료"),
    ("발전허가만료", "발전사업허가 준비기간 만료"),
    ("지원사업만료", "지원사업 기간 만료"),
]
FINISH_KEY = "FINISH"
SOON_DAYS = 7
EXPIRY_WARN_DAYS = 60
EXPIRY_ALERT_DAYS = 30

# 통합관리 엑셀(PM_WebUI) 색
C_NAVY = "#112B3E"
C_NAVY2 = "#18394E"
C_TEAL = "#176F7C"
C_MINT = "#57C7BA"
C_LIGHT = "#E7EEF1"
C_GROUND = "#F1F5F8"
C_BAR = "#85B1BD"
C_INPUT = "#FFF4D6"
C_TEXT = "#203B4C"
C_MUTED = "#6D8291"
C_ORANGE = "#A66B24"
C_RED = "#B42318"
C_MISSING = "#FBE9E7"
COLOR_RED = C_RED
COLOR_AMBER = "#E9B36A"
COLOR_GREEN = C_TEAL
COLOR_GRAY = C_MUTED
COLOR_PURPLE = C_NAVY2
COLOR_LEAD = "#D6E6EB"

# ---------------------------------------------------------------------------
# 표준 마일스톤 = 게이트 체크리스트 (처음 실행 시 PM_Templates 에 기록, 이후 04 DB 관리에서 수정)
#   종류 필수 : 실적일 + 증빙 + 검토자 가 있어야 게이트 통과
#   종류 기준·돈 : 실적일이 있어야 게이트 통과
#   "해당 시" 항목은 해당 없음 체크 + 사유(증빙 또는 메모)로 통과
# ---------------------------------------------------------------------------

# 사업 유형 — 유형마다 게이트·공정 체크리스트가 다르다 (PM_Templates '적용' 칸)
BIZ_POWER, BIZ_SELF, BIZ_SUPPORT, BIZ_HOUSE, BIZ_PUBLIC = "발전사업", "자가소비", "지원사업", "주택지원", "공공·수상"
BIZ_TYPES = [BIZ_POWER, BIZ_SELF, BIZ_SUPPORT, BIZ_HOUSE, BIZ_PUBLIC]
BIZ_DESC = {
    BIZ_POWER: "발전사업 (RPS·PPA 판매) — 발전사업허가 · 개발행위 · 계통연계 · REC",
    BIZ_SELF: "자가소비 (지붕·공장) — 허가·REC 없음, 한전 병렬(상계) · 공사계획 신고",
    BIZ_SUPPORT: "지원사업 (건물·융복합) — 자가소비 + 에너지공단 협약 · 설치확인 · 모니터링 · 보조금",
    BIZ_HOUSE: "주택지원 — 지원사업 간소화 (소규모)",
    BIZ_PUBLIC: "공공·수상 — 발전사업 + 개발행위 심의 · 설계심의 · 점용허가",
}
BIZ_HINTS = [  # 프로젝트명으로 사업 유형 추정 (앞에서부터)
    (BIZ_HOUSE, ["주택지원"]),
    (BIZ_SUPPORT, ["건물지원", "융복합", "지원사업", "보급사업"]),
    (BIZ_PUBLIC, ["수상", "공공", "관급"]),
    (BIZ_SELF, ["자가소비", "자가용", "지붕", "사무동", "공장", "주차장"]),
]

_ALL = ""                                                    # 모든 유형
_SALE = f"{BIZ_POWER}, {BIZ_PUBLIC}"                         # 판매용 발전소
_ONSITE = f"{BIZ_SELF}, {BIZ_SUPPORT}, {BIZ_HOUSE}"          # 자가용
_GRANT = f"{BIZ_SUPPORT}, {BIZ_HOUSE}"                       # 지원사업
_NOT_HOUSE = f"{BIZ_POWER}, {BIZ_SELF}, {BIZ_SUPPORT}, {BIZ_PUBLIC}"


def _t(tpl, no, stage, item, kind, actor, ref="", rel="", gap="", key="", desc="", ap=_ALL):
    return [tpl, no, stage, item, kind, actor, ref, rel, gap, key, desc, ap]


BASE_TEMPLATE = "표준"
DEFAULT_TEMPLATES = [
    # ① 인수인계 → 인허가
    _t(BASE_TEMPLATE, 10, "인수인계", "계약 핵심조건 정리", "필수", "우리", "계약일", "기한", 7, desc="계약기간·지체상금·하자·성능보증 요약표"),
    _t(BASE_TEMPLATE, 20, "인수인계", "기간·만료일 입력", "필수", "우리", "계약일", "기한", 7, desc="프로젝트 정보에 계약·허가·지원사업 날짜 입력"),
    _t(BASE_TEMPLATE, 30, "인수인계", "공동도급 책임 분담표", "필수", "우리·구성사", "계약일", "기한", 14, desc="단독이면 해당 없음", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 40, "인수인계", "승인 실행예산", "필수", "우리", "계약일", "기한", 14, desc="승인 문서번호", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 50, "인수인계", "마일스톤 계획일 입력", "필수", "우리", "계약일", "기한", 14, desc="공정표 계획일 입력 완료"),
    _t(BASE_TEMPLATE, 60, "인수인계", "초기 리스크 3가지", "필수", "우리", "계약일", "기한", 14, desc="리스크 메모", ap=_NOT_HOUSE),
    # ② 인허가 → 설계·발주
    _t(BASE_TEMPLATE, 110, "인허가", "발전사업허가", "필수", "우리", "REC허가기한", "기한", 0, desc="허가증 번호, 준비기간 만료일 · REC 받으려면 26년 안에 허가", ap=_SALE),
    _t(BASE_TEMPLATE, 120, "인허가", "개발행위허가", "필수", "인허가청", desc="허가번호, 만료일", ap=_SALE),
    _t(BASE_TEMPLATE, 130, "인허가", "계통연계 신청·용량 회신", "필수", "한전", desc="한전 접수번호, 회신 공문", ap=_SALE),
    _t(BASE_TEMPLATE, 135, "인허가", "한전 병렬(상계) 신청", "필수", "우리·한전", desc="자가용 병렬·역송 여부, 한전 접수번호", ap=_ONSITE),
    _t(BASE_TEMPLATE, 140, "인허가", "허가 조건 정리", "필수", "우리", desc="조건부 허가 내용 목록", ap=_SALE),
    _t(BASE_TEMPLATE, 141, "인허가", "개발행위 심의", "기준", "인허가청", ap=BIZ_PUBLIC),
    _t(BASE_TEMPLATE, 142, "인허가", "설계심의·내역 확정", "기준", "발주처", "개발행위 심의", "선행", 30, ap=BIZ_PUBLIC),
    _t(BASE_TEMPLATE, 143, "인허가", "계약금액 변경", "돈", "발주처", "설계심의·내역 확정", "선행", 30, ap=BIZ_PUBLIC),
    _t(BASE_TEMPLATE, 144, "인허가", "산지전용·도로점용 허가", "기준", "인허가청", desc="해당 시", ap=BIZ_PUBLIC),
    _t(BASE_TEMPLATE, 150, "인허가", "지원사업 선정·협약", "필수", "우리", desc="에너지공단·지자체 협약서", ap=_GRANT),
    _t(BASE_TEMPLATE, 155, "인허가", "설치계획서 제출·승인", "필수", "우리", desc="에너지공단 설치계획 승인", ap=_GRANT),
    _t(BASE_TEMPLATE, 160, "인허가", "PPA·REC 계약", "필수", "발주처", desc="계약서", ap=BIZ_POWER),
    # ③ 설계·발주 → 시공 (발주 전 검증)
    _t(BASE_TEMPLATE, 210, "설계·발주", "구조안전 검토", "필수", "설계", "착공 (착공계 제출)", "기한", -14, desc="구조검토서 번호 · 지붕은 건축물 하중 확인"),
    _t(BASE_TEMPLATE, 220, "설계·발주", "전기설계", "필수", "우리", "기자재 발주", "기한", -7, desc="직병렬·인버터 입력조건 검토, 설계사 회신 메일 날짜 (사고 사례)"),
    _t(BASE_TEMPLATE, 230, "설계·발주", "수배전반 사양·한전 협의", "필수", "우리·한전", "기자재 발주", "기한", -7, desc="협의록 · 기존 수전설비 연계 확인", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 240, "설계·발주", "도면 최종 승인본", "필수", "발주처", "착공 (착공계 제출)", "기한", -7, desc="승인 도면 Rev 번호", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 250, "설계·발주", "기자재 사양 승인", "필수", "우리", "기자재 발주", "기한", -7, desc="모듈·인버터 승인원 · 지원사업은 인증 제품 확인"),
    _t(BASE_TEMPLATE, 260, "설계·발주", "기자재 발주", "필수", "우리", desc="PO 번호 · 확정 납기는 입고 계획일에 입력"),
    _t(BASE_TEMPLATE, 265, "설계·발주", "공사계획 신고(인가)", "필수", "우리", "착공 (착공계 제출)", "기한", -14, desc="전기설비 공사계획 신고 · 대상 용량 확인", ap=_NOT_HOUSE),
    # ④ 시공 → 검사
    _t(BASE_TEMPLATE, 310, "시공", "착공 (착공계 제출)", "필수", "시공", desc="착공계 제출 공문"),
    _t(BASE_TEMPLATE, 320, "시공", "안전관리계획·위험성평가", "필수", "시공", "착공 (착공계 제출)", "기한", 0, desc="계획서", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 330, "시공", "모듈·인버터 입고", "기준", "우리", "기자재 발주", "선행", 42, desc="간격 = 표준 납기(일)"),
    _t(BASE_TEMPLATE, 340, "시공", "수배전반 입고", "기준", "우리", "기자재 발주", "선행", 56, desc="간격 = 표준 납기(일)", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 350, "시공", "기자재 입고 검수", "필수", "우리", "모듈·인버터 입고", "기한", 3, desc="모듈·인버터·수배전반 검수서"),
    _t(BASE_TEMPLATE, 360, "시공", "설계 변경 기록", "필수", "우리·설계", desc="해당 시 · 변경 도면·승인"),
    _t(BASE_TEMPLATE, 370, "시공", "기성 청구", "돈", "우리", desc="청구 문서번호", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 380, "시공", "펀치리스트 작성", "필수", "시공", "사용전검사", "기한", -14, desc="펀치리스트", ap=_NOT_HOUSE),
    # ⑤ 검사 → 준공·정산
    _t(BASE_TEMPLATE, 410, "검사", "사용전검사 서류 준비", "필수", "우리", "사용전검사", "기한", -7, desc="서류 목록"),
    _t(BASE_TEMPLATE, 420, "검사", "사용전검사", "필수", "우리", "기자재 입고 검수", "선행", 14, desc="합격증 번호"),
    _t(BASE_TEMPLATE, 430, "검사", "한전 연계·계량기 봉인", "필수", "한전", "사용전검사", "선행", 5, desc="연계 일자"),
    _t(BASE_TEMPLATE, 440, "검사", "시운전·성능 확인", "필수", "시공", "한전 연계·계량기 봉인", "기한", 3, desc="시운전 기록"),
    _t(BASE_TEMPLATE, 445, "검사", "설치확인 신청", "필수", "우리", "한전 연계·계량기 봉인", "선행", 7, desc="에너지공단 설치확인 · 확인서 번호", ap=_GRANT),
    _t(BASE_TEMPLATE, 446, "검사", "모니터링(RTU) 연계 확인", "필수", "시공", "한전 연계·계량기 봉인", "기한", 7, desc="모니터링 연계 화면·확인 메일", ap=_GRANT),
    _t(BASE_TEMPLATE, 450, "검사", "정밀안전진단", "필수", "시공", desc="해당 시 · 진단서", ap=_SALE),
    # ⑥ 준공·정산 → 수금
    _t(BASE_TEMPLATE, 510, "준공·정산", "펀치리스트 종결", "필수", "시공", "준공검사·준공계", "기한", -7, desc="종결 확인서", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 520, "준공·정산", "준공검사·준공계", "필수", "발주처", "한전 연계·계량기 봉인", "선행", 7, key=FINISH_KEY, desc="준공 확인서"),
    _t(BASE_TEMPLATE, 530, "준공·정산", "준공도서 제출", "필수", "우리", "준공검사·준공계", "기한", 14, desc="준공도면·매뉴얼 제출 공문"),
    _t(BASE_TEMPLATE, 540, "준공·정산", "하자보증증권 발행", "필수", "우리", "준공검사·준공계", "기한", 14, desc="증권 번호"),
    _t(BASE_TEMPLATE, 550, "준공·정산", "실행예산 대비 정산", "필수", "우리", "준공검사·준공계", "기한", 30, desc="정산서", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 560, "준공·정산", "설비확인·REC", "필수", "우리", "준공검사·준공계", "선행", 7, desc="설비확인서", ap=_SALE),
    _t(BASE_TEMPLATE, 570, "준공·정산", "10분 회고", "필수", "우리", "준공검사·준공계", "기한", 14, desc="잘된 점, 다음에 체크리스트에 추가할 항목"),
    # ⑦ 수금 → 관리종료
    _t(BASE_TEMPLATE, 610, "수금", "잔금 청구", "돈", "우리", "준공검사·준공계", "선행", 7, desc="청구 문서번호"),
    _t(BASE_TEMPLATE, 620, "수금", "잔금 수금", "돈", "발주처", "잔금 청구", "선행", 30, desc="입금 확인"),
    _t(BASE_TEMPLATE, 625, "수금", "보조금 정산", "돈", "우리", "준공검사·준공계", "선행", 30, desc="보조금 정산 서류 제출 · 입금 확인", ap=_GRANT),
    _t(BASE_TEMPLATE, 630, "수금", "유보금·보증금 반환 일정", "필수", "우리", desc="일정 메모", ap=_NOT_HOUSE),
    _t(BASE_TEMPLATE, 640, "수금", "하자 대응 연락처 인계", "필수", "우리", desc="O&M 인계 메모"),
    # 상시 — 단계와 무관, 기한 경고로 관리
    _t(BASE_TEMPLATE, 905, "상시", "REC 판매 방식 판단", "필수", "우리", "REC준공기한", "기한", -90,
       desc="27년 안 준공이 어려우면 PPA·중앙계약시장 검토 후 실적일 입력 (에너지공단 확인 26.12)", ap=_SALE),
    _t(BASE_TEMPLATE, 910, "상시", "계약기간 종료 검토", "필수", "우리", "계약종료일", "기한", -30, desc="변경계약 여부 판단 후 실적일 입력 (사고 사례)"),
    _t(BASE_TEMPLATE, 920, "상시", "지원사업 기간 연장 판단", "필수", "우리", "지원사업만료", "기한", -60, desc="기간 내 준공이 어려우면 연장 신청", ap=_GRANT),
]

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


def to_pct(v, fraction: bool = False) -> Optional[float]:
    """공정률 칸 → 0~100. '96', '96%', 0.96 허용. fraction=True 면 엑셀 비율(0~1, 1=100%)로 읽는다."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip().replace("%", "")
    if not s or s.lower() == "nan":
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    if (fraction and x <= 1.0001) or (0 <= x <= 1 and "." in s):
        x *= 100
    return max(0.0, min(100.0, x))


def fmt_pct(v) -> str:
    p = to_pct(v)
    return "" if p is None else f"{p:.0f}%"


def cell_str(v) -> str:
    """시트에 기록할 문자열."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Y" if v else ""
    if isinstance(v, float) and pd.isna(v):
        return ""
    if isinstance(v, (dt.date, dt.datetime, pd.Timestamp)):
        d = to_date(v)
        return d.isoformat() if d else ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v)
    return "" if s in ("nan", "None", "NaT") else s


def is_na(v) -> bool:
    """마일스톤 '해당없음' 칸."""
    if isinstance(v, bool):
        return v
    return str(v or "").strip().upper() in ("Y", "TRUE", "1", "O", "V")


def blank(v) -> bool:
    return not cell_str(v).strip()


def monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def fmt_d(d: Optional[dt.date]) -> str:
    return d.strftime("%y.%m.%d") if d else ""


def today_kst() -> dt.date:
    return (dt.datetime.utcnow() + dt.timedelta(hours=9)).date()


def now_kst_str() -> str:
    return (dt.datetime.utcnow() + dt.timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")


def week_label(mon: dt.date) -> str:
    """통합관리 엑셀과 같은 주차 표기: 2026년 12월 1주차 | 12.07"""
    return f"{mon.year}년 {mon.month}월 {(mon.day - 1) // 7 + 1}주차 | {mon.strftime('%m.%d')}"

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
    if "해당없음" not in df.columns:
        df["해당없음"] = ""
    df["_no"] = df["순번"].apply(lambda v: to_int(v, 9999))
    df = df.sort_values("_no", kind="stable").drop(columns="_no").reset_index(drop=True)
    res = resolve_schedule(df, project)
    dues, exps, states, levels, leads = [], [], [], [], []
    for _, r in df.iterrows():
        name = str(r.get("항목", "")).strip()
        rr = res.get(name) or Resolved(None, None, None)
        if is_na(r.get("해당없음")):
            stt, lvl = "해당 없음", 0
        else:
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


def with_rec_defaults(project: dict) -> dict:
    """판매용(발전사업 · 공공·수상) 프로젝트는 REC 기한이 비어 있으면 기본값을 쓴다 (계산용, 시트는 그대로)."""
    if str(project.get("사업유형", "")).strip() not in (BIZ_POWER, BIZ_PUBLIC):
        return project
    out = dict(project)
    for f, v in REC_DEFAULTS.items():
        if not str(out.get(f, "") or "").strip():
            out[f] = v
    return out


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
    done = {}
    if not computed.empty:
        for _, r in computed.iterrows():
            if to_date(r.get("실적일")) or is_na(r.get("해당없음")):
                done[str(r["항목"]).strip()] = True
                if str(r.get("키", "")).upper() == FINISH_KEY:
                    done[FINISH_KEY] = True
    rec_end = to_date(project.get("REC준공기한"))
    if finish and rec_end and finish > rec_end and not done.get(FINISH_KEY):
        alerts.append({"구분": "REC 준공 기한 초과", "날짜": rec_end,
                       "내용": f"예상 준공 {fmt_d(finish)} — REC 설비확인 불가, PPA·중앙계약시장 검토", "등급": 2})
    for field, label in EXPIRY_FIELDS:
        d = to_date(project.get(field))
        if not d or done.get(EXPIRY_DONE_BY.get(field, "")):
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


def next_milestone(comp: pd.DataFrame) -> Optional[dict]:
    """실적이 없는 가장 이른 항목."""
    if comp.empty:
        return None
    best = None
    for _, r in comp.iterrows():
        if is_na(r.get("해당없음")) or to_date(r.get("실적일")):
            continue
        d = r["예상일"] or r["기한일"]
        if d and (best is None or d < best["날짜"]):
            best = {"항목": r["항목"], "날짜": d, "상태": r["상태"]}
    return best


INPUT_COLS = ["계획일", "실적일", "증빙", "검토자", "메모", "해당없음"]  # PM 입력 칸 (다시 만들 때 옮김)


def guess_biz(project: dict) -> str:
    """프로젝트 사업유형 칸 → 없으면 프로젝트명으로 추정 → 그래도 없으면 발전사업."""
    cur = str(project.get("사업유형", "")).strip()
    if cur in BIZ_TYPES:
        return cur
    text = " ".join(str(project.get(c, "")) for c in ("사업유형", "프로젝트명", "설치유형"))
    for biz, hints in BIZ_HINTS:
        if any(h in text for h in hints):
            return biz
    return BIZ_POWER


def applies(ap, biz: str) -> bool:
    """PM_Templates '적용' 칸: 비었거나 '전체'면 모든 유형, 아니면 쉼표로 나열한 유형만."""
    text = str(ap or "").strip()
    return not text or text == "전체" or biz in [x.strip() for x in text.split(",")]


def build_from_templates(templates: pd.DataFrame, biz: str, key: str, skip: Optional[set] = None,
                         carry: Optional[dict] = None) -> list[list[str]]:
    """사업 유형에 맞는 표준 항목으로 PM_Milestones 행 생성.
    skip  = 이미 있는 항목명(건너뜀)
    carry = 항목명 → 기존 행: 계획일·실적일·증빙·검토자·메모·해당없음을 옮겨 담는다 (다시 만들기)."""
    t = templates.copy()
    if "적용" not in t.columns:
        t["적용"] = ""
    t = t[t["적용"].apply(lambda v: applies(v, biz))]
    t["_no"] = t["순번"].apply(lambda v: to_int(v, 9999))
    t = t.sort_values("_no", kind="stable").drop_duplicates(subset=["항목"], keep="first")
    if skip:
        t = t[~t["항목"].astype(str).str.strip().isin(skip)]
    stamp = now_kst_str()
    rows = []
    for _, r in t.iterrows():
        row = {c: "" for c in MS_COLS}
        row.update({
            "계약번호": key, "순번": r["_no"], "단계": r["단계"], "항목": r["항목"], "종류": r["종류"],
            "수행": r["수행"], "기준항목": r["기준항목"], "관계": r["관계"], "간격(일)": r["간격(일)"],
            "메모": r.get("설명", ""), "키": r["키"], "수정일": stamp,
        })
        old = (carry or {}).get(str(r["항목"]).strip())
        if old is not None:
            for c in INPUT_COLS:
                v = cell_str(old.get(c, ""))
                if v.strip():
                    row[c] = v
        rows.append([cell_str(row[c]) for c in MS_COLS])
    return rows


def has_input(r) -> bool:
    return any(cell_str(r.get(c, "")).strip() for c in ("계획일", "실적일", "증빙", "검토자")) or is_na(r.get("해당없음"))

# ---------------------------------------------------------------------------
# 게이트
# ---------------------------------------------------------------------------

def check_item(r) -> tuple[bool, str]:
    """게이트 판정: (통과, 부족한 것)."""
    if is_na(r.get("해당없음")):
        reason = cell_str(r.get("증빙")).strip() or cell_str(r.get("메모")).strip()
        return (True, "해당 없음") if reason else (False, "해당 없음 사유 없음")
    need = ["실적일"] + (["증빙", "검토자"] if str(r.get("종류", "")).strip() == "필수" else [])
    miss = [c for c in need if blank(r.get(c))]
    return (not miss, "✓" if not miss else " · ".join(f"{m} 없음" for m in miss))


def gate_checklist(comp: pd.DataFrame, stage: str) -> pd.DataFrame:
    if comp.empty:
        return pd.DataFrame(columns=["판정", "항목", "종류", "수행", "실적일", "증빙", "검토자", "부족", "_ok"])
    rows = []
    for _, r in comp[comp["단계"].astype(str) == stage].iterrows():
        ok, why = check_item(r)
        rows.append({
            "판정": "✓" if ok else "✕", "항목": r["항목"], "종류": r["종류"], "수행": r["수행"],
            "실적일": to_date(r.get("실적일")), "증빙": cell_str(r.get("증빙")), "검토자": cell_str(r.get("검토자")),
            "부족": "" if ok else why, "_ok": ok,
        })
    out = pd.DataFrame(rows, columns=["판정", "항목", "종류", "수행", "실적일", "증빙", "검토자", "부족", "_ok"])
    out["실적일"] = out["실적일"].apply(fmt_d)
    return out


def gate_state(gates: pd.DataFrame, key: str) -> dict:
    """현재 단계 = 승인되지 않은 첫 단계. row = 현재 단계의 게이트 행(요청/반려) 또는 None."""
    g = gates[gates["계약번호"].astype(str).str.strip() == key] if not gates.empty else gates
    by_stage = {str(r["단계"]): r.to_dict() for _, r in g.iterrows()}
    approved = {s: by_stage[s] for s in GATE_STAGES if s in by_stage and by_stage[s].get("상태") == GATE_OK}
    current = next((s for s in GATE_STAGES if s not in approved), END_STAGE)
    row = by_stage.get(current) if current != END_STAGE else None
    return {"approved": approved, "current": current, "row": row,
            "pending": bool(row and row.get("상태") == GATE_REQ),
            "rejected": bool(row and row.get("상태") == GATE_NG)}


def next_stage(stage: str) -> str:
    if stage not in GATE_STAGES:
        return END_STAGE
    i = GATE_STAGES.index(stage)
    return GATE_STAGES[i + 1] if i + 1 < len(GATE_STAGES) else END_STAGE


def stage_label(stage: str) -> str:
    return f"{STAGE_NO.get(stage, '')} {stage}".strip()


def gate_rows_for_stage_set(existing: pd.DataFrame, key: str, target: str, who: str) -> list[list[str]]:
    """프로젝트 현재 단계를 target 으로 지정: 앞 단계는 승인(기존 승인 기록은 유지), target 이후 기록은 지움."""
    stamp = now_kst_str()
    g = existing[existing["계약번호"].astype(str).str.strip() == key] if not existing.empty else existing
    by_stage = {str(r["단계"]): r.to_dict() for _, r in g.iterrows()}
    upto = GATE_STAGES if target == END_STAGE else GATE_STAGES[:GATE_STAGES.index(target)]
    rows = []
    for s in upto:
        old = by_stage.get(s)
        if old and old.get("상태") == GATE_OK:
            rows.append([cell_str(old.get(c, "")) for c in GATE_COLS])
        else:
            rows.append([key, s, GATE_OK, "", "", "", who, stamp, "기존 프로젝트 단계 지정"])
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
        """PM 시트가 없으면 만든다 (세션당 1회 확인)."""
        if st.session_state.get("pmt_sheets_ready_v2"):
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
            if name == SHEET_USERS:
                rows += default_user_rows()
            self.safe_call(ws.update, values=rows, range_name="A1", value_input_option="RAW")
            created = True
        if created:
            self.refresh(None)
        st.session_state["pmt_sheets_ready_v2"] = True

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
        body = [r[:len(header)] for r in body]
        df = pd.DataFrame(body, columns=header) if body else pd.DataFrame(columns=header)
        df = df.loc[:, ~df.columns.duplicated()]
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
        width = max(len(r) for r in rows)
        if getattr(ws, "col_count", width) < width:
            self.safe_call(ws.add_cols, width - ws.col_count)
        self.safe_call(ws.clear)
        self.safe_call(ws.update, values=rows, range_name="A1", value_input_option="RAW")

    def replace_rows(self, name: str, match: Callable[[list], bool], new_rows: list[list]) -> None:
        """match(row)==True 인 행을 지우고 new_rows 를 붙인다.
        저장 직전에 시트를 새로 읽으므로, 다른 프로젝트 행(다른 PM이 방금 저장한 내용 포함)은 그대로 남는다.
        헤더는 항상 현재 컬럼 정의로 다시 쓴다(새 컬럼 자동 추가)."""
        cols = SHEET_COLS[name]
        ws = self.safe_call(self.sh.worksheet, name)
        values = self._fresh_values(ws)
        header = [str(h).strip() for h in values[0]] if values else cols
        idx = {}
        for i, h in enumerate(header):
            idx.setdefault(h, i)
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


def default_user_rows() -> list[list[str]]:
    """PM_Users 처음 만들 때: 로그인 계정(secrets.passwords) 아이디를 채우고 이름은 비워 둔다."""
    try:
        ids = list(st.secrets.get("passwords", {}).keys())
    except Exception:
        ids = []
    return [[str(i), "", ROLE_LEAD if str(i).lower() == "admin" else "PM"] for i in ids]

# ---------------------------------------------------------------------------
# 공통 데이터 묶음 · 사용자
# ---------------------------------------------------------------------------

@dataclass
class Data:
    projects: pd.DataFrame
    ms: pd.DataFrame
    weekly: pd.DataFrame
    tpl: pd.DataFrame
    gates: pd.DataFrame
    users: pd.DataFrame


def load_all(io_: SheetIO) -> Data:
    io_.ensure()
    return Data(
        projects=io_.load(SHEET_PROJECTS), ms=io_.load(SHEET_MS), weekly=io_.load(SHEET_WEEKLY),
        tpl=io_.load(SHEET_TPL), gates=io_.load(SHEET_GATES), users=io_.load(SHEET_USERS),
    )


@dataclass
class Who:
    user_id: str
    name: str      # 담당PM 칸과 같은 이름 (없으면 "")
    lead: bool     # 팀장: 게이트 승인 · 기준 규칙 수정

    @property
    def label(self) -> str:
        return f"{self.user_id} ({self.name})" if self.name else self.user_id


def who_am_i(users: pd.DataFrame, user_id: str) -> Who:
    uid = str(user_id or "").strip()
    row = users[users["아이디"].astype(str).str.strip().str.lower() == uid.lower()] if not users.empty else users
    name = str(row.iloc[0]["이름"]).strip() if not row.empty else ""
    role = str(row.iloc[0]["역할"]).strip() if not row.empty else ""
    return Who(uid, name, uid.lower() == "admin" or role == ROLE_LEAD)


def pm_names(text) -> list[str]:
    return [x.strip() for x in re.split(r"[,/·]", str(text or "")) if x.strip()]


def mine_mask(projects: pd.DataFrame, name: str) -> pd.Series:
    """담당PM 이거나 부PM 에 이름이 있으면 내 프로젝트."""
    if not name or projects.empty:
        return pd.Series([False] * len(projects), index=projects.index)
    return projects.apply(lambda r: str(r["담당PM"]).strip() == name or name in pm_names(r["부PM"]), axis=1)


def project_label(p) -> str:
    pm = str(p.get("담당PM", "")).strip() or "미지정"
    return f"{p['계약번호']} · {p['프로젝트명']} ({pm})"


def compute_all(projects: pd.DataFrame, d: Data, today: dt.date) -> dict:
    """계약번호 → {project, computed, alerts, finish, slack, gate, next}."""
    out = {}
    groups = {k: g for k, g in d.ms.groupby("계약번호")} if not d.ms.empty else {}
    for _, p in projects.iterrows():
        key = str(p["계약번호"]).strip()
        pdict = with_rec_defaults(p.to_dict())
        comp = compute_project(groups.get(key, pd.DataFrame(columns=MS_COLS)), pdict, today)
        fin, slack = finish_slack(pdict, comp)
        out[key] = {
            "project": pdict, "computed": comp, "alerts": project_alerts(pdict, comp, today),
            "finish": fin, "slack": slack, "gate": gate_state(d.gates, key), "next": next_milestone(comp),
        }
    return out


def weekly_for(weekly: pd.DataFrame, key: str, week: dt.date) -> Optional[dict]:
    if weekly.empty:
        return None
    w = weekly[(weekly["계약번호"].astype(str) == key) & (weekly["보고주"].apply(to_date) == week)]
    return w.iloc[-1].to_dict() if not w.empty else None


def latest_weekly(weekly: pd.DataFrame, key: str, before: Optional[dt.date] = None) -> Optional[dict]:
    if weekly.empty:
        return None
    w = weekly[weekly["계약번호"].astype(str) == key].copy()
    w["_d"] = w["보고주"].apply(to_date)
    w = w[w["_d"].notna()]
    if before:
        w = w[w["_d"] < before]
    if w.empty:
        return None
    return w.sort_values("_d").iloc[-1].to_dict()


def latest_pct(weekly: pd.DataFrame, key: str) -> Optional[float]:
    if weekly.empty:
        return None
    w = weekly[(weekly["계약번호"].astype(str) == key) & (weekly["공정률"].astype(str).str.strip() != "")].copy()
    if w.empty:
        return None
    w["_d"] = w["보고주"].apply(to_date)
    return to_pct(w.sort_values("_d").iloc[-1]["공정률"])


def _open_project(key: str) -> None:
    st.session_state["pmt_project"] = key
    st.session_state["selected_menu"] = MENU_PROJECT

# ---------------------------------------------------------------------------
# 화면 공통 (통합관리 엑셀 모양)
# ---------------------------------------------------------------------------

_CSS = f"""
<style>
.pmt-head{{background:{C_NAVY};padding:14px 22px;display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:6px;margin:0 0 14px}}
.pmt-head .t1{{margin:0;font-size:19px;font-weight:700;color:#fff}}
.pmt-head .t2{{margin:3px 0 0;font-size:10px;letter-spacing:.25em;color:#B6D0DC}}
.pmt-head .wk{{margin:0;font-size:13px;color:#fff}}
.pmt-title{{display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:6px;margin:0 0 10px}}
.pmt-title h2{{margin:0;padding:0;font-size:23px;font-weight:700;color:{C_NAVY}}}
.pmt-title .en{{margin:2px 0 0;font-size:10px;letter-spacing:.12em;color:{C_MUTED}}}
.pmt-title .rt{{font-size:11px;color:{C_MUTED}}}
.pmt-tiles{{display:grid;gap:10px;margin:0 0 12px}}
.pmt-tile{{background:#fff;border:1px solid {C_LIGHT};padding:11px 14px}}
.pmt-tile .l{{margin:0;font-size:11px;color:{C_MUTED}}}
.pmt-tile .v{{margin:2px 0 0;font-size:25px;font-weight:700;color:{C_NAVY};line-height:1.25}}
.pmt-tile .v small{{font-size:13px;font-weight:400;color:{C_MUTED}}}
.pmt-tile .s{{margin:0;font-size:10.5px;color:{C_MUTED}}}
.pmt-tile.main{{background:{C_TEAL};border-color:{C_TEAL}}}
.pmt-tile.main .l,.pmt-tile.main .s,.pmt-tile.main .v small{{color:#D5EBEF}}
.pmt-tile.main .v{{color:#fff}}
.pmt-tile.red .v{{color:{C_RED}}}
.pmt-tile.amber .v{{color:{C_ORANGE}}}
.pmt-bar{{height:6px;background:{C_LIGHT};margin-top:6px}}
.pmt-bar div{{height:6px;background:{C_TEAL}}}
.pmt-band{{background:{C_NAVY};color:#fff;font-weight:700;padding:7px 12px;font-size:13px;margin:6px 0 6px}}
.pmt-band span{{font-weight:400;color:#B6D0DC}}
.pmt-stages{{display:flex;flex-wrap:wrap;background:#fff;margin:0 0 12px;border:1px solid {C_LIGHT}}}
.pmt-stages div{{flex:1 1 110px;padding:7px 11px;color:{C_MUTED}}}
.pmt-stages div p{{margin:0;font-size:10.5px}}
.pmt-stages div b{{font-size:13px}}
.pmt-stages .ok{{background:{C_MINT};color:{C_NAVY}}}
.pmt-stages .cur{{background:{C_TEAL};color:#fff}}
.pmt-stg{{display:grid;grid-template-columns:96px minmax(0,1fr) 44px;gap:10px;align-items:center;font-size:12.5px;margin:6px 0}}
.pmt-stg .b{{height:10px;background:{C_LIGHT}}}
.pmt-stg .b div{{height:10px;background:{C_TEAL}}}
div[data-testid="stButton"] button[kind="primary"],div[data-testid="stDownloadButton"] button[kind="primary"],div[data-testid="stFormSubmitButton"] button[kind="primary"]{{background:{C_TEAL};border-color:{C_TEAL};color:#fff}}
div[data-testid="stButton"] button[kind="primary"]:hover,div[data-testid="stDownloadButton"] button[kind="primary"]:hover,div[data-testid="stFormSubmitButton"] button[kind="primary"]:hover{{background:{C_NAVY};border-color:{C_NAVY}}}
@media (max-width:640px){{
.pmt-head{{padding:10px 14px}} .pmt-head .t1{{font-size:15px}} .pmt-head .t2{{display:none}} .pmt-head .wk{{font-size:11.5px}}
.pmt-title h2{{font-size:19px}} .pmt-tiles{{grid-template-columns:repeat(2,minmax(0,1fr)) !important}}
.pmt-tile .v{{font-size:20px}}
}}
.pmt-note{{background:{C_LIGHT};padding:8px 11px;font-size:12.5px;margin:0 0 8px}}
</style>
"""


def page_header(title: str, en: str, who: Who, right: str = "") -> None:
    wk = week_label(monday(today_kst()))
    st.markdown(
        _CSS
        + f'<div class="pmt-head"><div><p class="t1">SHINSUNG E&amp;G &nbsp;/&nbsp; 기술PM팀</p>'
        f'<p class="t2">TECHNICAL PM · PROJECT MANAGEMENT</p></div>'
        f'<p class="wk">{html.escape(wk)} &nbsp;·&nbsp; {html.escape(who.label)}{" · 팀장" if who.lead and who.name != ROLE_LEAD else ""}</p></div>'
        f'<div class="pmt-title"><div><h2>{html.escape(title)}</h2><p class="en">{html.escape(en)}</p></div>'
        f'<span class="rt">{html.escape(right)}</span></div>',
        unsafe_allow_html=True,
    )


def tiles(items: list[dict]) -> None:
    """items: {l: 라벨, v: 값, u: 단위/보조, s: 아래 설명, tone: main|red|amber|'', bar: 0~1}"""
    parts = []
    for it in items:
        bar = f'<div class="pmt-bar"><div style="width:{max(0, min(1, it["bar"])) * 100:.0f}%"></div></div>' if it.get("bar") is not None else ""
        unit = f' <small>{html.escape(str(it["u"]))}</small>' if it.get("u") else ""
        sub = f'<p class="s">{html.escape(str(it["s"]))}</p>' if it.get("s") else ""
        parts.append(f'<div class="pmt-tile {it.get("tone", "")}"><p class="l">{html.escape(str(it["l"]))}</p>'
                     f'<p class="v">{html.escape(str(it["v"]))}{unit}</p>{sub}{bar}</div>')
    st.markdown(f'<div class="pmt-tiles" style="grid-template-columns:repeat({len(items)},minmax(0,1fr))">{"".join(parts)}</div>',
                unsafe_allow_html=True)


def band(title: str, sub: str = "") -> None:
    s = f' &nbsp;|&nbsp; <span>{html.escape(sub)}</span>' if sub else ""
    st.markdown(f'<div class="pmt-band">{html.escape(title)}{s}</div>', unsafe_allow_html=True)


def stage_bar(gs: dict) -> None:
    cells = []
    for s in GATE_STAGES:
        ap = gs["approved"].get(s)
        if ap:
            when = to_date(ap.get("확인일"))
            cells.append(f'<div class="ok"><p>✓ 승인 {when.strftime("%m/%d") if when else ""}</p><b>{stage_label(s)}</b></div>')
        elif s == gs["current"]:
            note = "현재 · 확인 요청함" if gs["pending"] else ("현재 · 반려됨" if gs["rejected"] else "현재 단계")
            cells.append(f'<div class="cur"><p>{note}</p><b>{stage_label(s)}</b></div>')
        else:
            cells.append(f'<div><p>&nbsp;</p><b>{stage_label(s)}</b></div>')
    st.markdown(f'<div class="pmt-stages">{"".join(cells)}</div>', unsafe_allow_html=True)



def _fix_dates(df: pd.DataFrame) -> pd.DataFrame:
    """date·None 이 섞인 칸을 datetime 으로 바꿔 빈 날짜가 'None' 대신 빈칸으로 보이게."""
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object:
            vals = [v for v in df[c] if v is not None and not (isinstance(v, float) and pd.isna(v))]
            if vals and all(isinstance(v, dt.date) for v in vals):
                df[c] = pd.to_datetime(df[c], errors="coerce")
    return df


def show_df(data, **kw) -> None:
    if isinstance(data, pd.DataFrame):
        data = _fix_dates(data)
    elif hasattr(data, "data") and isinstance(getattr(data, "data"), pd.DataFrame):  # Styler
        data.data = _fix_dates(data.data)
    st.dataframe(data, **kw)


def _level_badge(level: int) -> str:
    return {2: "🔴", 1: "🟡"}.get(level, "")


def _scope_projects(projects: pd.DataFrame, who: Who, key: str, label: str = "범위") -> tuple[pd.DataFrame, str]:
    """내 프로젝트 / 팀 전체 / 담당자별 선택."""
    pms = sorted({str(x).strip() or "미지정" for x in projects["담당PM"]})
    has_mine = bool(who.name) and mine_mask(projects, who.name).any()
    opts = (["내 프로젝트"] if has_mine else []) + ["팀 전체"] + [f"담당: {p}" for p in pms]
    sel = st.selectbox(label, opts, key=key)
    if sel == "내 프로젝트":
        return projects[mine_mask(projects, who.name)], sel
    if sel.startswith("담당: "):
        nm = sel[len("담당: "):]
        return projects[projects["담당PM"].astype(str).str.strip().replace("", "미지정") == nm], sel
    return projects, sel

# ---------------------------------------------------------------------------
# 05 PM 대시보드
# ---------------------------------------------------------------------------

def render_dashboard(io_: SheetIO, user_id: str = "") -> None:
    today = today_kst()
    d = load_all(io_)
    who = who_am_i(d.users, user_id)
    page_header("PM 대시보드", "PM DASHBOARD / 게이트 · 마일스톤 · 주간보고 기준", who, f"기준일 {today.isoformat()}")
    if d.projects.empty:
        st.info(f"등록된 프로젝트가 없습니다. **{MENU_SETUP} → 엑셀 동기화**로 계약 목록을 불러오세요.")
        return

    c1, c2, c3 = st.columns([1.4, 1.6, 2.0])
    with c1:
        view, _ = _scope_projects(d.projects, who, "pmt_dash_scope")
    with c2:
        st_sel = st.multiselect("관리상태", STATES, default=ACTIVE_STATES, key="pmt_dash_state")
    with c3:
        horizon = st.slider("다가오는 일정 범위(일)", 7, 60, 14, step=7, key="pmt_dash_horizon")
    if st_sel:
        view = view[view["관리상태"].isin(st_sel) | (view["관리상태"].astype(str).str.strip() == "")]
    data = compute_all(view, d, today)
    week = monday(today)

    issues, upcoming, alerts_rows, pending, missing = [], [], [], [], []
    pm_rows, stage_cnt = {}, {s: 0 for s in GATE_STAGES + [END_STAGE]}
    n_reported = n_mgmt = 0
    for key, x in data.items():
        p, comp, gs = x["project"], x["computed"], x["gate"]
        pm = str(p.get("담당PM", "")).strip() or "미지정"
        agg = pm_rows.setdefault(pm, {"담당": pm, "프로젝트": 0, "빨강": 0, "노랑": 0, "이번 주 보고": 0, "마일스톤 없음": 0})
        agg["프로젝트"] += 1
        stage_cnt[gs["current"]] += 1
        rep = weekly_for(d.weekly, key, week)
        if rep:
            agg["이번 주 보고"] += 1
            n_reported += 1
            if cell_str(rep.get("경영진요청")).strip():
                n_mgmt += 1
        else:
            last = latest_weekly(d.weekly, key)
            missing.append({"프로젝트": p["프로젝트명"], "담당": pm, "마지막 보고": to_date(last["보고주"]) if last else None})
        if comp.empty:
            agg["마일스톤 없음"] += 1
        if gs["pending"]:
            cl = gate_checklist(comp, gs["current"])
            row = gs["row"]
            pending.append({
                "프로젝트": p["프로젝트명"], "넘는 단계": f"{stage_label(gs['current'])} → {next_stage(gs['current'])}",
                "요청자": row.get("요청자", ""), "요청일": to_date(row.get("요청일")),
                "필수 항목": f"{int(cl['_ok'].sum())} / {len(cl)}" + ("" if cl["_ok"].all() else " · 예외 사유"),
                "요청 메모": row.get("요청메모", ""), "_key": key,
            })
        for _, r in comp.iterrows():
            lvl = int(r["등급"])
            if lvl == 2:
                agg["빨강"] += 1
            elif lvl == 1:
                agg["노랑"] += 1
            if lvl > 0:
                issues.append({"": _level_badge(lvl), "프로젝트": p["프로젝트명"], "항목": r["항목"], "수행": r["수행"],
                               "기한": r["기한일"], "예상": r["예상일"], "상태": r["상태"], "담당": pm, "_lvl": lvl})
            tgt = r["예상일"] or r["기한일"]
            if not to_date(r["실적일"]) and not is_na(r.get("해당없음")) and tgt and today <= tgt <= today + dt.timedelta(days=horizon):
                upcoming.append({"날짜": tgt, "프로젝트": p["프로젝트명"], "항목": r["항목"], "수행": r["수행"], "담당": pm, "상태": r["상태"]})
        for a in x["alerts"]:
            alerts_rows.append({"": _level_badge(a["등급"]), "프로젝트": p["프로젝트명"], "구분": a["구분"], "날짜": a["날짜"],
                                "내용": a["내용"], "담당": pm, "_lvl": a["등급"]})
            if a["등급"] == 2:
                issues.append({"": "🔴", "프로젝트": p["프로젝트명"], "항목": a["구분"], "수행": "",
                               "기한": a["날짜"], "예상": None, "상태": a["내용"], "담당": pm, "_lvl": 2})

    n = len(data)
    red_items = sum(1 for i in issues if i["_lvl"] == 2)
    tiles([
        {"l": "관리 중 프로젝트", "v": n, "u": "건", "tone": "main",
         "s": " · ".join(f"{s} {int((view['관리상태'] == s).sum())}" for s in ACTIVE_STATES)},
        {"l": "게이트 확인 대기", "v": len(pending), "u": "건", "s": "팀장 승인 필요"},
        {"l": "기한 지남 (필수)", "v": red_items, "u": "건", "tone": "red" if red_items else "", "s": "근거 미입력 포함"},
        {"l": "계약·인허가 기한 경고", "v": len(alerts_rows), "u": "건", "tone": "amber" if alerts_rows else "", "s": "60일 노랑 · 30일 빨강"},
        {"l": "이번 주 보고 작성", "v": n_reported, "u": f"/ {n}", "bar": (n_reported / n) if n else 0,
         "s": f"경영진 요청 {n_mgmt}건"},
    ])

    if who.lead:
        band("게이트 확인 대기", "팀장에게만 표시")
        if pending:
            pdf = pd.DataFrame(pending)
            show_df(pdf.drop(columns=["_key"]), hide_index=True, width="stretch",
                         column_config={"요청일": st.column_config.DateColumn(format="MM/DD")})
            o1, o2 = st.columns([4, 1])
            with o1:
                pk = st.selectbox("확인할 프로젝트", [r["_key"] for r in pending],
                                  format_func=lambda k: next(r["프로젝트"] for r in pending if r["_key"] == k), key="pmt_dash_gate_pick")
            with o2:
                st.write("")
                st.button("열기", key="pmt_dash_gate_go", on_click=_open_project, args=(pk,), width="stretch")
        else:
            st.caption("확인 요청이 없습니다.")

    left, right = st.columns(2)
    with left:
        band("담당자별 현황")
        if pm_rows:
            pm_df = pd.DataFrame(pm_rows.values()).sort_values(["빨강", "노랑"], ascending=False)
            pm_df["이번 주 보고"] = pm_df.apply(lambda r: f"{r['이번 주 보고']} / {r['프로젝트']}", axis=1)
            show_df(pm_df, hide_index=True, width="stretch")
    with right:
        band("단계별 프로젝트", "게이트 기준")
        mx = max(stage_cnt.values()) or 1
        rows_html = "".join(
            f'<div class="pmt-stg"><span>{stage_label(s) if s != END_STAGE else "관리종료"}</span>'
            f'<div class="b"><div style="width:{c / mx * 100:.0f}%"></div></div><b style="text-align:right">{c}건</b></div>'
            for s, c in stage_cnt.items()
        )
        st.markdown(rows_html, unsafe_allow_html=True)

    left, right = st.columns(2)
    with left:
        band("조치 필요", "회의 안건")
        if issues:
            idf = pd.DataFrame(issues).sort_values(["_lvl", "기한"], ascending=[False, True], na_position="last")
            show_df(idf.drop(columns=["_lvl"]), hide_index=True, width="stretch", height=min(420, 38 + 35 * len(idf)),
                         column_config={"기한": st.column_config.DateColumn(format="YY.MM.DD"), "예상": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.success("기한이 지났거나 밀린 항목이 없습니다.")
    with right:
        band("이번 주 보고 미작성", f"{len(missing)}건")
        if missing:
            show_df(pd.DataFrame(missing), hide_index=True, width="stretch", height=min(420, 38 + 35 * len(missing)),
                         column_config={"마지막 보고": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.success("모든 프로젝트가 이번 주 보고를 작성했습니다.")

    left, right = st.columns(2)
    with left:
        band(f"다가오는 일정 ({horizon}일)")
        if upcoming:
            udf = pd.DataFrame(upcoming).sort_values("날짜")
            show_df(udf, hide_index=True, width="stretch", height=min(420, 38 + 35 * len(udf)),
                         column_config={"날짜": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.caption("기간 안에 예정된 마일스톤이 없습니다.")
    with right:
        band("계약·인허가 기한 경고")
        if alerts_rows:
            adf = pd.DataFrame(alerts_rows).sort_values(["_lvl", "날짜"], ascending=[False, True])
            show_df(adf.drop(columns=["_lvl"]), hide_index=True, width="stretch",
                         column_config={"날짜": st.column_config.DateColumn(format="YY.MM.DD")})
        else:
            st.caption("60일 안에 만료되는 계약·인허가 기한이 없습니다. (프로젝트 정보에 날짜가 입력된 건만 확인합니다)")

    keys = list(data.keys())
    labels = {k: project_label(data[k]["project"]) for k in keys}
    o1, o2 = st.columns([4, 1])
    with o1:
        pick = st.selectbox("프로젝트 바로 열기", ["선택"] + keys, format_func=lambda k: labels.get(k, k), key="pmt_dash_open")
    with o2:
        st.write("")
        st.button("상세관리로 이동", key="pmt_dash_go", disabled=(pick == "선택"),
                  on_click=_open_project, args=(pick,), width="stretch")

# ---------------------------------------------------------------------------
# 03 상세관리
# ---------------------------------------------------------------------------

def gantt_figure(comp: pd.DataFrame, project: dict, today: dt.date) -> Optional[go.Figure]:
    rows = comp[~comp["해당없음"].apply(is_na)].copy() if "해당없음" in comp.columns else comp.copy()
    if rows.empty:
        return None
    rows = rows.iloc[::-1].reset_index(drop=True)  # 위에서부터 순서대로
    labels = [f"{STAGE_NO.get(str(r['단계']), '·')} {r['항목']}" for _, r in rows.iterrows()]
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
        for dd in (due, exp, act, lead):
            if dd:
                all_dates.append(dd)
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
            color = {2: COLOR_RED, 1: C_ORANGE}.get(int(r["등급"]), C_NAVY)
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
    all_dates += [dd for dd, *_ in lines]
    x0 = min(all_dates) - dt.timedelta(days=7)
    x1 = max(all_dates) + dt.timedelta(days=10)
    for dd, label, color, dash in lines:
        fig.add_shape(type="line", x0=dd, x1=dd, y0=0, y1=1, yref="paper", line=dict(color=color, width=2, dash=dash))
        fig.add_annotation(x=dd, y=1.0, yref="paper", text=label, showarrow=False, yanchor="bottom",
                           font=dict(size=11, color=color))
    fig.update_layout(
        barmode="overlay", height=max(320, 26 * len(rows) + 110), margin=dict(l=10, r=10, t=36, b=10),
        xaxis=dict(type="date", range=[x0, x1], tickformat="%y.%m", showgrid=True, gridcolor="rgba(0,0,0,0.06)"),
        yaxis=dict(categoryorder="array", categoryarray=labels, automargin=True, tickfont=dict(size=11)),
        legend=dict(orientation="h", yanchor="bottom", y=1.04, x=0, font=dict(size=11)),
        plot_bgcolor="white", font=dict(color=C_TEXT),
    )
    return fig


EDITOR_COLS = ["순번", "단계", "항목", "종류", "수행", "계획일", "실적일", "증빙", "검토자", "해당없음", "메모", "기준항목", "관계", "간격(일)", "키"]


def _editor_frame(ms_proj: pd.DataFrame) -> pd.DataFrame:
    df = ms_proj.copy()
    if df.empty:
        df = pd.DataFrame(columns=MS_COLS)
    df["순번"] = df["순번"].apply(lambda v: to_int(v, None))
    df["간격(일)"] = df["간격(일)"].apply(lambda v: to_int(v, None))
    for c in ("계획일", "실적일"):
        df[c] = df[c].apply(to_date)
    df["해당없음"] = df["해당없음"].apply(is_na).astype(bool)
    df = df.sort_values("순번", kind="stable", na_position="last").reset_index(drop=True)
    return df[EDITOR_COLS]


def _from_editor(edited: pd.DataFrame, key: str) -> pd.DataFrame:
    df = edited.copy()
    df = df[~(df["항목"].isna() & df["계획일"].isna() & df["실적일"].isna())] if not df.empty else df
    df["계약번호"] = key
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
    df["해당없음"] = df["해당없음"].apply(lambda v: "Y" if is_na(v) else "")
    for c in MS_COLS:
        df[c] = df[c].apply(cell_str)
    return df.reset_index(drop=True)


def _milestone_editor(io_: SheetIO, who: Who, key: str, ms_proj: pd.DataFrame, project: dict, today: dt.date) -> None:
    base = _editor_frame(ms_proj)
    ref_opts = [""] + PROJECT_DATE_FIELDS + [x for x in base["항목"].astype(str) if x]
    band("마일스톤 입력", "노란 칸(계획일·실적일·증빙·검토자·해당 없음·메모)만 입력 · 나머지는 표준 규칙")
    only_cur = st.toggle("현재 단계만 보기", value=False, key=f"pmt_ms_cur_{key}")
    if only_cur:
        gs_cur = st.session_state.get(f"pmt_cur_stage_{key}")
        if gs_cur:
            base = base[base["단계"].astype(str).isin([gs_cur, "상시"])].reset_index(drop=True)
    if not who.lead:
        st.caption("항목 추가·삭제와 기준 규칙(단계·종류·수행·기준항목·관계·간격)은 팀장이 바꿉니다.")
    edited = st.data_editor(
        base, key=f"pmt_editor_{key}_{int(only_cur)}", num_rows="dynamic" if who.lead and not only_cur else "fixed",
        hide_index=True, width="stretch", height=min(780, 40 + 35 * (len(base) + 2)),
        disabled=[] if who.lead else RULE_COLS,
        column_config={
            "순번": st.column_config.NumberColumn(width="small", step=1),
            "단계": st.column_config.SelectboxColumn(options=STAGES, width="small"),
            "항목": st.column_config.TextColumn(width="medium", required=True),
            "종류": st.column_config.SelectboxColumn(options=KINDS, width="small"),
            "수행": st.column_config.SelectboxColumn(options=ACTORS, width="small"),
            "계획일": st.column_config.DateColumn(format="YY.MM.DD", width="small"),
            "실적일": st.column_config.DateColumn(format="YY.MM.DD", width="small"),
            "증빙": st.column_config.TextColumn(width="medium", help="문서번호 · 파일 위치 · 메일 날짜 등"),
            "검토자": st.column_config.TextColumn(width="small"),
            "해당없음": st.column_config.CheckboxColumn("해당 없음", width="small", help="체크하면 증빙 또는 메모에 사유를 적어 주세요"),
            "메모": st.column_config.TextColumn(width="medium"),
            "기준항목": st.column_config.SelectboxColumn(options=ref_opts, width="medium"),
            "관계": st.column_config.SelectboxColumn(options=RELATIONS, width="small"),
            "간격(일)": st.column_config.NumberColumn(width="small", step=1),
            "키": st.column_config.TextColumn(width="small", help="준공 항목에 FINISH → 계약 준공 여유 계산"),
        },
    )
    prev = compute_project(_from_editor(edited, key), project, today)
    if not prev.empty:
        with st.expander("저장 전 상태 미리보기", expanded=False):
            show_df(prev[["순번", "항목", "기한일", "예상일", "상태"]], hide_index=True, width="stretch",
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
        old = {str(r["항목"]): r for _, r in ms_proj.iterrows()}
        cmp_cols = [c for c in MS_COLS if c not in ("수정일",)]
        out_rows = []
        for _, r in rows_df.iterrows():
            o = old.get(str(r["항목"]))
            changed = o is None or any(cell_str(o.get(c, "")) != r[c] for c in cmp_cols)
            r = r.copy()
            r["수정일"] = stamp if changed else cell_str(o.get("수정일", ""))
            out_rows.append([r[c] for c in MS_COLS])
        kept_names = set(rows_df["항목"].astype(str))
        if only_cur:  # 보이지 않던 행은 그대로 유지
            for name, o in old.items():
                if name not in kept_names:
                    out_rows.append([cell_str(o.get(c, "")) for c in MS_COLS])
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_MS, lambda row: str(row[0]).strip() == key, out_rows)
        for k in list(st.session_state.keys()):
            if str(k).startswith(f"pmt_editor_{key}_"):
                st.session_state.pop(k, None)
        st.success(f"{len(out_rows)}개 마일스톤을 저장했습니다.")
        st.rerun()


def _gate_panel(io_: SheetIO, who: Who, key: str, comp: pd.DataFrame, gs: dict, gates: pd.DataFrame) -> None:
    cur = gs["current"]
    if cur == END_STAGE:
        st.success("모든 게이트가 승인되었습니다 (관리종료 단계).")
    else:
        nxt = next_stage(cur)
        band(f"{stage_label(cur)} → {stage_label(nxt) if nxt != END_STAGE else '관리종료'}",
             "필수 = 실적일 + 증빙 + 검토자 · 기준·돈 = 실적일 · 해당 없음은 사유")
        cl = gate_checklist(comp, cur)
        if cl.empty:
            st.info("이 단계에 체크리스트 항목이 없습니다. 마일스톤 입력 탭에서 표준 마일스톤을 만들거나 항목을 추가하세요.")
        else:
            show = cl.drop(columns=["_ok"])
            show_df(show, hide_index=True, width="stretch")
        n_ok, n_all = int(cl["_ok"].sum()) if not cl.empty else 0, len(cl)
        all_ok = n_all > 0 and n_ok == n_all
        st.caption("근거(증빙·검토자·실적일)는 **마일스톤 입력** 탭에서 입력합니다.")
        left, right = st.columns(2)
        row = gs["row"] or {}
        with left:
            band("PM · 통과 요청")
            if n_all:
                (st.success if all_ok else st.warning)(f"충족 {n_ok} / {n_all}" + ("" if all_ok else f" · {n_all - n_ok}건 근거 부족"))
            if gs["pending"]:
                st.info(f"확인 요청함 · {row.get('요청자', '')} · {row.get('요청일', '')}\n\n{row.get('요청메모', '')}")
            if gs["rejected"]:
                st.error(f"반려 · {row.get('확인자', '')} · {row.get('확인일', '')}\n\n{row.get('확인의견', '')}")
            memo = st.text_area("요청 메모", key=f"pmt_gate_memo_{key}_{cur}", height=70)
            exc = "" if all_ok else st.text_area("예외 사유 (근거가 부족한 채 요청할 때 필수)", key=f"pmt_gate_exc_{key}_{cur}", height=70)
            can = n_all > 0 and (all_ok or bool(exc.strip()))
            label = "다시 요청" if gs["pending"] or gs["rejected"] else "다음 단계로 넘어가기 요청"
            if st.button(label, type="primary", disabled=not can, key=f"pmt_gate_req_{key}_{cur}"):
                text = memo.strip() + (f"\n[예외] {exc.strip()}" if exc.strip() else "")
                new = [key, cur, GATE_REQ, who.name or who.user_id, now_kst_str(), text.strip(), "", "", ""]
                io_.replace_rows(SHEET_GATES, lambda r: str(r[0]).strip() == key and str(r[1]) == cur, [new])
                st.success("팀장에게 확인을 요청했습니다.")
                st.rerun()
        with right:
            band("팀장 · 확인")
            if not who.lead:
                st.caption("팀장 계정에서 승인·반려합니다.")
            else:
                if not gs["pending"]:
                    st.caption("확인 요청이 없습니다. 필요하면 요청 없이 바로 승인할 수 있습니다.")
                opinion = st.text_area("확인 의견", key=f"pmt_gate_op_{key}_{cur}", height=70)
                b1, b2 = st.columns(2)
                with b1:
                    if st.button("승인", type="primary", key=f"pmt_gate_ok_{key}_{cur}", width="stretch"):
                        new = [key, cur, GATE_OK, row.get("요청자", ""), row.get("요청일", ""), row.get("요청메모", ""),
                               who.name or who.user_id, now_kst_str(), opinion.strip()]
                        io_.replace_rows(SHEET_GATES, lambda r: str(r[0]).strip() == key and str(r[1]) == cur, [new])
                        st.success("승인했습니다.")
                        st.rerun()
                with b2:
                    if st.button("반려", key=f"pmt_gate_ng_{key}_{cur}", width="stretch", disabled=not opinion.strip(),
                                 help="반려 사유를 확인 의견에 적어 주세요"):
                        new = [key, cur, GATE_NG, row.get("요청자", ""), row.get("요청일", ""), row.get("요청메모", ""),
                               who.name or who.user_id, now_kst_str(), opinion.strip()]
                        io_.replace_rows(SHEET_GATES, lambda r: str(r[0]).strip() == key and str(r[1]) == cur, [new])
                        st.success("반려했습니다.")
                        st.rerun()
    if who.lead:
        with st.expander("현재 단계 직접 지정 (기존 프로젝트 처음 세팅용)"):
            opts = GATE_STAGES + [END_STAGE]
            tgt = st.selectbox("현재 단계", opts, index=opts.index(cur), format_func=lambda s: stage_label(s) if s != END_STAGE else s,
                               key=f"pmt_gate_set_{key}")
            st.caption("앞 단계는 '기존 프로젝트 단계 지정'으로 승인 처리되고, 지정한 단계 이후 기록은 지워집니다.")
            if st.button("단계 지정", key=f"pmt_gate_set_go_{key}", disabled=(tgt == cur)):
                rows = gate_rows_for_stage_set(gates, key, tgt, who.name or who.user_id)
                io_.replace_rows(SHEET_GATES, lambda r: str(r[0]).strip() == key, rows)
                st.success("현재 단계를 바꿨습니다.")
                st.rerun()
    hist = gates[gates["계약번호"].astype(str).str.strip() == key] if not gates.empty else gates
    if not hist.empty:
        with st.expander(f"게이트 이력 ({len(hist)}건)"):
            show_df(hist.drop(columns=["계약번호"]), hide_index=True, width="stretch")


def _weekly_panel(io_: SheetIO, who: Who, key: str, weekly: pd.DataFrame, comp: pd.DataFrame, x: dict) -> None:
    today = today_kst()
    band("주간 업무보고", "노란색 입력 · 칸 구성은 통합관리 엑셀 DB_PM주간과 동일")
    wk_options = [monday(today) - dt.timedelta(weeks=i) for i in range(0, 8)]
    c1, c2 = st.columns([1, 1])
    with c1:
        wk = st.selectbox("보고 주 (월요일)", wk_options, format_func=lambda dd: f"{week_label(dd)}" + (" (이번 주)" if dd == monday(today) else ""),
                          key=f"pmt_wk_{key}")
    cur = weekly_for(weekly, key, wk)
    prev = latest_weekly(weekly, key, before=wk)
    state_key = f"pmt_wk_text_{key}_{wk.isoformat()}"
    if state_key not in st.session_state:
        src = cur or {}
        st.session_state[state_key] = {
            "this": cell_str(src.get("금주")), "next": cell_str(src.get("차주")), "issue": cell_str(src.get("이슈·지원요청")),
            "mgmt": cell_str(src.get("경영진요청")), "pct": to_pct(src.get("공정률")),
        }
    vals = st.session_state[state_key]
    with c2:
        pct_default = vals["pct"] if vals["pct"] is not None else latest_pct(weekly, key)
        pct = st.number_input("실제 공정률 (%) · 사이트에서만 입력", min_value=0.0, max_value=100.0, step=1.0,
                              value=pct_default, key=f"pmt_wk_pct_{key}_{wk.isoformat()}")
    nm = x.get("next")
    gs = x["gate"]
    reds = int((comp["등급"] == 2).sum()) if not comp.empty else 0
    ambers = int((comp["등급"] == 1).sum()) if not comp.empty else 0
    summary = (f"<b>자동 요약</b> · 단계 {stage_label(gs['current']) if gs['current'] != END_STAGE else END_STAGE}"
               + (f" · 다음 마일스톤 {html.escape(str(nm['항목']))} {fmt_d(nm['날짜'])} ({html.escape(nm['상태'])})" if nm else "")
               + f" · 빨강 {reds} / 노랑 {ambers}"
               + (f" · 예상 준공 {fmt_d(x['finish'])}" if x.get("finish") else ""))
    st.markdown(f'<div class="pmt-note">{summary}</div>', unsafe_allow_html=True)
    if prev is not None:
        b1, b2 = st.columns([3, 1])
        with b1:
            st.text_area(f"전주 진행내용 ({prev['보고주']} 보고, 읽기 전용)", value=cell_str(prev.get("금주")), height=70, disabled=True,
                         key=f"pmt_wk_prev_{key}_{wk.isoformat()}")
        with b2:
            st.write("")
            if st.button("지난 보고 불러오기", key=f"pmt_wk_load_{key}", help="지난 보고의 차주 계획을 금주 칸으로, 이슈를 그대로 가져옵니다"):
                st.session_state[state_key] = {"this": cell_str(prev.get("차주")), "next": "", "issue": cell_str(prev.get("이슈·지원요청")),
                                               "mgmt": cell_str(prev.get("경영진요청")), "pct": to_pct(prev.get("공정률"))}
                for suffix in ("this", "next", "issue", "mgmt", "pct"):
                    st.session_state.pop(f"pmt_wk_{suffix}_{key}_{wk.isoformat()}", None)
                st.rerun()
    vals = st.session_state[state_key]
    c1, c2 = st.columns(2)
    with c1:
        t = st.text_area("금주 진행내용", value=vals["this"], height=140, key=f"pmt_wk_this_{key}_{wk.isoformat()}")
    with c2:
        n = st.text_area("차주 계획", value=vals["next"], height=140, key=f"pmt_wk_next_{key}_{wk.isoformat()}")
    c1, c2 = st.columns(2)
    with c1:
        iss = st.text_area("주요 이슈", value=vals["issue"], height=80, key=f"pmt_wk_issue_{key}_{wk.isoformat()}")
    with c2:
        mg = st.text_area("경영진 요청", value=vals["mgmt"], height=80, key=f"pmt_wk_mgmt_{key}_{wk.isoformat()}")
    if st.button("주간보고 저장", type="primary", key=f"pmt_wk_save_{key}"):
        row = {"계약번호": key, "보고주": wk.isoformat(), "금주": t, "차주": n, "이슈·지원요청": iss, "작성자": who.name or who.user_id,
               "저장시각": now_kst_str(), "공정률": "" if pct is None else f"{pct:g}", "경영진요청": mg}
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_WEEKLY, lambda r: str(r[0]).strip() == key and to_date(r[1]) == wk, [[row[c] for c in WEEKLY_COLS]])
        st.session_state.pop(state_key, None)
        st.success("저장했습니다.")
        st.rerun()
    mine = weekly[weekly["계약번호"].astype(str) == key].copy()
    if not mine.empty:
        mine["_d"] = mine["보고주"].apply(to_date)
        mine["공정률"] = mine["공정률"].apply(fmt_pct)
        band("지난 보고")
        hist = mine.sort_values("_d", ascending=False)[["보고주", "공정률", "금주", "차주", "이슈·지원요청", "경영진요청", "작성자"]]
        show_df(hist.rename(columns={"이슈·지원요청": "주요 이슈", "경영진요청": "경영진 요청"}), hide_index=True, width="stretch")


def _project_form(io_: SheetIO, project: dict, is_new: bool = False) -> None:
    fkey = "pmt_pform_new" if is_new else f"pmt_pform_{project.get('계약번호', '')}"
    with st.form(fkey):
        c1, c2, c3 = st.columns(3)
        with c1:
            no = st.text_input("계약번호 *", value=str(project.get("계약번호", "")), disabled=not is_new)
            name = st.text_input("프로젝트명 *", value=str(project.get("프로젝트명", "")))
            pm = st.text_input("담당 PM", value=str(project.get("담당PM", "")), help="구성원 이름과 같게 (예: 이의천)")
            sub = st.text_input("부 PM", value=str(project.get("부PM", "")), help="여러 명이면 쉼표로")
            state_v = str(project.get("관리상태", "")) or "진행"
            state = st.selectbox("관리상태", STATES, index=STATES.index(state_v) if state_v in STATES else 0)
        with c2:
            biz_v = str(project.get("사업유형", "")).strip()
            biz_opts = [""] + BIZ_TYPES + ([biz_v] if biz_v and biz_v not in BIZ_TYPES else [])
            biz = st.selectbox("사업 유형", biz_opts, index=biz_opts.index(biz_v) if biz_v in biz_opts else 0,
                               help="유형을 바꿔도 체크리스트는 그대로입니다. 체크리스트까지 바꾸려면 상단 '체크리스트 관리'에서 다시 만들기")
            inst = st.text_input("설치 유형", value=str(project.get("설치유형", "")))
            client = st.text_input("발주처", value=str(project.get("발주처", "")))
            jv_opts = ["", "단독", "공동(주관)", "공동(구성원)"]
            jv_v = str(project.get("공동도급", ""))
            jv = st.selectbox("공동도급", jv_opts, index=jv_opts.index(jv_v) if jv_v in jv_opts else 0)
            amt = st.text_input("계약금액(억)", value=str(project.get("계약금액(억)", "")), help="선택 입력 · 엑셀에서 가져오지 않습니다")
        with c3:
            dates = {}
            for f in PROJECT_DATE_FIELDS:
                dates[f] = st.date_input(f, value=to_date(project.get(f)), format="YYYY-MM-DD", key=f"{fkey}_{f}",
                                         help=(f"비우면 발전사업 · 공공·수상은 {REC_DEFAULTS[f]} 적용 — {REC_SOURCE}" if f in REC_DEFAULTS else None))
        share = st.text_area("공동도급 분담 (설계 / 시공 / 기자재 / 인허가 / 발주처 대응)", value=str(project.get("분담메모", "")), height=70)
        memo = st.text_area("비고", value=str(project.get("비고", "")), height=60)
        ok = st.form_submit_button("프로젝트 정보 저장", type="primary")
    if ok:
        no = no.strip()
        if not no or not name.strip():
            st.error("계약번호와 프로젝트명은 필수입니다.")
            return
        row = {c: project.get(c, "") for c in PROJECT_COLS}
        row.update({
            "계약번호": no, "프로젝트명": name.strip(), "담당PM": pm.strip(), "부PM": sub.strip(), "사업유형": biz.strip(),
            "설치유형": inst.strip(), "발주처": client.strip(), "공동도급": jv, "분담메모": share, "계약금액(억)": amt.strip(),
            "관리상태": state, "비고": memo, "수정일": now_kst_str(),
        })
        for f, v in dates.items():
            row[f] = v
        with st.spinner("저장 중…"):
            io_.replace_rows(SHEET_PROJECTS, lambda r: str(r[0]).strip() == no, [[row.get(c, "") for c in PROJECT_COLS]])
        st.success("저장했습니다.")
        if is_new:
            st.session_state["pmt_project"] = no
        st.rerun()


def _save_biz(io_: SheetIO, p: dict, biz: str) -> None:
    if str(p.get("사업유형", "")).strip() == biz:
        return
    row = {c: p.get(c, "") for c in PROJECT_COLS}
    row["사업유형"], row["수정일"] = biz, now_kst_str()
    key = str(p["계약번호"]).strip()
    io_.replace_rows(SHEET_PROJECTS, lambda r: str(r[0]).strip() == key, [[row[c] for c in PROJECT_COLS]])


def _stage_counts(rows: list[list[str]]) -> str:
    i = MS_COLS.index("단계")
    cnt = {}
    for r in rows:
        cnt[r[i]] = cnt.get(r[i], 0) + 1
    return " · ".join(f"{stage_label(s) if s in STAGE_NO else s} {cnt[s]}" for s in STAGES if s in cnt)


def _template_picker(io_: SheetIO, d: Data, who: Who, key: str, p: dict, ms_proj: pd.DataFrame, gs: dict) -> None:
    """사업 유형별 체크리스트 만들기 · 빠진 항목 추가 · 다시 만들기 · 초기화."""
    if d.tpl.empty:
        st.warning(f"PM_Templates 시트가 비어 있습니다. {MENU_SETUP} → 표준 마일스톤에서 확인하세요.")
        return
    new = ms_proj.empty
    owner = who.lead or (who.name and (who.name == str(p.get("담당PM", "")).strip() or who.name in pm_names(p.get("부PM"))))
    cur_biz = str(p.get("사업유형", "")).strip()
    box = st.container(border=True) if new else st.expander(
        f"🔧 체크리스트 관리 · 사업 유형 {cur_biz or '미지정'} — 유형 변경 · 다시 만들기 · 초기화", expanded=False)
    with box:
        if new:
            st.markdown("**체크리스트(마일스톤) 만들기** · 사업 유형에 따라 게이트·공정 항목이 달라집니다.")
        biz = st.selectbox("사업 유형", BIZ_TYPES, index=BIZ_TYPES.index(guess_biz(p)), key=f"pmt_biz_{key}",
                           format_func=lambda b: BIZ_DESC.get(b, b))
        if new:
            rows = build_from_templates(d.tpl, biz, key)
            st.caption(f"{len(rows)}개 항목 — {_stage_counts(rows)}")
            if st.button(f"체크리스트 생성 ({len(rows)}개)", type="primary", key=f"pmt_tpl_go_{key}", disabled=not rows):
                with st.spinner("저장 중…"):
                    io_.replace_rows(SHEET_MS, lambda r: str(r[0]).strip() == key, rows)
                    _save_biz(io_, p, biz)
                st.success(f"{len(rows)}개 항목을 만들었습니다. 계획일과 근거를 입력하세요.")
                st.rerun()
            return

        old = {str(r["항목"]).strip(): r.to_dict() for _, r in ms_proj.iterrows()}
        target = build_from_templates(d.tpl, biz, key)
        target_names = {r[MS_COLS.index("항목")] for r in target}
        missing = [r for r in target if r[MS_COLS.index("항목")] not in old]
        dropped = [n for n in old if n not in target_names]
        dropped_input = [n for n in dropped if has_input(old[n])]
        kept_input = [n for n in old if n in target_names and has_input(old[n])]
        actions = ["빠진 항목만 추가", "사업 유형에 맞게 다시 만들기", "완전 초기화"]
        act = st.radio("작업", actions, horizontal=True, key=f"pmt_tpl_act_{key}",
                       captions=["지금 항목·입력은 그대로 두고 표준에서 빠진 것만 붙입니다",
                                 "이 유형의 표준 목록으로 바꿉니다 · 같은 항목의 입력은 옮깁니다",
                                 "체크리스트를 모두 지우고 처음부터 만듭니다"])
        if act == actions[0]:
            if missing:
                st.caption(f"추가될 {len(missing)}개: " + ", ".join(r[MS_COLS.index("항목")] for r in missing[:15]) + (" …" if len(missing) > 15 else ""))
            else:
                st.caption("이 유형의 표준 항목이 모두 들어 있습니다.")
            if st.button(f"빠진 항목 추가 ({len(missing)}개)", type="primary", disabled=not missing, key=f"pmt_tpl_add_{key}"):
                with st.spinner("저장 중…"):
                    io_.replace_rows(SHEET_MS, lambda r: False, missing)
                    _save_biz(io_, p, biz)
                st.success(f"{len(missing)}개 항목을 추가했습니다.")
                st.rerun()
        elif act == actions[1]:
            st.caption(f"새 목록 {len(target)}개 — {_stage_counts(target)}")
            if kept_input:
                st.caption(f"입력을 옮기는 항목 {len(kept_input)}개: " + ", ".join(kept_input[:10]) + (" …" if len(kept_input) > 10 else ""))
            if dropped:
                (st.warning if dropped_input else st.caption)(
                    f"새 목록에 없어 빠지는 항목 {len(dropped)}개: " + ", ".join(dropped)
                    + (f" — 이 중 입력이 있는 항목: {', '.join(dropped_input)}" if dropped_input else ""))
            ok = st.checkbox("위 내용대로 다시 만듭니다", key=f"pmt_tpl_rb_ok_{key}", disabled=not owner)
            if not owner:
                st.caption("담당 PM 또는 팀장만 다시 만들 수 있습니다.")
            if st.button("다시 만들기", type="primary", disabled=not (owner and ok), key=f"pmt_tpl_rb_{key}"):
                rows = build_from_templates(d.tpl, biz, key, carry=old)
                with st.spinner("저장 중…"):
                    io_.replace_rows(SHEET_MS, lambda r: str(r[0]).strip() == key, rows)
                    _save_biz(io_, p, biz)
                st.session_state.pop(f"pmt_tpl_rb_ok_{key}", None)
                st.success(f"{biz} 기준 {len(rows)}개 항목으로 다시 만들었습니다.")
                st.rerun()
        else:
            n_in = sum(1 for n in old if has_input(old[n]))
            st.warning(f"마일스톤 {len(old)}개를 모두 지웁니다" + (f" (입력이 있는 항목 {n_in}개 포함)" if n_in else "")
                       + ". 지운 뒤 사업 유형을 골라 새로 만듭니다. 주간보고는 지워지지 않습니다.")
            g_reset = st.checkbox(f"게이트 기록도 초기화 (현재 단계 {stage_label(gs['current']) if gs['current'] != END_STAGE else END_STAGE} → ① 인수인계)",
                                  key=f"pmt_tpl_rs_gate_{key}", disabled=not owner)
            ok = st.checkbox("초기화합니다", key=f"pmt_tpl_rs_ok_{key}", disabled=not owner)
            if not owner:
                st.caption("담당 PM 또는 팀장만 초기화할 수 있습니다.")
            if st.button("완전 초기화", disabled=not (owner and ok), key=f"pmt_tpl_rs_{key}"):
                with st.spinner("지우는 중…"):
                    io_.replace_rows(SHEET_MS, lambda r: str(r[0]).strip() == key, [])
                    if g_reset:
                        io_.replace_rows(SHEET_GATES, lambda r: str(r[0]).strip() == key, [])
                for k in (f"pmt_tpl_rs_ok_{key}", f"pmt_tpl_rs_gate_{key}", f"pmt_tpl_act_{key}"):
                    st.session_state.pop(k, None)
                st.success("초기화했습니다. 사업 유형을 골라 체크리스트를 새로 만드세요.")
                st.rerun()


def render_project(io_: SheetIO, user_id: str = "") -> None:
    today = today_kst()
    d = load_all(io_)
    who = who_am_i(d.users, user_id)
    page_header("개별 프로젝트 상세관리", "PROJECT WORKSPACE / 게이트 · 공정표 · 마일스톤 · 주간 업무보고", who)
    if d.projects.empty:
        st.info(f"등록된 프로젝트가 없습니다. **{MENU_SETUP}** 메뉴에서 통합관리 엑셀을 동기화하거나 프로젝트를 등록하세요.")
        return
    want = st.session_state.get("pmt_project")
    if want and want in d.projects["계약번호"].astype(str).tolist():
        # 대시보드에서 연 프로젝트가 현재 범위에 없으면 팀 전체로
        st.session_state["pmt_proj_scope"] = "팀 전체"
    f1, f2 = st.columns([1, 3])
    with f1:
        view, _ = _scope_projects(d.projects, who, "pmt_proj_scope")
    view = view.sort_values(["관리상태", "계약번호"], key=lambda s: s.map(lambda v: STATES.index(v) if v in STATES else 9) if s.name == "관리상태" else s)
    keys = view["계약번호"].astype(str).tolist()
    labels = {str(r["계약번호"]): project_label(r) + ("" if r["관리상태"] in ("", "진행") else f" [{r['관리상태']}]") for _, r in view.iterrows()}
    if want in keys:
        st.session_state["pmt_proj_sel"] = want
        st.session_state.pop("pmt_project", None)
    with f2:
        if not keys:
            st.warning("해당 범위에 프로젝트가 없습니다.")
            return
        key = st.selectbox(f"프로젝트 ({len(keys)}건)", keys, format_func=lambda k: labels.get(k, k), key="pmt_proj_sel")
    p = d.projects[d.projects["계약번호"].astype(str) == key].iloc[0].to_dict()
    x = compute_all(d.projects[d.projects["계약번호"].astype(str) == key], d, today)[key]
    comp, gs, finish, slack = x["computed"], x["gate"], x["finish"], x["slack"]
    ms_proj = d.ms[d.ms["계약번호"].astype(str) == key]
    st.session_state[f"pmt_cur_stage_{key}"] = gs["current"]

    sub = " · ".join(v for v in [key, str(p.get("사업유형", "")), str(p.get("공동도급", "")),
                                 f"담당 {p.get('담당PM') or '미지정'}" + (f" / 부 {p.get('부PM')}" if str(p.get("부PM", "")).strip() else "")] if v.strip())
    st.markdown(f"#### {html.escape(str(p['프로젝트명']))}")
    st.caption(sub)
    pct = latest_pct(d.weekly, key)
    reds = int((comp["등급"] == 2).sum()) if not comp.empty else 0
    ambers = int((comp["등급"] == 1).sum()) if not comp.empty else 0
    tiles([
        {"l": "현재 단계", "v": stage_label(gs["current"]) if gs["current"] != END_STAGE else END_STAGE, "tone": "main",
         "s": "확인 요청함" if gs["pending"] else ("반려됨" if gs["rejected"] else "")},
        {"l": "계약 준공 / 예상 준공", "v": fmt_d(to_date(p.get("계약준공일"))) or "미입력", "u": f"/ {fmt_d(finish) or '미정'}"},
        {"l": "준공 여유", "v": f"{slack}일" if slack is not None else "-", "tone": "red" if (slack is not None and slack < 0) else "",
         "s": "계약 초과" if (slack is not None and slack < 0) else ""},
        {"l": "빨강 / 노랑", "v": f"{reds} / {ambers}", "tone": "red" if reds else ("amber" if ambers else "")},
        {"l": "실제 공정률 (최근 보고)", "v": f"{pct:.0f}%" if pct is not None else "-", "bar": (pct / 100) if pct is not None else None},
    ])
    for a in x["alerts"]:
        (st.error if a["등급"] == 2 else st.warning)(f"**{a['구분']}** {fmt_d(a['날짜'])} — {a['내용']}")
    stage_bar(gs)

    _template_picker(io_, d, who, key, p, ms_proj, gs)

    tab_gate, tab_g, tab_e, tab_w, tab_i = st.tabs(["게이트", "공정표", "마일스톤 입력", "주간 업무보고", "프로젝트 정보"])
    with tab_gate:
        _gate_panel(io_, who, key, comp, gs, d.gates)
    with tab_g:
        band("공정표", "앞 일정이 밀리면 뒤 일정이 함께 밀림")
        fig = gantt_figure(comp, p, today)
        if fig is None:
            st.info("날짜가 입력된 마일스톤이 없습니다. **마일스톤 입력** 탭에서 계획일을 넣으면 공정표가 그려집니다.")
        else:
            st.plotly_chart(fig, use_container_width=True, config={"displaylogo": False})
        if not comp.empty:
            show = comp[["순번", "단계", "항목", "종류", "수행", "기한일", "예상일", "실적일", "상태", "검토자", "증빙"]].copy()
            show.insert(0, "", comp["등급"].map(lambda v: _level_badge(int(v))))
            show["실적일"] = show["실적일"].apply(to_date)
            show_df(show, hide_index=True, width="stretch", height=min(700, 40 + 35 * len(show)),
                         column_config={c: st.column_config.DateColumn(format="YY.MM.DD") for c in ("기한일", "예상일", "실적일")})
    with tab_e:
        _milestone_editor(io_, who, key, ms_proj, x["project"], today)
    with tab_w:
        _weekly_panel(io_, who, key, d.weekly, comp, x)
    with tab_i:
        _project_form(io_, p)

# ---------------------------------------------------------------------------
# 06 주간보고 장표 · 엑셀 내려받기
# ---------------------------------------------------------------------------

REPORT_WEEKLY_COLS = ["계약번호", "계약명", "보고일", "담당 PM", "관리상태", "실제 공정률", "금주 진행내용", "차주 계획", "주요 이슈", "경영진 요청", "준공예정일"]
REPORT_SHEETS = ["DB_PM주간", "DB_PM현황", "DB_PM조치", "DB_PM게이트"]


def build_report(view: pd.DataFrame, d: Data, week: dt.date, today: dt.date, include_missing: bool = True) -> dict[str, pd.DataFrame]:
    """주간보고 장표 4종. DB_PM주간 = 통합관리 엑셀 DB_PM주간 첫 11칸과 같은 순서."""
    data = compute_all(view, d, today)
    wrows, srows, irows, grows = [], [], [], []
    for key, x in data.items():
        p, comp, gs = x["project"], x["computed"], x["gate"]
        rep = weekly_for(d.weekly, key, week)
        finish = x["finish"] or to_date(p.get("계약준공일"))
        stage = stage_label(gs["current"]) if gs["current"] != END_STAGE else END_STAGE
        if rep or include_missing:
            rep = rep or {}
            wrows.append({
                "계약번호": key, "계약명": p["프로젝트명"], "보고일": week, "담당 PM": p.get("담당PM", ""),
                "관리상태": p.get("관리상태", ""), "실제 공정률": to_pct(rep.get("공정률")),
                "금주 진행내용": cell_str(rep.get("금주")), "차주 계획": cell_str(rep.get("차주")),
                "주요 이슈": cell_str(rep.get("이슈·지원요청")), "경영진 요청": cell_str(rep.get("경영진요청")),
                "준공예정일": finish, "_단계": stage, "_작성": bool(rep),
            })
        nm = x["next"]
        reds = int((comp["등급"] == 2).sum()) if not comp.empty else 0
        ambers = int((comp["등급"] == 1).sum()) if not comp.empty else 0
        srows.append({
            "담당 PM": p.get("담당PM", ""), "계약번호": key, "프로젝트명": p["프로젝트명"], "관리상태": p.get("관리상태", ""),
            "현재 단계": stage, "게이트": "확인 요청" if gs["pending"] else ("반려" if gs["rejected"] else ""),
            "계약 준공": to_date(p.get("계약준공일")), "예상 준공": x["finish"], "준공 여유(일)": x["slack"],
            "빨강": reds, "노랑": ambers, "다음 마일스톤": nm["항목"] if nm else "", "다음 일자": nm["날짜"] if nm else None,
            "실제 공정률": latest_pct(d.weekly, key), "이번 주 보고": "작성" if weekly_for(d.weekly, key, week) else "미작성",
        })
        for _, r in comp.iterrows():
            if int(r["등급"]) > 0:
                irows.append({"구분": "빨강" if int(r["등급"]) == 2 else "노랑", "담당 PM": p.get("담당PM", ""), "프로젝트명": p["프로젝트명"],
                              "단계": r["단계"], "항목": r["항목"], "수행": r["수행"], "기한": r["기한일"], "예상": r["예상일"], "상태": r["상태"]})
        for a in x["alerts"]:
            irows.append({"구분": "빨강" if a["등급"] == 2 else "노랑", "담당 PM": p.get("담당PM", ""), "프로젝트명": p["프로젝트명"],
                          "단계": "계약·인허가", "항목": a["구분"], "수행": "", "기한": a["날짜"], "예상": None, "상태": a["내용"]})
        g = d.gates[d.gates["계약번호"].astype(str).str.strip() == key] if not d.gates.empty else d.gates
        for _, r in g.iterrows():
            touched = [to_date(r.get("요청일")), to_date(r.get("확인일"))]
            if any(t and t >= week for t in touched) or r.get("상태") == GATE_REQ:
                grows.append({"계약번호": key, "프로젝트명": p["프로젝트명"], "단계": stage_label(str(r["단계"])), "상태": r["상태"],
                              "요청자": r["요청자"], "요청일": r["요청일"], "요청 메모": r["요청메모"],
                              "확인자": r["확인자"], "확인일": r["확인일"], "확인 의견": r["확인의견"]})
    wk = pd.DataFrame(wrows, columns=REPORT_WEEKLY_COLS + ["_단계", "_작성"])
    if not wk.empty:
        wk = wk.sort_values(["_작성", "담당 PM", "계약번호"], ascending=[True, True, True]).reset_index(drop=True)
    stt = pd.DataFrame(srows)
    if not stt.empty:
        stt = stt.sort_values(["담당 PM", "계약번호"]).reset_index(drop=True)
    iss = pd.DataFrame(irows, columns=["구분", "담당 PM", "프로젝트명", "단계", "항목", "수행", "기한", "예상", "상태"])
    if not iss.empty:
        iss = iss.sort_values(["구분", "기한"], ascending=[True, True], na_position="last").reset_index(drop=True)
    gt = pd.DataFrame(grows, columns=["계약번호", "프로젝트명", "단계", "상태", "요청자", "요청일", "요청 메모", "확인자", "확인일", "확인 의견"])
    return {"DB_PM주간": wk, "DB_PM현황": stt, "DB_PM조치": iss, "DB_PM게이트": gt}


def build_xlsx(report: dict[str, pd.DataFrame], week: dt.date) -> bytes:
    """엑셀 파일 (통합관리 엑셀의 '사이트 데이터 불러오기'로 읽을 시트 이름·칸 순서)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor=C_NAVY[1:])
    miss_fill = PatternFill("solid", fgColor=C_MISSING[1:])
    head_font = Font(name="Malgun Gothic", bold=True, color="FFFFFF", size=10)
    body_font = Font(name="Malgun Gothic", size=10, color=C_TEXT[1:])
    widths = {"계약번호": 12, "계약명": 34, "프로젝트명": 34, "보고일": 11, "담당 PM": 10, "관리상태": 9, "실제 공정률": 10,
              "금주 진행내용": 42, "차주 계획": 36, "주요 이슈": 30, "경영진 요청": 28, "준공예정일": 11, "요청 메모": 30, "확인 의견": 30}
    for name in REPORT_SHEETS:
        df = report[name]
        ws = wb.create_sheet(name)
        cols = [c for c in df.columns if not str(c).startswith("_")]
        ws.append(cols)
        for j, c in enumerate(cols, 1):
            cell = ws.cell(row=1, column=j)
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(j)].width = widths.get(c, 13)
        for i, (_, r) in enumerate(df.iterrows(), 2):
            for j, c in enumerate(cols, 1):
                v = r[c]
                if isinstance(v, float) and pd.isna(v):
                    v = None
                if c == "실제 공정률" and v is not None:
                    v = float(v) / 100.0
                cell = ws.cell(row=i, column=j, value=v)
                cell.font = body_font
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(v, dt.date):
                    cell.number_format = "yyyy-mm-dd"
                if c == "실제 공정률" and v is not None:
                    cell.number_format = "0%"
            if name == "DB_PM주간" and "_작성" in df.columns and not bool(r["_작성"]):
                for j in range(1, len(cols) + 1):
                    ws.cell(row=i, column=j).fill = miss_fill
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    info = wb.create_sheet("정보")
    info.append(["보고 주", week.isoformat()])
    info.append(["주차", week_label(week)])
    info.append(["만든 시각", now_kst_str()])
    info.append(["설명", "DB_PM주간은 통합관리 엑셀 DB_PM주간의 첫 11칸과 같은 순서입니다. 실제 공정률은 사이트에서만 입력합니다."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def render_report(io_: SheetIO, user_id: str = "") -> None:
    today = today_kst()
    d = load_all(io_)
    who = who_am_i(d.users, user_id)
    page_header("주간보고 장표", "WEEKLY REPORT / 사이트 입력 기준 · 통합관리 엑셀에서도 같은 장표", who)
    if d.projects.empty:
        st.info("등록된 프로젝트가 없습니다.")
        return
    weeks = sorted({monday(today) - dt.timedelta(weeks=i) for i in range(12)}
                   | {monday(x) for x in d.weekly["보고주"].apply(to_date) if x}, reverse=True)
    c1, c2, c3, c4 = st.columns([1.4, 1.4, 1.6, 1.2])
    with c1:
        week = st.selectbox("보고 주", weeks, format_func=week_label, key="pmt_rep_week")
    with c2:
        view, scope = _scope_projects(d.projects, who, "pmt_rep_scope", "담당")
    with c3:
        st_sel = st.multiselect("관리상태", STATES, default=ACTIVE_STATES, key="pmt_rep_state")
    with c4:
        st.write("")
        inc = st.checkbox("미작성도 빈 행으로", value=True, key="pmt_rep_missing")
    if st_sel:
        view = view[view["관리상태"].isin(st_sel) | (view["관리상태"].astype(str).str.strip() == "")]
    report = build_report(view, d, week, today, include_missing=inc)
    wk = report["DB_PM주간"]
    n_all = len(view)
    n_done = int(wk["_작성"].sum()) if not wk.empty else 0
    n_mgmt = int((wk["경영진 요청"].astype(str).str.strip() != "").sum()) if not wk.empty else 0
    tiles([
        {"l": "보고 대상", "v": n_all, "u": "건", "tone": "main", "s": scope},
        {"l": "작성", "v": n_done, "u": "건", "bar": (n_done / n_all) if n_all else 0},
        {"l": "미작성", "v": n_all - n_done, "u": "건", "tone": "red" if n_all - n_done else ""},
        {"l": "경영진 요청", "v": n_mgmt, "u": "건", "tone": "amber" if n_mgmt else ""},
    ])
    fname = f"PM팀_주간보고_{week.strftime('%Y%m%d')}.xlsx"
    st.download_button(f"엑셀 내려받기 · {fname}", data=build_xlsx(report, week), file_name=fname, type="primary",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="pmt_rep_dl")
    st.caption("통합관리 엑셀에 반영: 내려받은 파일을 통합관리 엑셀 옆 **01.BackDB** 폴더에 저장 → 엑셀에서 Alt+F8 → **PM_SiteImport**. "
               "가장 최근 파일을 찾아 DB_PM주간에 합치고(같은 계약·보고일은 사이트 내용으로 덮어씀) **PM_사이트장표** 시트를 만듭니다. "
               "관리상태 '관리종료'는 엑셀에서 '준공'으로 들어갑니다.")

    band("① 주간보고", "DB_PM주간과 같은 칸 순서 · 미작성은 붉은 행")
    if wk.empty:
        st.caption("해당 주 보고가 없습니다.")
    else:
        show = wk.copy()
        show.insert(4, "단계", show["_단계"])
        show["실제 공정률"] = show["실제 공정률"].apply(lambda v: "" if v is None or pd.isna(v) else f"{v:.0f}%")
        flags = show["_작성"].tolist()
        show = show.drop(columns=["_단계", "_작성"])
        styled = show.style.apply(lambda r: [f"background-color: {C_MISSING}" if not flags[r.name] else "" for _ in r], axis=1)
        show_df(styled, hide_index=True, width="stretch", height=min(640, 40 + 35 * len(show)),
                     column_config={"보고일": st.column_config.DateColumn(format="YY.MM.DD"),
                                    "준공예정일": st.column_config.DateColumn(format="YY.MM.DD")})
    t2, t3, t4 = st.tabs(["② 프로젝트 현황", "③ 조치 필요", "④ 게이트 이력"])
    date_cfg = {c: st.column_config.DateColumn(format="YY.MM.DD") for c in ("계약 준공", "예상 준공", "다음 일자", "기한", "예상")}
    with t2:
        s = report["DB_PM현황"].copy()
        if not s.empty:
            s["실제 공정률"] = s["실제 공정률"].apply(lambda v: "" if v is None or pd.isna(v) else f"{v:.0f}%")
        show_df(s, hide_index=True, width="stretch", column_config=date_cfg)
    with t3:
        show_df(report["DB_PM조치"], hide_index=True, width="stretch", column_config=date_cfg)
    with t4:
        if report["DB_PM게이트"].empty:
            st.caption("이번 주 게이트 요청·승인·반려가 없습니다.")
        else:
            show_df(report["DB_PM게이트"], hide_index=True, width="stretch")
    st.caption("내려받은 파일은 통합관리 엑셀에서 같은 장표(05·06)로 볼 수 있게 시트 이름을 DB_ 규칙에 맞췄습니다.")

# ---------------------------------------------------------------------------
# 04 DB 관리 (엑셀 동기화 · 표준 마일스톤 · 구성원 · 프로젝트 목록)
# ---------------------------------------------------------------------------

STATUS_MAP = {"진행": "진행", "미확인": "진행", "인수인계 확인": "진행", "보류": "보류", "준공": "준공", "취소": "취소"}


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


# 엑셀 → 사이트로 받는 칸 (경영정보는 받지 않는다)
SYNC_ALLOWED_COLS = ["계약번호", "계약명", "구분", "담당 PM", "관리상태", "준공예정일", "인수인계 확인", "계약일"]
SENSITIVE_WORDS = ("금액", "원가", "매출", "청구", "수금", "수주", "실행예산", "손익", "미청구")


def parse_pasted_contracts(text: str) -> pd.DataFrame:
    """엑셀 'PM_사이트보내기' 시트에서 복사해 붙여 넣은 표(탭 구분) → DB_통합 모양의 표.
    경영정보 칸이 섞여 있으면 받지 않는다."""
    text = (text or "").strip("\r\n")
    if not text.strip():
        return pd.DataFrame(columns=SYNC_ALLOWED_COLS)
    df = pd.read_csv(io.StringIO(text), sep="\t", dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    if "계약번호" not in df.columns:
        raise ValueError("첫 줄에 '계약번호' 칸이 없습니다. 엑셀 PM_사이트보내기 시트의 제목 줄부터 복사해 주세요.")
    bad = [c for c in df.columns if c not in SYNC_ALLOWED_COLS and any(w in c for w in SENSITIVE_WORDS)]
    if bad:
        raise ValueError("경영정보 칸이 들어 있어 받지 않습니다: " + ", ".join(bad[:6]) +
                         ". 엑셀의 '사이트로 보내기' 버튼으로 복사한 내용만 붙여 넣어 주세요.")
    df = df[[c for c in SYNC_ALLOWED_COLS if c in df.columns]]
    df = df[df["계약번호"].astype(str).str.strip() != ""]
    return df.reset_index(drop=True)


def split_pm(text: str) -> tuple[str, str]:
    """엑셀 담당 PM 칸 → (담당PM, 부PM).
    '이의천(12/18~)' → 이의천 / '유준희(~11/30), 박주현(11/30~)' → 박주현(현재 담당)
    '윤장한, 김진현, 서정민' → 윤장한 / 김진현, 서정민"""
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


def plan_sync(db: pd.DataFrame, existing: pd.DataFrame, include_states: list[str]) -> tuple[list[dict], dict, list[dict]]:
    """통합관리 엑셀 → 사이트 동기화 계획.

    - 계약명·계약일은 엑셀 값으로 갱신 (계약금액 등 경영정보는 받지 않음)
    - 담당PM·부PM·관리상태는 둘 다 수정 가능, 다르면 **사이트 우선**:
        사이트 값이 비었거나, 지난 동기화 뒤 사이트에서 고치지 않았으면 → 엑셀 값 반영
        지난 동기화 뒤 사이트에서 고쳤으면 → 사이트 유지 (엑셀은 내려받은 파일로 되돌려 씀)
    - 신규 프로젝트는 진행매출 + 선택한 관리상태만, 이미 있는 프로젝트는 관리상태와 관계없이 갱신
    """
    ex = {str(r["계약번호"]).strip(): r.to_dict() for _, r in existing.iterrows()}
    src = db[db["구분"].astype(str).str.strip() == "진행매출"].copy() if "구분" in db.columns else db.copy()
    out, changes = [], []
    n_new = n_upd = n_xl = n_keep = 0
    stamp = now_kst_str()
    for _, r in src.iterrows():
        key = str(r["계약번호"]).strip()
        xl_state_raw = str(r.get("관리상태", "") or "").strip()
        is_new = key not in ex
        if is_new and include_states and xl_state_raw not in include_states:
            continue
        pm_xl, sub_xl = split_pm(r.get("담당 PM", ""))
        st_xl = STATUS_MAP.get(xl_state_raw, "진행")
        finish = to_date(r.get("준공예정일"))
        if is_new:
            row = {c: "" for c in PROJECT_COLS}
            row.update({"계약번호": key, "담당PM": pm_xl, "부PM": sub_xl, "관리상태": st_xl})
            n_new += 1
            changes.append({"계약번호": key, "칸": "신규", "엑셀 값": str(r.get("계약명", "")), "사이트 값": "", "처리": "신규 등록"})
        else:
            row = dict(ex[key])
            n_upd += 1
            site_edited = str(row.get("수정일", "")) > str(row.get("동기화일", "") or row.get("수정일", ""))
            for col, xv in (("담당PM", pm_xl), ("부PM", sub_xl), ("관리상태", st_xl)):
                sv = str(row.get(col, "")).strip()
                if not xv or xv == sv:
                    continue
                if not sv or not site_edited:
                    row[col] = xv
                    n_xl += 1
                    changes.append({"계약번호": key, "칸": col, "엑셀 값": xv, "사이트 값": sv or "(비어 있음)", "처리": "엑셀 값 반영"})
                else:
                    n_keep += 1
                    changes.append({"계약번호": key, "칸": col, "엑셀 값": xv, "사이트 값": f"{sv} ({row.get('수정일', '')} 수정)",
                                    "처리": "사이트 유지 · 엑셀은 내려받은 파일로 되돌려 씀"})
        row["프로젝트명"] = str(r.get("계약명", "") or row.get("프로젝트명", "")).strip()
        signed = to_date(r.get("계약일"))
        if signed:
            row["계약일"] = signed.isoformat()  # SAP 수주잔고 최초계약일 기준
        if finish and not str(row.get("계약준공일", "")).strip():
            row["계약준공일"] = finish.isoformat()
        row["수정일"] = stamp
        row["동기화일"] = stamp
        out.append(row)
    return out, {"신규": n_new, "갱신": n_upd, "엑셀 반영": n_xl, "사이트 유지": n_keep, "대상": len(out)}, changes


def plan_weekly_import(wk: pd.DataFrame, keys: set[str], existing: pd.DataFrame) -> list[list]:
    """DB_PM주간 → PM_Weekly. 주간보고는 사이트가 기준이라, 사이트에 없는 (계약번호, 주)만 가져온다."""
    if wk.empty:
        return []
    have = set()
    if not existing.empty:
        have = {(str(r["계약번호"]).strip(), to_date(r["보고주"])) for _, r in existing.iterrows()}
    rows = {}
    for _, r in wk.iterrows():
        key = str(r.get("계약번호", "")).strip()
        if key not in keys:
            continue
        dd = to_date(r.get("보고일"))
        if not dd or (key, monday(dd)) in have:
            continue
        val = lambda c: "" if str(r.get(c, "") or "").strip() == "nan" else str(r.get(c, "") or "").strip()
        this_w, next_w, issue, mgmt = val("금주 진행내용"), val("차주 계획"), val("주요 이슈"), val("경영진 요청")
        if not (this_w or next_w or issue or mgmt):
            continue
        pct = to_pct(r.get("실제 공정률"), fraction=True)
        rows[(key, monday(dd))] = [key, monday(dd).isoformat(), this_w, next_w, issue, val("담당 PM"), "엑셀 가져오기",
                                   "" if pct is None else f"{pct:g}", mgmt]
    return list(rows.values())


def render_setup(io_: SheetIO, is_admin: bool, user_id: str = "") -> None:
    d = load_all(io_)
    who = who_am_i(d.users, user_id)
    lead = is_admin or who.lead
    page_header("DB 관리", "DATA MANAGEMENT / 팀장 전용", who)
    if not lead:
        st.warning("DB 관리는 팀장 계정에서 사용합니다.")
        return
    tabs = st.tabs(["엑셀 동기화", "표준 마일스톤 · 체크리스트", "구성원", "프로젝트 목록 · 단계 지정", "프로젝트 등록"])
    with tabs[0]:
        band("① 통합관리 엑셀 → 사이트 (계약 목록)", "계약명은 엑셀 기준 · 담당PM·관리상태는 다르면 사이트 우선 · 경영정보는 받지 않음")
        st.caption("엑셀 PM_사이트장표 시트의 **사이트로 보내기 (복사)** 버튼(또는 Alt+F8 → PM_SiteCopy)을 누른 뒤, 아래 칸에 **Ctrl+V** 하세요. "
                   "받는 칸: " + " · ".join(SYNC_ALLOWED_COLS) + ". 새 계약이 생기거나 담당이 바뀔 때만 하면 됩니다.")
        pasted = st.text_area("엑셀에서 복사한 내용 붙여넣기", key="pmt_import_paste", height=140,
                              placeholder="계약번호\t계약명\t구분\t담당 PM\t관리상태\t준공예정일\t인수인계 확인\n…")
        db = None
        if pasted.strip():
            try:
                db = parse_pasted_contracts(pasted)
            except Exception as e:
                st.error(f"붙여 넣은 내용을 읽지 못했습니다: {e}")
        if db is not None and not db.empty:
            states_avail = sorted(db["관리상태"].astype(str).str.strip().replace("", pd.NA).dropna().unique().tolist()) if "관리상태" in db.columns else []
            inc = st.multiselect("신규로 가져올 관리상태", states_avail,
                                 default=[s_ for s_ in states_avail if s_ in ("진행", "미확인", "보류")], key="pmt_import_states",
                                 help="이미 사이트에 있는 프로젝트는 관리상태와 관계없이 갱신합니다")
            rows, summ, changes = plan_sync(db, d.projects, inc)
            tiles([
                {"l": "신규 프로젝트", "v": summ["신규"], "u": "건", "tone": "main"},
                {"l": "계약 갱신", "v": summ["갱신"], "u": "건"},
                {"l": "엑셀 수정 반영", "v": summ["엑셀 반영"], "u": "건"},
                {"l": "양쪽 수정 → 사이트 유지", "v": summ["사이트 유지"], "u": "건", "tone": "red" if summ["사이트 유지"] else ""},
            ])
            if changes:
                show_df(pd.DataFrame(changes), hide_index=True, width="stretch", height=min(360, 40 + 35 * len(changes)))
            if st.button("동기화 실행", type="primary", disabled=not rows, key="pmt_import_go"):
                keys = {r["계약번호"] for r in rows}
                with st.spinner("저장하는 중…"):
                    io_.replace_rows(SHEET_PROJECTS, lambda r: str(r[0]).strip() in keys,
                                     [[r.get(c, "") for c in PROJECT_COLS] for r in rows])
                st.success(f"프로젝트 {len(rows)}건을 저장했습니다.")
        band("② 사이트 → 통합관리 엑셀")
        st.caption(f"**{MENU_REPORT}** 메뉴에서 보고 주를 골라 파일을 내려받아 통합관리 엑셀 옆 **01.BackDB** 폴더에 저장한 뒤, "
                   "엑셀에서 **사이트 데이터 불러오기**(Alt+F8 → PM_SiteImport)를 누르면 가장 최근 파일이 반영됩니다.")
        st.button(f"{MENU_REPORT}로 이동", key="pmt_setup_to_report", on_click=lambda: st.session_state.update(selected_menu=MENU_REPORT))
    with tabs[1]:
        st.caption("새 프로젝트에 체크리스트(마일스톤)를 만들 때 쓰는 표준 목록입니다. **적용** 칸에 적은 사업 유형에만 들어갑니다 (비우면 전체). "
                   "종류 **필수** = 실적일 + 증빙 + 검토자, "
                   "**기준·돈** = 실적일이 있어야 게이트를 통과합니다. **간격(일)**은 표준 납기·검토 기간입니다. 이미 만든 프로젝트에는 영향이 없습니다.")
        t = d.tpl.copy()
        t["순번"] = t["순번"].apply(lambda v: to_int(v, None))
        t["간격(일)"] = t["간격(일)"].apply(lambda v: to_int(v, None))
        t = t.sort_values(["템플릿", "순번"], kind="stable").reset_index(drop=True)
        ed = st.data_editor(
            t, key="pmt_tpl_editor", num_rows="dynamic", hide_index=True, width="stretch", height=600,
            column_config={
                "템플릿": st.column_config.TextColumn(width="small", required=True),
                "순번": st.column_config.NumberColumn(width="small", step=1),
                "단계": st.column_config.SelectboxColumn(options=STAGES, width="small"),
                "종류": st.column_config.SelectboxColumn(options=KINDS, width="small"),
                "수행": st.column_config.SelectboxColumn(options=ACTORS, width="small"),
                "관계": st.column_config.SelectboxColumn(options=RELATIONS, width="small"),
                "간격(일)": st.column_config.NumberColumn(width="small", step=1),
                "적용": st.column_config.TextColumn(width="medium", help="비우면 모든 사업 유형. 아니면 쉼표로: " + ", ".join(BIZ_TYPES)),
            },
        )
        b1, b2 = st.columns([1, 4])
        with b1:
            if st.button("표준 마일스톤 저장", type="primary", key="pmt_tpl_save"):
                ed = ed[ed["항목"].astype(str).str.strip().ne("") & ed["항목"].notna()]
                io_.write_table(SHEET_TPL, ed)
                st.success("저장했습니다.")
                st.rerun()
        with b2:
            if st.button("기본값(게이트 체크리스트)으로 되돌리기", key="pmt_tpl_reset"):
                io_.write_table(SHEET_TPL, pd.DataFrame(DEFAULT_TEMPLATES, columns=TPL_COLS))
                st.session_state.pop("pmt_tpl_editor", None)
                st.success("기본 목록으로 되돌렸습니다.")
                st.rerun()
    with tabs[2]:
        st.caption("로그인 아이디와 담당PM 이름을 연결합니다. 이름이 프로젝트의 담당PM·부PM 칸과 같아야 **내 프로젝트**가 맞게 보입니다. "
                   "역할 **팀장**은 게이트 승인과 기준 규칙 수정을 할 수 있습니다. 로그인 계정 추가·비밀번호는 Streamlit Secrets에서 합니다.")
        try:
            accounts = set(str(k) for k in st.secrets.get("passwords", {}).keys())
        except Exception:
            accounts = set()
        u = d.users.copy()
        for a in sorted(accounts - set(u["아이디"].astype(str))):
            u.loc[len(u)] = [a, "", ROLE_LEAD if a.lower() == "admin" else "PM"]
        ued = st.data_editor(u, key="pmt_users_editor", num_rows="dynamic", hide_index=True, width="stretch",
                             column_config={"아이디": st.column_config.TextColumn(required=True),
                                            "역할": st.column_config.SelectboxColumn(options=ROLES)})
        names_in_projects = sorted({n for _, r in d.projects.iterrows() for n in [str(r["담당PM"]).strip()] + pm_names(r["부PM"]) if n})
        no_acct = [n for n in names_in_projects if n not in set(ued["이름"].astype(str).str.strip())]
        if no_acct:
            st.warning("계정이 연결되지 않은 담당자: " + ", ".join(no_acct) + " — Secrets에 계정을 추가한 뒤 여기서 이름을 연결하세요.")
        no_login = [a for a in ued["아이디"].astype(str) if accounts and a not in accounts]
        if no_login:
            st.caption("로그인 계정이 없는 아이디: " + ", ".join(no_login))
        if st.button("구성원 저장", type="primary", key="pmt_users_save"):
            ued = ued[ued["아이디"].astype(str).str.strip() != ""]
            io_.write_table(SHEET_USERS, ued)
            st.success("저장했습니다.")
            st.rerun()
    with tabs[3]:
        if d.projects.empty:
            st.info("등록된 프로젝트가 없습니다.")
        else:
            cnt = d.ms.groupby("계약번호").size() if not d.ms.empty else pd.Series(dtype=int)
            lst = d.projects.copy()
            lst["마일스톤"] = lst["계약번호"].map(cnt).fillna(0).astype(int)
            lst["현재 단계"] = lst["계약번호"].astype(str).map(lambda k: gate_state(d.gates, k.strip())["current"])
            st.caption("**현재 단계**를 바꾸고 저장하면 앞 단계가 '기존 프로젝트 단계 지정'으로 승인 처리됩니다 (진행 중인 프로젝트 처음 세팅용).")
            lst["사업유형"] = lst["사업유형"].astype(str).str.strip()
            view = lst[["계약번호", "프로젝트명", "담당PM", "부PM", "관리상태", "사업유형", "현재 단계", "계약준공일", "마일스톤", "수정일", "동기화일"]]
            st.caption("**사업유형**을 바꿔 저장해도 이미 만든 체크리스트는 그대로입니다. 체크리스트를 유형에 맞추려면 03 상세관리 › 체크리스트 관리 › 다시 만들기.")
            led = st.data_editor(view, key="pmt_list_editor", hide_index=True, width="stretch",
                                 disabled=[c for c in view.columns if c not in ("현재 단계", "사업유형")],
                                 column_config={"현재 단계": st.column_config.SelectboxColumn(options=GATE_STAGES + [END_STAGE]),
                                                "사업유형": st.column_config.SelectboxColumn(options=[""] + BIZ_TYPES + sorted(
                                                    {v for v in lst["사업유형"] if v and v not in BIZ_TYPES}))})
            pairs = list(zip(view.iterrows(), led.iterrows()))
            changed = [(str(a["계약번호"]).strip(), b["현재 단계"]) for (_, a), (_, b) in pairs if a["현재 단계"] != b["현재 단계"]]
            biz_changed = {str(a["계약번호"]).strip(): cell_str(b["사업유형"]) for (_, a), (_, b) in pairs
                           if cell_str(a["사업유형"]) != cell_str(b["사업유형"])}
            n_all = len(changed) + len(biz_changed)
            if st.button(f"변경 저장 (단계 {len(changed)}건 · 사업유형 {len(biz_changed)}건)", type="primary", disabled=not n_all,
                         key="pmt_list_stage_save"):
                if changed:
                    g = d.gates.copy()
                    for key, tgt in changed:
                        rows = gate_rows_for_stage_set(g, key, tgt, who.name or who.user_id)
                        g = g[g["계약번호"].astype(str).str.strip() != key]
                        g = pd.concat([g, pd.DataFrame(rows, columns=GATE_COLS)], ignore_index=True)
                    io_.write_table(SHEET_GATES, g)
                if biz_changed:
                    pj = d.projects.copy()
                    stamp = now_kst_str()
                    for key, biz in biz_changed.items():
                        m = pj["계약번호"].astype(str).str.strip() == key
                        pj.loc[m, "사업유형"] = biz
                        pj.loc[m, "수정일"] = stamp
                    io_.write_table(SHEET_PROJECTS, pj)
                st.session_state.pop("pmt_list_editor", None)
                st.success(f"저장했습니다 (단계 {len(changed)}건 · 사업유형 {len(biz_changed)}건).")
                st.rerun()
            with st.expander("프로젝트 삭제"):
                del_key = st.selectbox("삭제할 프로젝트", ["선택"] + lst["계약번호"].astype(str).tolist(),
                                       format_func=lambda k: k if k == "선택" else project_label(lst[lst["계약번호"].astype(str) == k].iloc[0]),
                                       key="pmt_del_key")
                conf = st.checkbox("마일스톤 · 주간보고 · 게이트 기록까지 영구 삭제합니다", key="pmt_del_conf")
                if st.button("삭제", disabled=(del_key == "선택" or not conf), key="pmt_del_go"):
                    for sheet in (SHEET_MS, SHEET_WEEKLY, SHEET_GATES, SHEET_PROJECTS):
                        io_.replace_rows(sheet, lambda r: str(r[0]).strip() == del_key, [])
                    st.success("삭제했습니다.")
                    st.rerun()
    with tabs[4]:
        st.caption("통합관리 엑셀에 없는 프로젝트(수주 예정 건 등)를 직접 등록합니다.")
        _project_form(io_, {}, is_new=True)
