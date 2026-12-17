"""별도 stdio MCP 서버. 외부 학교 시스템 대신 가상 일정과 SQLite를 사용한다."""
import json
import sqlite3
from uuid import uuid4
from fastmcp import FastMCP
from config import ROOT, DB, TODAY
from counseling import details, REPEAT, decision
from contextlib import closing
import re

mcp = FastMCP("dorm-service")

def facility_rows(section, keys):
    """시설 자료는 조회할 때만 읽는다. 파일 오류가 우선 이관을 중단시키지 않는다."""
    try:
        rows = json.loads((ROOT / "data/시설기록.json").read_text(encoding="utf-8-sig"))[section]
        if isinstance(rows, list) and all(isinstance(row, dict) and
                all(isinstance(row.get(k), str) and row[k].strip() for k in keys) for row in rows):
            return rows
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None

UNAVAILABLE = "현재 시설 기록을 읽을 수 없습니다. 잠시 후 다시 조회하거나 생활관 담당자에게 문의해 주세요."


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=15)
    conn.execute("CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, kind TEXT, source TEXT, content TEXT, created TEXT, UNIQUE(kind,source))")
    return conn

def record(kind, source, content):
    conn = connect()
    try:
        with conn:
            number = kind + "-" + uuid4().hex[:12].upper()
            conn.execute("INSERT INTO tickets VALUES (?,?,?,?,?) ON CONFLICT(kind,source) DO NOTHING",
                         (number, kind, source, content, TODAY.isoformat()))
            return conn.execute("SELECT id FROM tickets WHERE kind=? AND source=?", (kind, source)).fetchone()[0]
    finally:
        conn.close()

@mcp.tool
def get_schedule(facility: str, day: str) -> dict:
    """시설과 날짜로 점검 시간을 조회한다."""
    rows = facility_rows("schedules", ("facility","date","start","end","reason"))
    if rows is None:
        return {"error": UNAVAILABLE}
    return {"facility": facility, "date": day, "events": [e for e in rows if e["facility"]==facility and e["date"]==day]}

@mcp.tool
def get_repair(repair_id: str) -> dict:
    """가상 수리 접수 번호로 처리 상태와 예정일을 조회한다."""
    rows = facility_rows("repairs", ("id","item","status","due"))
    if rows is None:
        return {"error": UNAVAILABLE}
    return next((r for r in rows if r["id"]==repair_id), {"error":"등록되지 않은 수리 번호입니다."})

@mcp.tool
def submit_fault(content: str, request_id: str) -> dict:
    """학생이 확인한 신규 수리 요청을 저장한다. 반복 건은 같은 행에 이관 표시를 둔다."""
    if not request_id.strip() or details(content)[1]["kind"]!="fault_confirm":
        return {"error":"위치와 고장 증상을 확인해 주세요."}
    repeated=bool(re.search(REPEAT,content))
    tag="[반복 고장 이관] " if repeated else "[수리 접수] "
    return {"ticket":record("FIX",request_id,tag+content),"repeated":repeated}


@mcp.tool
def get_fault(ticket: str) -> dict:
    """신고 내용이나 개인정보를 공개하지 않고 로컬 접수 이력만 확인한다."""
    with closing(connect()) as conn:
        row=conn.execute("SELECT content FROM tickets WHERE kind='FIX' AND id=?", (ticket,)).fetchone()
    if not row:
        return {"status":"등록되지 않은 신고 번호입니다."}
    state="반복 고장으로 담당자 확인 목록에 이관" if row[0].startswith("[반복 고장 이관]") else "수리 요청 접수"
    return {"status":f"{ticket} · {state} 기록이 있습니다. 이후 수리 진행 상태는 담당자에게 확인해 주세요."}


@mcp.tool
def submit_suggestion(content: str, request_id: str) -> dict:
    """접수 의사가 확인된 건의를 저장한다. 같은 요청은 같은 번호를 반환한다."""
    if decision(content)=="no":
        return {"error":"접수 거부 의사를 확인하여 저장하지 않았습니다."}
    if not content.strip() or not request_id.strip():
        return {"error":"건의 내용과 요청 번호가 필요합니다."}
    return {"ticket":record("S",request_id,content.strip())}

@mcp.tool
def handoff_repair(repair_id: str) -> dict:
    """서버가 지연 조건을 재검사한 뒤 담당자 목록에 한 번 기록한다."""
    r = get_repair(repair_id)
    if "error" in r or r["status"] == "완료" or r["due"] >= TODAY.isoformat():
        return {"error":"이관 조건을 충족하지 않습니다."}
    return {"ticket":record("H",repair_id,f"{r['item']} · {r['status']} · 예정일 {r['due']} 경과")}

@mcp.tool
def priority_handoff(category: str, content: str, request_id: str) -> dict:
    """학생 안전 또는 법적 책임 문의를 우선 목록에 기록한다."""
    kinds = {"safety":"SAFE","legal":"LEGAL"}
    if category not in kinds or not content.strip() or not request_id.strip():
        return {"error":"이관에 필요한 정보가 부족합니다."}
    return {"ticket":record(kinds[category],request_id,content.strip())}

if __name__ == "__main__":
    import sys
    if "--list" in sys.argv:
        conn = connect()
        try:
            for row in conn.execute("SELECT id,kind,content,created FROM tickets ORDER BY CASE kind WHEN 'SAFE' THEN 0 WHEN 'LEGAL' THEN 1 ELSE 2 END, rowid DESC"):
                print(*row, sep=" | ")
        finally:
            conn.close()
    else:
        mcp.run(show_banner=False)

