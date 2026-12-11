"""배포 서버에서 실제 API로 대체 AI 연쇄를 점검해 로그에 남김. 환경변수 SELFTEST=1일 때만 실행.
Gemini를 끄고(한도 초과 상황 재현) 무료 대체 AI만으로 질문 2개에 답하게 함. Groq 분당 한도 때문에 질문 사이 65초 대기."""
import json, os, time
if os.environ.get("SELFTEST") == "1":
    import qa
    qa.client = None  # Gemini 한도 초과 상황 재현
    print("SELFTEST chain:", [f[3] for f in qa.FALLBACKS], flush=True)
    for i, q in enumerate(["태양광 3.2kW 요금상계거래 신청 방법", "4만kW 데이터센터 신규 접수 절차는?"]):
        if i: time.sleep(65)
        t = time.time()
        try:
            r = qa.ask(q, None)
            print("SELFTEST", json.dumps({"q": q, "ok": r["ok"], "model": qa.LAST.get("model"), "sec": round(time.time() - t, 1),
                                          "결론": r["결론"][:150], "sources": r.get("sources", [])[:2]}, ensure_ascii=False), flush=True)
        except Exception as e:
            print("SELFTEST", json.dumps({"q": q, "error": f"{type(e).__name__}: {e}"[:400]}, ensure_ascii=False), flush=True)
    print("SELFTEST done", flush=True)
