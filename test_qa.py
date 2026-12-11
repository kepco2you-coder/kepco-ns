"""오프라인 점검: 실제 corpus로 압축 크기·인용 검증·대체 연쇄·ask 전체 흐름. 실행: python test_qa.py
(API 호출 없음. 실제 호출 점검은 selftest.py)"""
import io, json, os, re, urllib.error, urllib.request
for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "FALLBACK_API_KEY", "OPENROUTER_API_KEY"): os.environ.pop(k, None)
os.environ["GROQ_API_KEY"] = "test"
import qa
from app import verify, bare

QS = ["배전선로 신규 신설 관련 기준은?", "태양광 3.2kW 요금상계거래 신청 방법",
      "4만kW 데이터센터 신규 접수 절차는?", "전기요금 체납 시 공급정지 절차", "임시전력 신청 시 필요 서류"]
try:
    import tiktoken; enc = tiktoken.get_encoding("o200k_base"); tok = lambda s: len(enc.encode(s))
except ImportError:
    tok = len  # 없으면 글자 수로 (보수적)

sysmsg = qa.SYSTEM + json.dumps(qa.SCHEMA, ensure_ascii=False)
for q in QS:
    given = qa.dedupe(qa.idx.search(q, 30))[:14]
    given = qa.dedupe(given + qa.refs_to_official([c for c in given if qa.rank(c["doc"]) == 4], qa.idx.c))[:20]
    small = qa.squeeze(given, q)
    n = tok(sysmsg) + tok(small) + 2000  # 입력 + 출력 상한
    print(f"{q} | 압축 조문 {small.count('<조문 ')}개 | 입력+출력 {n} 토큰")
    assert n < 8000, "Groq 무료 8천 TPM 초과"
    # 압축본에서 고른 문장을 인용해도 원문 전체 대조 검증을 통과해야 함
    cites = []
    for m in re.finditer(r'<조문 id="(C\d+)"[^>]*>\n(.*?)\n</조문>', small, re.S):
        line = max(m.group(2).split("\n"), key=len)
        if len(bare(line)) >= 6: cites.append({"id": m.group(1), "quote": line[:60]})
    assert cites and verify({"answer": "", "citations": cites}, given) is None, "압축본 인용이 검증 실패"

# 대체 연쇄: 413 → 429 → 성공, Groq에는 압축본이 가야 함
calls = []
def fake(req, timeout):
    body = json.loads(req.data); calls.append((body["model"], body["messages"][1]["content"]))
    if len(calls) < 3: raise urllib.error.HTTPError(req.full_url, 413 if len(calls) == 1 else 429, "x", {}, io.BytesIO(b"{}"))
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps({"a": 1})}}]}).encode())
urllib.request.urlopen = fake
assert qa.generate("FULL", "s", {"required": ["a"]}, small="SMALL") == {"a": 1}
assert [c[1] for c in calls] == ["SMALL"] * 3 and qa.LAST["model"] == calls[2][0]
qa.COOL.clear(); calls.clear(); qa.generate("FULL", "s", {"required": ["a"]}, small="SMALL", light=True)
assert calls[0][0] == "openai/gpt-oss-20b", "가벼운 일은 작은 모델부터"

# ask 전체 흐름 (모델 응답은 실제 원문 문장으로 흉내)
def fake_call(url, key, model, system, schema, contents):
    if system == qa.EXPAND:
        return {"의도": "주택용 3kW 고객이 태양광 3.2kW로 요금상계거래를 신청할 수 있는지와 절차", "업무분류": "요금상계거래",
                "검색문": ["요금상계거래 신청 자격", "신재생 발전설비 용량 계약전력 이내"], "검색어": ["요금상계"],
                "capacity_kw": 3.2, "신증설": False}
    if system == qa.PICK:
        PICKS.append(tok(contents) + tok(system))
        ks = re.findall(r"\[(K\d+)\] ([^:]+):", contents)
        return {"선택": [k for k, w in ks if "매뉴얼" not in w][:5] + ["K999", "엉터리"]}  # 잘못된 id는 무시돼야 함
    m = re.search(r'<조문 id="(C\d+)" 위치="([^"]*)">\n(.*?)\n</조문>', contents, re.S)
    assert "매뉴얼" not in m.group(2), "압축본 맨 앞이 매뉴얼 (공식 규정이 먼저여야 함)"
    line = max(m.group(3).split("\n"), key=len)[:60]
    return {"쟁점": "x", "found": True, "결론": "x", "설명": "x", "처리절차": [], "확인사항": [],
            "citations": [{"id": m.group(1), "quote": line}]}
PICKS = []
qa.call_openai = fake_call; qa.COOL.clear()
r = qa.ask("태양광 3.2kW 요금상계거래 신청 방법", None)
assert "결론" in r, r
print("선별 요청 크기(토큰):", PICKS); assert PICKS and PICKS[0] + 300 < 8000, "선별 요청이 Groq 한도 초과"
print("ask 결과:", "ok" if r["ok"] else r["결론"][:80])

# 웹 검색 답변 (규정·매뉴얼에 근거 없을 때): Groq compound 응답 흉내
qa.client = None
ANS = {"쟁점": "x", "결론": "판례상 가능합니다.", "설명": "대법원 판례에 따릅니다.", "처리절차": ["1단계"], "확인사항": [],
       "출처": [{"제목": "가짜", "url": "https://fake.example/x"}]}
def web_fake(tools):
    def f(req, timeout):
        body = json.loads(req.data); assert "response_format" not in body
        if "gpt-oss" in body["model"]: assert body["tools"] == [{"type": "browser_search"}], body
        else: assert body["model"].startswith("groq/compound"), body["model"]
        msg = {"content": "```json\n" + json.dumps(ANS, ensure_ascii=False) + "\n```", "executed_tools": tools}
        return io.BytesIO(json.dumps({"choices": [{"message": msg}]}).encode())
    return f
EXP = {"의도": "x"}
urllib.request.urlopen = web_fake([{"type": "search", "search_results": {"results": [{"title": "대법원 2019다1234", "url": "https://law.example/1"}]}}])
r = qa.no_rule("전주 이설 비용 부담 판례?", EXP, None, ["영업업무처리지침 제80조"])
assert r["ok"] and r["web"] == [("대법원 2019다1234", "https://law.example/1")] and r["sources"] == [], r
assert "(웹 검색)" in r["model"]
# 검색 기록에 없는 주소(모델이 지어낸 출처)는 인정 안 함 → 기존 안내로
urllib.request.urlopen = web_fake([])
r = qa.no_rule("x", EXP, None, [], "규정 없음")
assert not r["ok"] and qa.NOTFOUND in r["결론"], r
# 검색 기록 텍스트에 나온 주소는 인정
urllib.request.urlopen = web_fake([{"type": "search", "output": "결과: https://fake.example/x 본문"}])
r = qa.no_rule("x", EXP, None, [])
assert r["ok"] and r["web"] == [("가짜", "https://fake.example/x")], r
print("웹 검색 답변 OK")
# 막힌 모델 건너뛰기: Groq가 알려준 대기시간·단종(404)·일일 한도
import time as _t
qa.COOL.clear(); now = _t.time()
qa.cool("a", 429, 'Please try again in 3m1.008s'); assert 180 < qa.COOL["a"] - now < 183
qa.cool("b", 404); assert not qa.ready("b")
qa.cool("c", 429, "tokens per day (TPD)"); assert qa.COOL["c"] - now > 3000
qa.cool("d", 413); assert qa.ready("d")
qa.COOL.clear(); qa.COOL["openai/gpt-oss-120b"] = now + 999
urllib.request.urlopen = web_fake([{"type": "search", "search_results": {"results": [{"title": "t", "url": "https://u"}]}}])
seen = []
_orig = urllib.request.urlopen
def spy(req, timeout): seen.append(json.loads(req.data)["model"]); return _orig(req, timeout)
urllib.request.urlopen = spy
qa.web_answer("x", EXP, None); assert seen == ["openai/gpt-oss-20b"], seen  # 쉬는 모델은 안 부름
qa.T.clear(); qa.T["start"] = now - 100
r = qa.no_rule("x", EXP, None, []); assert not r["ok"] and len(seen) == 1, "시간 초과 시 웹 검색 생략"
# 분당 한도로 모두 막혔으면 짧게 기다렸다 한 번 재시도
qa.COOL.clear(); n = []
def busy(url, key, model, system, schema, contents):
    n.append(model)
    if len(n) <= len(qa.FALLBACKS):
        raise urllib.error.HTTPError(url, 429, "x", {}, io.BytesIO(b"Please try again in 1.5s"))
    return {"a": 1}
qa.call_openai = busy; t0 = _t.time()
assert qa.generate("x", "s", {"required": ["a"]}) == {"a": 1} and 1.5 < _t.time() - t0 < 5, n
print("대기·시간제한 OK")
print("ALL OK")
