"""모바일·PC 공용 웹 대화창. 웹 세션별로 보완 질문과 접수 확인을 유지한다."""
import argparse
import time
from hashlib import sha256
import asyncio
from contextlib import AsyncExitStack
from uuid import uuid4
from aiohttp import web
from config import ROOT, TODAY
from project import runtime

GRAPH = web.AppKey("graph", object)

def create_app(mode="demo"):
    app = web.Application(client_max_size=16384)
    sessions = {}

    async def setup(app):
        async with AsyncExitStack() as stack:
            app[GRAPH] = await stack.enter_async_context(runtime(mode))
            yield
    app.cleanup_ctx.append(setup)

    def get_session(request):
        now = time.monotonic()
        for key, state in list(sessions.items()):
            if now - state["last"] > 3600 and not state["lock"].locked():
                del sessions[key]
        sid = request.cookies.get("dorm_session")
        if sid not in sessions:
            sid = uuid4().hex
            sessions[sid] = {"pending":{}, "lock":asyncio.Lock(), "history":{}}
        sessions[sid]["last"] = now
        return sid, sessions[sid]

    async def index(request):
        sid, _ = get_session(request)
        response = web.FileResponse(ROOT/"index.html")
        response.set_cookie("dorm_session", sid, httponly=True, samesite="Strict")
        return response

    async def chat(request):
        try:
            payload = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="올바른 JSON 요청이 필요합니다.")
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest(text="요청 형식을 확인해 주세요.")
        msg = payload.get("message","")
        if not isinstance(msg,str) or not 0<len(msg.strip())<=1500:
            raise web.HTTPBadRequest(text="질문은 1~1500자로 입력해 주세요.")
        key=payload.get("request_id","")
        if not isinstance(key,str) or not 1<=len(key)<=80:
            raise web.HTTPBadRequest(text="요청 번호가 필요합니다.")
        sid, state = get_session(request)
        fingerprint = sha256(msg.strip().encode()).digest()
        async with state["lock"]:
            if key in state["history"] and state["history"][key][0] != fingerprint:
                raise web.HTTPConflict(text="다른 문의에는 새 요청 번호를 사용하세요.")
            if key not in state["history"]:
                out=await app[GRAPH].ainvoke({"message":msg.strip(),"pending":state["pending"],"request_id":sid+":"+key})
                state["pending"]=out["pending"]
                state["history"][key]=(fingerprint, {"reply":out["reply"],"events":out["events"]})
                if len(state["history"])>50:
                    del state["history"][next(iter(state["history"]))]
            response=web.json_response(state["history"][key][1])
        response.set_cookie("dorm_session",sid,httponly=True,samesite="Strict")
        return response

    async def info(request):
        return web.json_response({"mode":mode,"date":TODAY.isoformat()})
    app.router.add_get("/",index)
    app.router.add_get("/api/info",info)
    app.router.add_post("/api/chat",chat)
    return app

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=["demo","gemini"],default="demo")
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",default=8765,type=int)
    args=parser.parse_args()
    web.run_app(create_app(args.mode),host=args.host,port=args.port)


