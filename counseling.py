"""생활관 문의의 감정 단서, 응대 문구와 신규 고장 신고 대화."""
import re

CUES = [
    ("분노", r"짜증|화가\s*나|화가\s*납|화나|화났|열받|열이\s*받|분노|빡치|빡쳐|열불"),
    ("불안", r"걱정|조마조마|마음이\s*놓이지\s*않|불안|초조|무서|무섭|겁이|두려|불안해"),
    ("슬픔", r"슬프|슬퍼|속상|우울|서럽|서러|눈물|울고\s*싶|외로|외롭|마음이\s*아"),
    ("불편", r"불편|답답|곤란|힘들|불쾌|불만"),
    ("감사", r"고마워|고맙|감사"),
]
FACILITY = r"화장실|세탁실|독서실|샤워실|휴게실|세탁기|건조기|에어컨|엘리베이터|정수기|냉장고|난방|인터넷|와이파이"
PART = r"변기|세면대|수도꼭지|배수구|샤워기|온수|냉수|수압|전등|조명|형광등|문고리|문손잡이|도어락|콘센트|창문|출입문|환풍기|칸막이|하수구|세탁기|건조기|에어컨|엘리베이터|정수기|냉장고|난방|인터넷|와이파이"
BUILDING = r"(?<![가-힣])(?:[A-Za-z0-9]{1,6}\s*동|[가-힣]{1,6}관|본관|별관)"
FLOOR = r"(?:지하\s*)?\d+\s*층"
ROOM = r"\d+\s*호(?:실)?"
LOCATION = "|".join((BUILDING, FLOOR, ROOM))
SYMPTOM = r"누수|물이?\s*(?:계속\s*)?(?:새|샙|샌|안\s*내려|안\s*나|넘쳐|넘치)|막혔|막혀|막힘|깨졌|부서|파손|작동이?\s*안|안\s*켜|안\s*열|안\s*돼|안\s*되|안\s*됩|망가"
FAULT = r"고장|고쳐|고치|수리\s*(?:해|요청|신청|부탁)|" + SYMPTOM
REPEAT = r"또다시|또\s*(?:고장|망가|막|물|안|같은|변기|세면대)|다시\s*고장|재발|반복|몇\s*번째|여러\s*번|벌써\s*\d+\s*번"
RID = r"(?:R-?\d+|FIX-[0-9a-f]{12})"
YES = re.compile(r"(?:네|예|응|넵|좋아요|확인|동의(?:합니다|해요)?|(?:네|예|응|넵)?(?:접수|신고|등록|이관|진행|전달)(?:해줘요?|해주세요|부탁드려요|부탁합니다)?|해줘요?|해주세요)")
NO = re.compile(r"(?:아니요?|아뇨|싫어요|안할래요|(?:아니요?|아뇨)?(?:신고|접수|건의|이관)?취소(?:할게요|해줘요?|해주세요|합니다|할래요)?|하지마세요|하지말아주세요)")
REFUSE = re.compile(r"(?:신고|접수|건의|등록|전달|이관)(?:는|은|을|를|도)?(?:하지(?:는)?(?:마|말|않)|안(?:할|해|하)|취소|하지말아|하지말고)|(?:접수|신고|이관)하지않")
NOT_BROKEN = re.compile(r"고장(?:이|은|난게|난것이|난건|은)?(?:아니|없|안나|나지않|난게아니)|고장(?:이)?나지않|고장(?:은|이)?아닙")
NEGATED = re.compile(r"^(?:이|가|은|는|도)?(?:전혀|별로|하나도)?(?:안(?:되|돼|해|나)|없|(?:하|되|스럽|나)?지(?:는)?않)")

def decision(text):
    compact = re.sub(r"[\s,，.!。!~]+", "", text)
    if NO.fullmatch(compact) or REFUSE.search(compact):
        return "no"
    return "yes" if YES.fullmatch(compact) else ""

def emotion_cue(text):
    negated = False
    for emotion, pattern in CUES:
        for hit in re.finditer(pattern, text):
            if NEGATED.match(re.sub(r"\s+", "", text[hit.end():])):
                negated = True
                continue
            return emotion, hit.group(), False
    return "중립", "", negated

def tone(text):
    return emotion_cue(text)[:2]


def level(text, emotion):
    if emotion == "중립":
        return "낮음"
    if re.search(r"진짜|너무|정말|엄청|굉장히|매우|미치겠|!!|도저히|극도로", text):
        return "높음"
    return "낮음" if re.search(r"조금|약간|살짝|좀\s", text) else "보통"


def repair_turn(text, pending, emotion):
    """접수 동의와 조회를 분리하고, 미완성 신고에는 필요한 정보만 더 묻는다."""
    kind = pending.get("kind")
    if re.search(RID, text, re.I):
        return "lookup", text
    if kind == "fault_confirm" and decision(text) == "yes":
        return "submit", pending["text"]
    if NOT_BROKEN.search(re.sub(r"\s+", "", text)):
        return "no_fault", text
    if re.search(r"수리|고장|고쳐", text) and re.search(r"현황|상태|진행|조회|접수\s*번호|언제|처리\s*결과|어떻게\s*됐", text):
        return "lookup", text
    if emotion == "감사" and not re.search(r"또\s*고장|고쳐\s*주세|수리해\s*주세|이용|시간|언제|건의|신청|[?]", text):
        return "thanks", text
    if kind == "fault_details" and re.search(LOCATION+"|"+PART+"|"+SYMPTOM+"|"+FACILITY, text) and not re.search(r"이용\s*시간|운영|일정|건의|점검|규정|외박",text):
        return "collect", pending["text"]+" / "+text
    if re.search(r"고장[이가]?\s*(아니|없)",text):
        return "", text
    if re.search(r"(수리|고장)",text) and re.search(r"신고\s*(방법|절차)|신청\s*(방법|절차)|어떻게\s*(신고|신청)",text):
        return "help", text
    if re.search(FAULT,text) and not re.search(r"건의|제안|이용\s*시간|규정",text):
        if re.search(r"고장|고쳐|고치|수리|누수|"+FACILITY+"|"+PART,text):
            return "collect", text
    return "", text


def details(text):
    missing = []
    if not (re.search(ROOM, text) or (re.search(BUILDING, text) and re.search(FLOOR, text))):
        missing.append("생활관 동과 층수 또는 호실")
    if not re.search(SYMPTOM, text) and not (re.search(PART, text) and re.search(r"고장|고쳐|고치|수리", text)):
        missing.append("고장 부위나 증상")
    repeated = bool(re.search(REPEAT, text))
    if missing:
        note = "반복 고장으로 담당자에게 이관할 수 있도록 " if repeated else "수리 요청을 준비하려면 "
        if len(missing)==2:
            question = "고장 위치와 증상을 알려 주세요. 예를 들어 ‘A동 3층 화장실 변기가 막혔어요’처럼 적어 주세요."
        else:
            question = missing[0]+"을 알려 주세요."
        return note+question, {"kind":"fault_details","text":text}
    action = "반복 고장으로 접수해 담당자 확인 목록에 이관할까요?" if repeated else "시설 수리 요청으로 접수할까요?"
    return f"신고 내용  |  {text}\n{action} (네 / 취소)", {"kind":"fault_confirm","text":text}


def opening(text, analysis):
    emotion = analysis["emotion"]
    if emotion == "중립":
        return ""
    if emotion == "감사":
        if re.search(r"고쳐|수리해|해결",text):
            return "시설 이용에 다시 불편한 점이 생기면 알려 주세요. 따뜻한 말씀 감사합니다."
        return "말씀해 주셔서 감사합니다. 이용 중 다시 불편한 점이 생기면 알려 주세요."
    item = re.search(FACILITY+"|"+PART,text)
    label = item.group() if item else "시설"
    subject = label + ("이" if (ord(label[-1])-0xAC00)%28 else "가")
    if re.search(REPEAT,text) and re.search(FAULT,text):
        reason = f"{subject} 또 고장 나서 "
    elif re.search(RID+"|수리.*(?:상태|진행|현황)",text,re.I):
        reason = "수리 상황을 기다리시느라 "
    elif re.search(r"누수|물이?\s*(계속\s*)?새",text):
        reason = "물이 새서 "
    elif re.search(FAULT,text):
        reason = f"{label} 이용에 문제가 생겨 "
    else:
        reason = ""
    word = {"불안":"걱정", "불편":"불편", "분노":"화", "슬픔":"속상"}[emotion]
    generated = analysis.get("empathy","").strip()
    if (word in generated and re.fullmatch(r"[가-힣 ,]{3,60}셨겠어요[.!]?",generated)
            and not re.search(r"접수|처리|완료|담당|이관|예약|보장|발송|등록|승인",generated)
            and not re.search(REPEAT,text)):
        return generated
    strength = analysis["intensity"]
    if strength=="낮음":
        return reason+{"불안":"마음이 쓰이셨겠어요.","불편":"불편하셨겠어요.","분노":"신경이 쓰이셨겠어요.","슬픔":"마음이 무거우셨겠어요."}[emotion]
    amount = "많이 " if strength=="높음" else ""
    response = {"불안":"걱정되셨겠어요.", "불편":"불편하셨겠어요.", "분노":"화가 나셨겠어요.", "슬픔":"속상하셨겠어요."}[emotion]
    if emotion=="분노" and strength=="높음":
        response="답답하고 화가 나셨겠어요. 불편을 드려 죄송합니다."
    answer = reason+amount+response
    if emotion=="불안" and re.search(RID+"|수리.*(?:상태|진행|현황)",text,re.I):
        answer+=" 확인된 수리 기록을 바탕으로 안내드릴게요."
    return answer
