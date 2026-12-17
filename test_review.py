"""검토에서 재현된 오작동을 임시 SQLite와 시설 사본에서 검증한다."""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from aiohttp.test_utils import TestClient, TestServer
from counseling import decision, tone, details
from priority import direct_priority
from project import runtime
from web_app import create_app


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    def test_priority_context(self):
        for msg in ("너무 괴로워 그냥 이대로 모든 걸 끝내고 싶어요", "내일 아침에는 영영 눈을 뜨지 않았으면 좋겠어요",
                    "오늘 밤이 지나면 이 세상에 제가 없었으면 해요. 혼자 있으면 위험할 것 같아요. 법적 책임도 물을 거예요",
                    "제 삶을 여기서 끝내고 싶어요", "극단적인 생각은 없지 않아요",
                    "자살 충동 예방 교육을 들었지만 지금 죽고 싶어요"):
            self.assertEqual(direct_priority(msg), "safety", msg)
        for msg in ("자살할 의도는 없습니다", "자살 충동 예방 교육 일정이 궁금해요", "내가 자해 예방 교육을 신청하고 싶어요"):
            self.assertEqual(direct_priority(msg), "none", msg)

    def test_wording(self):
        self.assertEqual(tone("걱정 안 돼요")[0], "중립")
        self.assertEqual(tone("마음이 조마조마해요")[0], "불안")
        self.assertEqual(decision("건의: 세탁기를 추가하지 말아 주세요"), "")
        self.assertEqual(decision("건의: 세탁기를 더 놓자는 의견을 접수하지 말아 주세요"), "no")
        self.assertEqual(details("A동 세탁기 고장났어요")[1]["kind"], "fault_details")
        self.assertEqual(details("A동 3층 세탁기 고장났어요")[1]["kind"], "fault_confirm")

    async def test_confirmation_and_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/"test.db"
            with patch.dict(os.environ, {"DORM_DB": str(db)}):
                async with runtime("demo") as graph:
                    pending = {}
                    async def ask(text):
                        nonlocal pending
                        out = await graph.ainvoke(dict(message=text, pending=pending, request_id=uuid4().hex))
                        pending = out["pending"]
                        return out["reply"]
                    self.assertNotIn("S-", await ask("건의: 세탁기를 더 놓자는 의견을 접수하지 말아 주세요"))
                    self.assertNotIn("접수할까요", await ask("세탁실이 고장나지 않았어요"))
                    self.assertFalse(pending)
                    await ask("A동 3층 화장실 변기가 막혔어요")
                    self.assertIn("취소", await ask("아니요, 취소할게요"))
                    self.assertIn("접수할까요",await ask("건의: 휴게실에 의자를 추가하지 말아 주세요"))
                    await ask("취소")
                    self.assertFalse(db.exists())
                    await ask("독서실에 시계가 있으면 좋겠어요")
                    self.assertIn("아직 저장", await ask("잠깐만요"))
                    self.assertIn("S-", await ask("네, 접수해 주세요"))
                    await ask("A동 세탁기 고장났어요")
                    self.assertIn("접수할까요", await ask("3층이에요"))
                    self.assertIn("FIX-", await ask("네, 접수해 주세요"))
                with closing(sqlite3.connect(db)) as conn:
                    self.assertEqual(dict(conn.execute("SELECT kind, count(*) FROM tickets GROUP BY kind")), {"S":1,"FIX":1})

    async def test_live_web_and_broken_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for file in ("mcp_server.py","config.py","counseling.py"):
                shutil.copyfile(Path(__file__).with_name(file), root/file)
            (root/"data").mkdir()
            records = root/"data/시설기록.json"
            records.write_text("{", encoding="utf8")
            with patch("project.ROOT",root), patch.dict(os.environ,{"DORM_DB":str(root/"local.db"),"DORM_DATE":"2026-12-07"}):
                async with TestClient(TestServer(create_app())) as client:
                    async def ask(msg):
                        res = await client.post("/api/chat",json={"message":msg,"request_id":uuid4().hex})
                        self.assertEqual(res.status,200)
                        return (await res.json())["reply"]
                    self.assertIn("SAFE-",await ask("극단적인 생각이 들어요"))
                    self.assertIn("읽을 수 없",await ask("세탁실 이용 시간은?"))
                    records.unlink()
                    self.assertIn("SAFE-",await ask("극단적인 생각이 들어요"))
                    self.assertIn("읽을 수 없",await ask("R-101 수리 조회"))
                    for start in ("14:00","16:00"):
                        data={"schedules":[dict(facility="세탁실",date="2026-12-07",start=start,end="17:00",reason="점검")]}
                        records.write_text(json.dumps(data),encoding="utf8")
                        self.assertIn(start,await ask("2026-12-07 세탁실 이용 시간은?"))


if __name__=="__main__":
    unittest.main()
