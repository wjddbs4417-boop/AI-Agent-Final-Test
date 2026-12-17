"""번호가 있는 조항을 색인하고 글자 n-gram 벡터의 코사인 유사도로 검색한다."""
from collections import Counter
from functools import lru_cache
from math import sqrt
import re
import pymupdf
from config import ROOT

SOURCE = ROOT / "data" / "생활관_지침.pdf"

def vector(text):
    words = re.findall(r"[가-힣a-z0-9]+", text.lower())
    return Counter(word[i:i+2] for word in words for i in range(len(word)-1))

UNAVAILABLE = "현재 생활관 지침 PDF를 읽을 수 없어 규정을 확인하지 못했습니다. 잠시 후 다시 문의해 주세요."


def articles():
    """매 조회마다 현재 파일을 확인한다. 파일이 없을 때 이전 규정을 반환하지 않는다."""
    return _parse_pdf(SOURCE.read_bytes())


@lru_cache(maxsize=1)
def _parse_pdf(data: bytes):
    """동일한 PDF 바이트만 재사용한다. 파일 핸들은 검색 중에도 잡아 두지 않는다."""
    if not data:
        raise ValueError("빈 PDF")
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        if not pdf.is_pdf or pdf.needs_pass or pdf.is_repaired:
            raise ValueError("손상되었거나 암호화된 PDF")
        text = "\n".join(page.get_text("text") for page in pdf)
    headings = list(re.finditer(r"^(\d+\.\d+)[ \t]+([^\n]+)$", text, re.M))
    if not headings:
        raise ValueError("생활관 지침 PDF에서 조항 제목을 찾을 수 없습니다.")
    records = []
    for i, match in enumerate(headings):
        number, title = match.groups()
        end = headings[i+1].start() if i+1 < len(headings) else len(text)
        body = " ".join(text[match.end():end].split())
        if not body:
            raise ValueError(f"생활관 지침 {number} 조항에 본문이 없습니다.")
        records.append((number, title, body, vector((title + " ") * 3 + body)))
    return records

def search_policy(query: str) -> str:
    """생활관 생활 수칙 및 시설 민원 지침을 검색해 조항과 출처를 반환한다."""
    q = vector(query)
    matches = []
    # 여러 시설에 공통으로 쓰이는 단어만 일치할 때 다른 시설의 규정을 반환하지 않는다.
    anchors = {"세탁실":"세탁", "독서실":"독서", "정숙":"정숙", "외박":"외박",
               "방문객":"방문", "건의":"건의", "수리":"수리"}
    try:
        records = articles()
    except (OSError, ValueError, RuntimeError):
        return UNAVAILABLE
    for number, title, body, doc in records:
        subject = title.split()[0]
        if anchors.get(subject, subject) not in query:
            continue
        dot = sum(v * doc[k] for k, v in q.items())
        if dot:
            score = dot / sqrt(sum(v*v for v in doc.values()) * sum(v*v for v in q.values()))
            matches.append((score, f"[{SOURCE.stem} {number} {title}] {body}"))
    return max(matches)[1] if matches else "관련 조항을 확인할 수 없습니다."

