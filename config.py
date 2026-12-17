"""기숙사 수업용 시스템의 기준일, 경로 및 감정별 응대 지침."""
from datetime import date
from pathlib import Path
import os
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
TODAY = date.fromisoformat(os.getenv("DORM_DATE", "2026-12-07"))
DB = Path(os.getenv("DORM_DB", str(ROOT / "runtime" / "dorm.sqlite3")))
STYLE = {
    "불편": "기다리거나 이용하면서 겪으신 불편을 말씀해 주셔서 감사합니다.",
    "불안": "걱정되실 수 있어요. 확인된 내용과 다음 절차를 안내드릴게요.",
    "감사": "말씀 감사합니다.",
    "중립": "",
}
MODEL = os.getenv("DORM_MODEL", "gemini-3.8-flash")

