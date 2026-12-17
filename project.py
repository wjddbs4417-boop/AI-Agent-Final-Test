"""LangGraph 상담 그래프와 문서·시스템 워커. CLI와 웹에서 같은 런타임 사용."""
import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import date, timedelta
import json
import os
import re
import sys
from typing import Literal, TypedDict
from uuid import uuid4

from langchain.agents import create_agent
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from pydantic import BaseModel
from config import MODEL, ROOT, TODAY
from counseling import decision, emotion_cue, tone, level, opening, repair_turn, details, RID
from rag_tools import search_policy
from priority import direct_priority, priority_reply

class Analysis(BaseModel):
    intent: Literal["policy","repair","suggest","possible","unknown"]
    emotion: Literal["중립","불편","불안","감사","분노","슬픔"]
    empathy: str = ""
    evidence: str = ""
    topic: str = ""
    priority: Literal["none","safety","legal"] = "none"
    priority_evidence: str = ""

class State(TypedDict, total=False):
    message: str
    request_id: str
    pending: dict
    analysis: dict
    reply: str
    route: str
    facts: list
    events: list

TOPICS = {"세탁":"세탁실","독서":"독서실","정숙":"정숙 시간","소음":"정숙 시간",
          "외박":"외박 신청","방문":"방문객 출입","면회":"방문객 출입"}

# 시설 증설 요청과 추가 비용·추가 점검 등 정보 문의를 구분한다.
ADDITION = re.compile(
    r"(?:추가|증설|증대|확충)(?:를|을)?(?:해주|해줘|해달|해줄|할수있|하면좋|했으면|부탁|요청|바랍|원해|필요|해도될)"
    r"|(?:더|추가로)(?:놓아|놔|두어|둬|설치|배치|늘려|마련|비치)(?:해)?(?:주|줘)"
    r"|(?:세탁기|건조기|의자|책상|정수기|전자레인지)(?:를|을)?(?:한대|두대)?(?:추가|증설)[.!?]*$"
)


def normalized_topic(message):
    return re.sub(r"새탁(?=기|실)", "세탁", re.sub(r"\s+", "", message))


def classify(message):
    compact = normalized_topic(message)
    topic = next((value for key,value in TOPICS.items() if key in compact), "")
    if decision(message)=="no":
        intent = "unknown"
    elif re.search(r"(건의|제안|의견).*(방법|어떻게|절차|할수있|가능|되나요)",compact):
        intent, topic = "policy", "건의 접수"
    elif re.search(r"건의(?:사항)?(?:를|을)?(?:하고싶어요|할게요|접수해줘|접수해주세요|합니다|드려요)$", compact.rstrip(".!")) and len(compact) < 15:
        intent = "suggest"
    elif re.search(r"(건의|제안|의견).*(접수해|등록해|남길게|남깁|합니다|하고싶|전달해|할게)|건의[:：]",compact):
        intent = "suggest"
    elif re.search(r"수리|고장|R-?\d+",message,re.I):
        intent = "repair"
    elif ADDITION.search(compact) or re.search(r"건의|제안|늘려|늘리면|설치해|바꿔|있으면좋|해주시면|개선",compact):
        intent = "possible"
    else:
        intent = "policy" if topic else "unknown"
    emotion,evidence=tone(message)
    return Analysis(intent=intent,topic=topic,emotion=emotion,evidence=evidence)

def requested_day(text):
    match = re.search(r"(?<!\d)(\d{4}-\d{1,2}-\d{1,2})(?!\d)",text)
    if match:
        return date(*map(int, match[1].split("-")))
    md = re.search(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일",text)
    if md:
        return date(int(md[1] or TODAY.year),int(md[2]),int(md[3]))
    for i, weekday in enumerate("월화수목금토일"):
        if weekday+"요일" in text:
            delta = i - TODAY.weekday()
            if "다음 주" in text or "다음주" in text:
                delta += 7
            elif delta < 0 and "이번" not in text:
                delta += 7
            return TODAY + timedelta(days=delta)
    return TODAY + timedelta(days=2 if "모레" in text else 1 if "내일" in text else 0)

@asynccontextmanager
async def runtime(mode="demo"):
    model = None
    analyzer = None
    if mode == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        model = ChatGoogleGenerativeAI(model=MODEL, temperature=0)
        analyzer = model.with_structured_output(Analysis)
    params = StdioTransport(command=sys.executable,args=[str(ROOT/"mcp_server.py")],
                                  env={**os.environ,"PYTHONIOENCODING":"utf-8"})
    async with Client(params,init_timeout=40,timeout=30) as session:

        async def call(name, **arguments):
            result = await session.call_tool(name,arguments)
            if result.is_error:
                raise RuntimeError("시설 시스템 조회에 실패했습니다.")
            return json.loads(result.content[0].text)

        async def analyze(s, local=False):
            text = s["message"]
            pending = s.get("pending",{})
            def escalate(kind, source):
                return {"analysis":{"priority":kind},"route":"priority","pending":{},
                        "events":["analyze:"+source,"priority:"+kind]}
            direct = direct_priority(text)
            if direct=="safety" or (direct=="legal" and (not analyzer or local)):
                return escalate(direct, "rule")
            a = classify(text)
            addition = a.intent == "possible" and ADDITION.search(normalized_topic(text))
            if analyzer and not local:
                prompt = (
                    "생활관 상담이다. 우선 학생 본인 또는 주변 사람의 자해·자살 신호와 간접적인 죽음 의사를 safety, "
                    "구체적인 분쟁의 법적 책임·배상·소송 문의는 legal, 그 외는 none으로 분류한다. 둘 다 있으면 safety다. "
                    "교육 일정이나 단순 인용, 명백한 부정만으로 이관하지 않는다. priority_evidence에는 해당 원문 구절을 그대로 쓴다. "
                    "감정 단서 evidence도 직접 인용한다. 짜증이나 화는 분노, 속상함은 슬픔이다. empathy는 원문 상황과 감정을 반영해 셨겠어요로 끝나는 짧은 공감 한 문장이다. 개인 정보, 처리 결과, 약속을 넣지 말고 중립과 우선 이관은 빈칸으로 둔다.  suggest는 명시적 접수 요청, possible은 개선 희망, repair는 수리 조회, "
                    "policy는 규칙·일정 질문이다. topic은 한국어 시설명 또는 규칙 검색어다. 입력: "+text)
                try:
                    result = await asyncio.wait_for(analyzer.ainvoke(prompt), timeout=25)
                    if isinstance(result, Analysis):
                        a = result
                    else:
                        raise ValueError("분석 결과 누락")
                except Exception:
                    # 모델 장애 시 명시적 위험 신호 판별과 로컬 조회 경로는 유지한다.
                    return await analyze(s, local=True)
                if a.priority != "none" and a.priority_evidence.strip() and a.priority_evidence.strip() in text:
                    return escalate(a.priority,"gemini")
                if a.intent == "suggest" and classify(text).intent != "suggest":
                    a.intent = "possible"
                if not a.evidence or a.evidence not in text:
                    a.emotion = "중립"
            if direct=="legal":
                return escalate("legal", "rule")
            if addition:
                a.intent = "possible"
            explicit, cue, negated = emotion_cue(text)
            if negated:
                a.emotion, a.evidence, a.empathy = "중립", "", ""
            if explicit != "중립":
                a.emotion, a.evidence = explicit, cue
            choice=decision(text)
            if choice=="no":
                line="이전 요청을 취소했습니다." if pending else "새 요청을 접수하지 않았습니다."
                return {"route":"done","pending":{},"reply":line,"events":["cancel"]}
            action, body = repair_turn(text, pending, a.emotion)
            if action=="no_fault":
                return {"route":"done","pending":{},"reply":"고장 신고를 접수하지 않았습니다.","events":["no_fault"]}
            if pending.get("kind")=="confirm" and choice=="yes":
                a.intent = "suggest"
                text = pending["text"]
            elif pending.get("kind") in {"confirm","fault_confirm"} and not choice and not action and a.intent=="unknown":
                return {"route":"done","pending":pending,"reply":"아직 저장하지 않았습니다. 접수하려면 ‘네’, 취소하려면 ‘취소’라고 입력해 주세요.","events":["confirm_again"]}
            elif a.intent=="suggest" and re.search(r"하지\s*(?:말|마|않)",text):
                a.intent="possible"
            elif addition and action=="thanks":
                a.intent="possible"
            elif action in {"collect","submit","thanks","help"}:
                data = a.model_dump()
                data.update(action=action,intensity=level(text,a.emotion))
                return {"message":body,"analysis":data,"pending":{},"route":"research",
                        "events":["analyze:rule_fallback" if local else "analyze:"+mode]}
            else:
                if action=="lookup":
                    a.intent="repair"
                if pending.get("kind")=="repair" and re.fullmatch(r"R-?\d+",text,re.I):
                    text = pending["text"]+" "+text
                    a = classify(text)
                if pending.get("kind")=="content" and a.intent=="unknown":
                    a.intent="possible"
                if pending.get("kind")=="date" and re.fullmatch(
                    r"\d{4}-\d{1,2}-\d{1,2}|오늘|내일|모레|\d{1,2}월\s*\d{1,2}일", text
                ):
                    a.intent = "policy"
                    a.topic = pending["facility"]
            return {"message":text,"analysis":dict(a.model_dump(),intensity=level(text,a.emotion)),"route":"research","pending":{},
                    "events":["analyze:rule_fallback" if local else "analyze:"+mode]}

        async def priority(s):
            kind = s["analysis"]["priority"]
            try:
                result = await call("priority_handoff", category=kind, content=s["message"], request_id=s["request_id"])
                ticket = result["ticket"]
            except Exception:
                # 기록 실패 시 이관 완료를 표시하지 않고 즉시 도움을 받을 경로를 안내한다.
                return {"reply":priority_reply(kind),"events":[*s["events"],"priority_handoff_failed"]}
            return {"reply":priority_reply(kind,ticket),"events":[*s["events"],"system_worker.priority_handoff"]}

        async def read_worker(role,question,fn,description):
            # 근거는 모델의 재서술이 아닌 실제 도구 결과를 보존한다.
            if not model:
                return await fn()
            observed = []
            @tool(description=description)
            async def read_source() -> str:
                """배정된 질문의 자료를 확인한다."""
                result = await fn()
                observed.append(result)
                return json.dumps(result,ensure_ascii=False)
            agent = create_agent(model,tools=[read_source],system_prompt=role+"입니다. 배정된 자료를 반드시 도구로 확인하고 근거를 보고하세요.")
            try:
                await asyncio.wait_for(agent.ainvoke(
                    {"messages":[{"role":"user","content":question}]},
                    config={"recursion_limit":10}
                ), timeout=30)
            except Exception:
                # 읽기 전용 도구 결과는 모델 응답이 중단돼도 재사용 가능하다.
                return observed[-1] if observed else await fn()
            if not observed:
                observed.append(await fn())
            return observed[-1]

        async def research(s):
            a=s["analysis"]; msg=s["message"]; intent=a["intent"]
            facts=[]; events=list(s["events"]); pending={}; route="answer"
            async def policy(q):
                async def lookup(): return search_policy(q)
                events.append("policy_worker.search_policy")
                if "analyze:rule_fallback" in events: return await lookup()
                return await read_worker("문서 담당",q,lookup,"배정된 주제의 생활 수칙과 출처를 검색한다.")
            async def system(name,**args):
                events.append("system_worker."+name)
                if "analyze:rule_fallback" in events: return await call(name,**args)
                return await read_worker("시스템 조회 담당",msg,lambda:call(name,**args),"배정된 시설 또는 접수 건의 기록을 조회한다.")
            action = a.get("action")
            if action=="collect":
                question, pending = details(msg)
                facts.append(question)
            elif action=="submit":
                route="fault"
            elif action=="thanks":
                pass
            elif action=="help":
                facts.append("새 고장 신고는 위치와 고장 증상을 적어 주세요. 기존 신고 조회는 접수 번호를 입력해 주세요.")
            elif intent=="possible":
                facts.append("이 의견을 생활 개선 건의로 접수할까요?")
                pending={"kind":"confirm","text":msg}
            elif intent=="suggest":
                content=re.sub(r"(건의|제안|의견)(사항)?|접수|등록|전달|해\s*주세요|해줘|합니다|할게요|하고\s*싶어요|[:：.!?\s]","",msg)
                if len(content)<2 or re.fullmatch(
                    r"(?:건의|제안|의견)(?:사항)?(?:를|을)?(?:하고싶어요|할게요|접수해줘|접수해주세요|합니다|드려요|남길게요|남깁니다)[.!?]*",
                    re.sub(r"\s+", "", msg)
                ):
                    facts.append("담당자에게 전달할 건의 내용을 적어 주세요.")
                    pending={"kind":"content"}
                else:
                    route="suggest"
            elif intent=="repair":
                match=re.search(RID,msg,re.I)
                if not match:
                    facts.append("수리 현황을 확인할 접수 번호를 알려 주세요. 예: R-101")
                    pending={"kind":"repair","text":msg}
                elif match[0].upper().startswith("FIX-"):
                    result=await system("get_fault",ticket=match[0].upper())
                    facts.append(result["status"])
                else:
                    match=re.search(r"R-?(\d+)",msg,re.I)
                    r=await system("get_repair",repair_id="R-"+match[1])
                    if "error" in r: facts.append(r["error"])
                    else:
                        facts.extend([await policy("수리 지연 이관"),f"{r['id']} {r['item']}의 상태는 {r['status']}이며 처리 예정일은 {r['due']}입니다."])
                        if r["status"]!="완료" and r["due"]<TODAY.isoformat():
                            route="handoff"
            elif intent=="policy":
                topic=classify(msg).topic or a["topic"] or msg
                facts.append(await policy(topic))
                facility=next((v for v in ("세탁실","독서실") if v in topic or v in msg),None)
                if facility:
                    try: day=requested_day(msg).isoformat()
                    except ValueError:
                        pending = {"kind":"date","facility":facility}
                        facts.append("날짜를 YYYY-MM-DD 형식으로 다시 알려 주세요.")
                    else:
                        r=await system("get_schedule",facility=facility,day=day)
                        if "error" in r:
                            facts.append(r["error"])
                            return {"facts":facts,"pending":{},"route":"answer","events":events}
                        times=", ".join(e["start"]+"~"+e["end"]+" "+e["reason"] for e in r["events"])
                        facts.append(f"{day} {facility} 점검: "+(times+" (해당 시간 이용 제한)." if times else "등록된 점검 없음."))
            else:
                facts.append("확인할 시설이나 생활 규칙을 알려 주세요. 외박, 정숙 시간, 시설 점검, 수리 현황, 건의 접수를 안내합니다.")
            return {"facts":facts,"pending":pending,"route":route,"events":events}

        async def register(s):
            if s["route"]=="fault":
                result = await call("submit_fault",content=s["message"],request_id=s["request_id"])
                if "error" in result:
                    line=result["error"]
                else:
                    line=f"수리 요청을 접수했습니다. 접수 번호는 {result['ticket']}입니다."
                    if result["repeated"]:
                        line+=" 반복 고장으로 담당자 확인 목록에 이관했습니다."
                return {"facts":[line],"events":[*s["events"],"system_worker.submit_fault"]}
            if s["route"]=="suggest":
                result=await call("submit_suggestion",content=s["message"],request_id=s["request_id"])
                line=result.get("error") or f"건의를 접수했습니다. 접수 번호는 {result['ticket']}입니다. 담당자가 근무 시간에 검토합니다."
            else:
                rid="R-"+re.search(r"R-?(\d+)",s["message"],re.I)[1]
                result=await call("handoff_repair",repair_id=rid)
                line=result.get("error") or f"처리 예정일이 지나 담당자 확인 목록에 등록했습니다. 이관 번호는 {result['ticket']}입니다."
            return {"facts":[*s["facts"],line],"events":[*s["events"],s["route"]]}
        async def write(s):
            prefix=opening(s["message"],s["analysis"])
            return {"reply":"\n".join(filter(None,[prefix,*s["facts"]])),"events":[*s["events"],"write"]}
        graph=StateGraph(State)
        for name,fn in [("analyze",analyze),("priority",priority),("research",research),("register",register),("write",write)]:
            graph.add_node(name,fn)
        graph.add_edge(START,"analyze")
        graph.add_conditional_edges("analyze",lambda s:s["route"],{"done":END,"priority":"priority","research":"research"})
        graph.add_conditional_edges("research",lambda s:s["route"],{"fault":"register","handoff":"register","suggest":"register","answer":"write"})
        graph.add_edge("priority",END)
        graph.add_edge("register","write"); graph.add_edge("write",END)
        yield graph.compile()

async def cli(args):
    if args.message is not None:
        async with runtime(args.mode) as graph:
            out = await graph.ainvoke({"message": args.message, "request_id": uuid4().hex})
            print(out["reply"])
            print(" → ".join(out["events"]))
        return

    print(f"생활관 상담실 [{args.mode}]  |  질문이나 건의사항을 입력하세요. 끝내려면 '종료'를 입력하세요.")
    pending = {}
    graph = None
    async with AsyncExitStack() as stack:
        while True:
            try:
                message = (await asyncio.to_thread(input, "\n학생 > ")).strip()
            except EOFError:
                break
            if message.casefold() in {"종료", "끝", "exit", "quit", "q"}:
                break
            if not message:
                continue
            try:
                if graph is None:
                    await stack.aclose()
                    print("상담 시스템에 연결하고 있습니다.", flush=True)
                    graph = await stack.enter_async_context(runtime(args.mode))
                out = await graph.ainvoke({
                    "message": message, "pending": pending, "request_id": uuid4().hex
                })
            except Exception as exc:
                graph = None
                pending = {}
                if direct_priority(message)=="safety":
                    print(priority_reply("safety"))
                    continue
                print(f"처리 결과를 확인할 수 없습니다 ({type(exc).__name__}). 접수 여부를 확인한 뒤 다시 시도해 주세요.")
                continue
            pending = out.get("pending", {})
            emotion = out.get("analysis", {}).get("emotion")
            if out.get("analysis", {}).get("priority") == "safety":
                print("[안전 신호 감지] 담당자 우선 이관" if "system_worker.priority_handoff" in out["events"] else "[안전 신호 감지] 이관 기록 저장 실패")
            elif emotion:
                strength = out["analysis"].get("intensity")
                print(f"[감정 분석] {emotion}" + (f" · 강도 {strength}" if strength and emotion!="중립" else ""))
            print("상담실 >", out["reply"])
            print("[실행 경로]", " → ".join(out["events"]))
    print("상담을 종료했습니다.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--message", help="질문 한 건만 처리하고 종료합니다. 생략하면 대화를 시작합니다.")
    parser.add_argument("--mode", choices=["demo", "gemini"], default="demo")
    try:
        asyncio.run(cli(parser.parse_args()))
    except KeyboardInterrupt:
        print("\n상담을 종료했습니다.")
