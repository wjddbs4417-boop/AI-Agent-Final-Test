"""생활관 PDF와 건의 의도 분류에 대한 회귀 시험. 실제 파일 및 DB를 변경하지 않는다."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
import os
import sqlite3
import unittest

import pymupdf
from aiohttp.test_utils import TestClient, TestServer

import rag_tools as rag
from project import classify
from web_app import create_app


def make_pdf(*pages):
    with pymupdf.open() as doc:
        for text in pages:
            doc.new_page().insert_text((40, 50), text, fontname="korea")
        return doc.tobytes()


class PdfTests(unittest.IsolatedAsyncioTestCase):
    def test_guide(self):
        records = rag.articles()
        self.assertEqual([r[0] for r in records], ["1.1","1.2","1.3","1.4","1.5","2.1","2.2"])
        for number, title, body, _ in records:
            self.assertEqual(rag.search_policy(title), f"[생활관_지침 {number} {title}] {body}")

    def test_multipage_and_empty(self):
        with TemporaryDirectory() as tmp, patch.object(rag, "SOURCE", Path(tmp)/"rules.pdf"):
            for data in [b"", b"%PDF-broken", make_pdf("자료 없음"), make_pdf("1.1 세탁실")]:
                rag.SOURCE.write_bytes(data)
                self.assertEqual(rag.search_policy("세탁실"), rag.UNAVAILABLE)
            rag.SOURCE.write_bytes(make_pdf("1.1 세탁실\n첫 문장", "다음 문장\n1.2 독서실\n자료"))
            self.assertEqual(rag.articles()[0][2], "첫 문장 다음 문장")
            self.assertEqual(len(rag.articles()), 2)

    def test_topic(self):
        for msg in ["세탁기를 새로 추가해주세요", "새탁기를 새로 추가해주세요",
                    "세탁기 한 대 더 설치해 주세요", "건조기를 추가해 줘", "정수기 증설 부탁합니다"]:
            self.assertEqual(classify(msg).intent, "possible", msg)
        for msg in ["새탁실 이용 시간은?", "세탁실 추가 점검 일정은?", "세탁기 추가 비용은?"]:
            self.assertEqual(classify(msg).intent, "policy", msg)
        self.assertEqual(classify("세탁기 고장이야").intent, "repair")

    async def test_web_recovery_and_consent(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp)/"temp.sqlite"
            pdf = Path(tmp)/"rules.pdf"
            with patch.dict(os.environ, {"DORM_DB": str(db), "DORM_DATE":"2026-12-07"}), patch.object(rag, "SOURCE", pdf):
                async with TestClient(TestServer(create_app())) as client:
                    async def send(msg):
                        res = await client.post("/api/chat", json={"message":msg, "request_id":uuid4().hex})
                        self.assertEqual(res.status, 200)
                        return (await res.json())["reply"]

                    question = "2026-12-07 세탁실 이용 시간은?"
                    for time in ("06:00", "08:00"):
                        pdf.write_bytes(make_pdf("1.1 세탁실 이용 시간\n세탁실은 "+time+"부터 이용 가능"))
                        self.assertIn(time, await send(question))
                    pdf.unlink()
                    result = await send(question)
                    self.assertIn(rag.UNAVAILABLE, result)
                    self.assertIn("18:00~20:00",result)
                    self.assertNotIn("08:00",result)
                    pdf.write_bytes(b"%PDF-broken")
                    status = await send("R-101 수리 상태가 궁금해요")
                    self.assertIn(rag.UNAVAILABLE,status)
                    self.assertIn("수리 중",status)
                    self.assertIn("SAFE-",await send("극단적인 생각이 들어요"))
                    original = "새탁기를 새로 추가해주세요"
                    self.assertIn("접수할까요",await send(original))
                    self.assertIn("S-",await send("네, 접수해 주세요"))
                    self.assertIn("접수할까요",await send("세탁기를 새로 추가해주세요"))
                    self.assertIn("취소",await send("아니요, 취소할게요"))
                    pdf.write_bytes(make_pdf("1.1 세탁실 이용 시간\n세탁실은 09:00부터 이용 가능"))
                    self.assertIn("09:00",await send(question))
                with closing(sqlite3.connect(db)) as con:
                    self.assertEqual(con.execute("SELECT content FROM tickets WHERE kind='S'").fetchall(), [(original,)])


if __name__=="__main__":
    unittest.main()
