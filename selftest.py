"""배포 서버에서 실제 API로 대체 AI 연쇄를 점검해 로그에 남김. 환경변수 SELFTEST=1일 때만 실행.
Gemini를 끄고(한도 초과 상황 재현) 무료 대체 AI만으로 질문 2개에 답하게 함. Groq 분당 한도 때문에 질문 사이 65초 대기."""
import json, os, time
if os.environ.get("SELFTEST") == "1":
    import qa
    # 웹 검색 답변(규정·매뉴얼에 근거 없을 때): Gemini+Google 검색, 그다음 Groq compound만으로
    try:  # 이 Groq 키로 쓸 수 있는 모델 목록
        import urllib.request
        req = urllib.request.Request(qa.GROQ + "/models", headers={"Authorization": f"Bearer {qa._gk}", "User-Agent": "ns-rules/1.0"})
        print("SELFTEST groq models", sorted(m["id"] for m in json.load(urllib.request.urlopen(req, timeout=30))["data"]), flush=True)
    except Exception as e:
        print("SELFTEST groq models error", f"{type(e).__name__}: {e}"[:200], flush=True)
    WQ ="고객 소유 토지에 한전 전주가 무단 설치돼 있다며 철거와 토지 사용료를 요구하는데 판례상 어떻게 되나?"
    for label in ("gemini", "groq"):
        if label == "groq": qa.client = None
        t = time.time()
        try:
            out, web = qa.web_answer(WQ, {"의도": WQ}, None)
            print("SELFTEST web", json.dumps({"via": label, "model": qa.LAST.get("model"), "sec": round(time.time() - t, 1),
                                              "결론": out["결론"][:200], "web": web[:3]}, ensure_ascii=False), flush=True)
        except Exception as e:
            print("SELFTEST web", json.dumps({"via": label, "error": f"{type(e).__name__}: {e}"[:400]}, ensure_ascii=False), flush=True)
        time.sleep(20)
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
