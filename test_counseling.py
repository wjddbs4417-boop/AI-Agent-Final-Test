"""신규 고장 접수와 감정별 응대 회귀 테스트. 실제 운영 DB는 사용하지 않는다."""
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from project import runtime, classify
from counseling import level, opening

MESSAGE = "화장실이 또 고장나서 진짜 짜증납니다 빨리 고쳐주세요"


class CounselingTest(unittest.IsolatedAsyncioTestCase):
    def test_emotions(self):
        for text, emotion in [("화장실이 고장났어요","중립"),("걱정돼요","불안"),
                              ("너무 답답해요","불편"),(MESSAGE,"분노"),
                              ("정말 속상해요","슬픔"),("수리해 주셔서 감사합니다","감사")]:
            self.assertEqual(classify(text).emotion, emotion)
        self.assertEqual([level(t,"불편") for t in ("조금 불편","불편","진짜 불편")],["낮음","보통","높음"])
        self.assertNotIn("완료", opening(MESSAGE,dict(emotion="분노",intensity="높음",empathy="수리 완료되셨겠어요.")))

    async def test_repair(self):
        with tempfile.TemporaryDirectory() as folder:
            db=Path(folder)/"requests.sqlite"
            with patch.dict(os.environ,{"DORM_DB":str(db)}):
                async with runtime("demo") as graph:
                    pending={}
                    async def ask(message):
                        nonlocal pending
                        result=await graph.ainvoke(dict(message=message,pending=pending,request_id=uuid4().hex))
                        pending=result["pending"]
                        return result
                    first=await ask(MESSAGE)
                    self.assertEqual(first["analysis"]["intensity"],"높음")
                    self.assertIn("또 고장",first["reply"])
                    self.assertNotIn("접수 번호",first["reply"])
                    self.assertIn("고장 부위",(await ask("A동 3층"))["reply"])
                    self.assertIn("이관할까요",(await ask("변기가 막혔어요"))["reply"])
                    self.assertFalse(db.exists())
                    saved=await ask("네")
                    ticket=re.search("FIX-[0-9A-F]{12}",saved["reply"])[0]
                    self.assertIn("이관 기록",(await ask(ticket))["reply"])
                    self.assertIn("접수할까요",(await ask("B동 2층 세면대가 고장났어요"))["reply"])
                    self.assertIn("취소",(await ask("취소"))["reply"])
                    await ask("B동 2층 세면대가 고장났어요")
                    reply=(await ask("네"))["reply"]
                    self.assertIn("FIX-", reply)
                    self.assertNotIn("이관",reply)
                    self.assertNotIn("접수 번호",(await ask("화장실 수리해주셔서 감사합니다"))["reply"])
                    self.assertIn("접수 번호",(await ask("수리 상태가 궁금해요"))["reply"])
                    self.assertIn("R-102",(await ask("R-102"))["reply"])
                    await ask(MESSAGE)
                    self.assertIn("LEGAL-",(await ask("학교에 법적 책임을 묻겠습니다"))["reply"])
                    self.assertFalse(pending)
                with closing(sqlite3.connect(db)) as con:
                    self.assertEqual(con.execute("SELECT count(*) FROM tickets WHERE kind='FIX'").fetchone()[0],2)


if __name__=="__main__":
    unittest.main()
