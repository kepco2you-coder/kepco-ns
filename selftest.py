"""배포 서버에서 실제 API로 대체 AI 연쇄를 점검해 로그에 남김. 환경변수 SELFTEST=1일 때만 실행.
Gemini를 끄고(한도 초과 상황 재현) 무료 대체 AI만으로 질문 2개에 답하게 함. Groq 분당 한도 때문에 질문 사이 65초 대기."""
import json, os, time
if os.environ.get("SELFTEST") == "1":
    import qa
    qa.client = None  # Gemini 한도 초과 상황 재현
    print("SELFTEST chain:", [f[3] for f in qa.FALLBACKS], flush=True)
    for i, q in enumerate(["집에 태양광 달았는데 한전에 뭐 신청해야됨?", "기존 8MW 쓰는 공장이 3MW 증설하면 계통영향평가 대상인지, 사전 공급요청은 언제까지 해야 하는지?"]):
        if i: time.sleep(65)
        t = time.time()
        try:
            r = qa.ask(q, None)
            print("SELFTEST", json.dumps({"q": q, "ok": r["ok"], "model": qa.LAST.get("model"), "sec": round(time.time() - t, 1),
                                          "결론": r["결론"][:150], "sources": r.get("sources", [])[:2]}, ensure_ascii=False), flush=True)
        except Exception as e:
            print("SELFTEST", json.dumps({"q": q, "error": f"{type(e).__name__}: {e}"[:400]}, ensure_ascii=False), flush=True)
    print("SELFTEST done", flush=True)
