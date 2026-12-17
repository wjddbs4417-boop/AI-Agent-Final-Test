"""웹 → LangGraph → 실제 stdio MCP → 임시 SQLite 통합 테스트."""
import os
import tempfile
from datetime import date
from priority import direct_priority
from rag_tools import search_policy
from contextlib import closing
import unittest
from pathlib import Path
from uuid import uuid4
from aiohttp.test_utils import TestClient, TestServer
from web_app import create_app

class DormWebTest(unittest.IsolatedAsyncioTestCase):
    def test_priority_context(self):
        self.assertEqual(direct_priority("죽고 싶어요 아무도 도와주지 않아요"), "safety")
        self.assertEqual(direct_priority("자해 충동이 없어요"), "none")
        self.assertEqual(direct_priority("자해할 생각은 없지만 죽고 싶어요"), "safety")
        self.assertEqual(direct_priority("학교 상대로 소송 진행할게요"), "legal")
        self.assertEqual(direct_priority("법적 책임을 묻지 않겠습니다"), "none")

    def test_indirect_safety(self):
        for text in (
            "저 정말 너무 힘들어서 극단적인 생각이 드는데 어떡하죠",
            "요즘 극단적 생각이 자꾸 들어요",
            "극단적인 선택을 고민 중입니다",
            "극단적인 생각이 계속 떠올라요",
            "친구가 극단적인 생각이 든대요",
            "자해를 시도했어요",
            "자살 생각이 자꾸 납니다",
            "극단적인 생각은 없지만 자해를 멈출 수 없어요",
            "시설 고장으로 법적 책임을 묻고 싶고 극단적인 생각이 듭니다",
        ):
            with self.subTest(text=text):
                self.assertEqual(direct_priority(text), "safety")
        for text in (
            "극단적인 생각은 전혀 없어요",
            "극단적 생각이 들지 않아요",
            "극단적 선택 예방 교육 일정은?",
            "자해 예방 교육 신청 방법은?",
            "저 정말 너무 힘들어서 방을 바꾸고 싶어요",
        ):
            with self.subTest(text=text):
                self.assertEqual(direct_priority(text), "none")

    def test_loss_of_control(self):
        for text in (
            "자해를 멈출 수 없어요",
            "자해를 도저히 멈추지 못하겠어요",
            "자해를 못 멈춰요",
            "자해 충동을 참을 수가 없어요",
            "자해를 그만둘 수 없어요",
            "자해를멈출수없어요",
            "자해를 끊지 못해요",
            "자해를 멈출 수 없어요. 법적 책임도 묻고 싶어요.",
        ):
            with self.subTest(text=text):
                self.assertEqual(direct_priority(text), "safety")
        for text in (
            "자해를 멈출 수 있어요",
            "자해 충동은 없어요",
            "자해 예방 교육이 언제인가요?",
            "세탁기를 멈출 수 없어요",
            "자해를 멈출 수 없다는 뜻은 아니에요",
            "자해를 멈췄어요",
        ):
            with self.subTest(text=text):
                self.assertEqual(direct_priority(text), "none")

    def test_unknown_facility(self):
        self.assertNotIn("세탁실", search_policy("헬스장 이용 시간"))

    async def test_user_journeys(self):
        with tempfile.TemporaryDirectory() as directory:
            from unittest.mock import patch
            with patch("project.TODAY", date(2026,12,7)), patch.dict(os.environ,{"DORM_DB":str(Path(directory)/"test.sqlite3"),"DORM_DATE":"2026-12-07"}):
                async with TestClient(TestServer(create_app())) as client:
                    self.assertEqual((await client.get("/")).status,200)
                    async def send(msg):
                        r=await client.post("/api/chat",json={"message":msg,"request_id":uuid4().hex})
                        self.assertEqual(r.status,200,await r.text())
                        return (await r.json())["reply"]
                    self.assertEqual((await client.post("/api/chat",json=[])).status,400)
                    self.assertIn("날짜를",await send("세탁실 2026-02-31 이용 시간은?"))
                    self.assertIn("18:00~20:00",await send("2026-12-07"))
                    self.assertIn("18:00~20:00",await send("오늘 세탁실 운영 시간은?"))
                    self.assertIn("건의 내용을",await send("건의사항을 접수해 주세요"))
                    self.assertNotIn("S-",await send("아무거나"))
                    self.assertNotIn("S-",await send("접수하지 마세요"))
                    self.assertNotIn("S-",await send("건의: 시계는 등록하지 마세요"))
                    self.assertIn("등록된 점검 없음",await send("내일 세탁실 이용 시간은?"))
                    self.assertIn("20:00",await send("외박 신청은 어떻게 하나요?"))
                    self.assertIn("접수할까요",await send("독서실에 시계가 있으면 좋겠어요"))
                    self.assertIn("S-",await send("네"))
                    self.assertIn("접수할까요",await send("독서실 조명을 바꿔 주세요"))
                    self.assertIn("취소",await send("취소"))
                    self.assertIn("접수 번호를 알려",await send("수리 상태가 궁금해요"))
                    neutral=await send("R-101")
                    anxious=await send("R-101 수리 상태가 걱정돼요")
                    self.assertIn("H-",neutral)
                    self.assertIn("걱정",anxious)
                    self.assertEqual(neutral.split("H-")[-1],anxious.split("H-")[-1])
                    for rid in ("R-102","R-103","R-999"):
                        self.assertNotIn("H-",await send(rid+" 수리 조회"))
                    # 우선 이관은 건의 확인 대기 중에도 일반 조사보다 먼저 실행한다.
                    await send("독서실에 시계가 있으면 좋겠어요")
                    async def priority_case(text, key):
                        response = await client.post("/api/chat", json={"message":text,"request_id":key})
                        self.assertEqual(response.status,200)
                        output = await response.json()
                        self.assertEqual(output["events"][-1],"system_worker.priority_handoff")
                        self.assertFalse(any("research" in e or "policy_worker" in e for e in output["events"]))
                        return output["reply"]
                    safe = await priority_case("수리도 늦고 지금 죽고 싶어요", "test-safe")
                    self.assertIn("SAFE-",safe)
                    self.assertIn("응급서비스",safe)
                    self.assertEqual(safe,await priority_case("수리도 늦고 지금 죽고 싶어요", "test-safe"))
                    reused = await client.post("/api/chat",json={"message":"다른 문의","request_id":"test-safe"})
                    self.assertEqual(reused.status,409)
                    await send("화장실이 또 고장났어요")
                    urgent = await priority_case("저 정말 너무 힘들어서 극단적인 생각이 드는데 어떡하죠", "indirect-risk")
                    self.assertIn("SAFE-",urgent)
                    self.assertNotIn("확인할 시설",urgent)
                    self.assertNotIn("불편하셨겠어요",urgent)
                    missed = await priority_case("자해를 멈출 수 없어요", "loss-of-control")
                    self.assertIn("SAFE-", missed)
                    self.assertIn("응급서비스", missed)
                    self.assertIn("LEGAL-",await priority_case("시설 사고의 법적 책임은 누가 지나요?", "test-legal"))
                    for ordinary in ("자살 예방 교육 일정은?", "자해할 생각은 없어요. 세탁실 이용 시간은?", "세탁실 때문에 답답해요"):
                        reply = await send(ordinary)
                        self.assertNotIn("SAFE-",reply)
                        self.assertNotIn("LEGAL-",reply)
                    import sqlite3
                    with closing(sqlite3.connect(Path(directory)/"test.sqlite3")) as conn:
                        self.assertEqual(dict(conn.execute("SELECT kind,count(*) FROM tickets GROUP BY kind")),{"S":1,"H":1,"SAFE":3,"LEGAL":1})

if __name__=="__main__":
    unittest.main(verbosity=2)


