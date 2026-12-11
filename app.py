"""한전 규정·약관 근거 업무문의 Q&A (근거 검증형)

  1) docs/ 폴더에 규정 원문(.hwp .hwpx .pdf .txt) 넣기
  2) uv run --no-project --with pypdf --with pywin32 app.py ingest   -> corpus.json 생성 (HWP는 한글 설치된 PC에서)
  3) uv run --no-project --with anthropic app.py serve               -> http://localhost:8000
     환경변수: ANTHROPIC_API_KEY, QA_PASSCODE(접속 암호), PORT(기본 8000)
  uv run --no-project app.py selftest                                -> API 없이 분할·검색·검증 점검
"""
import hmac, json, math, os, re, sys, time
from collections import Counter
from difflib import SequenceMatcher
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent
DOCS, CORPUS, LOG = ROOT / "docs", ROOT / "corpus.json", ROOT / "qa_log.jsonl"
MODEL = "claude-opus-5-5"
ART_HEAD = re.compile(r"(?m)^[ \t]*(제\s*\d+\s*조(?:\s*의\s*\d+)?)")
CASE_HEAD = re.compile(r"(?m)^[ \t]*\S.{2,80}?\s(\d{1,3}-\d{1,3})[ \t]*(?:\[질문\d*\])?[ \t]*$")
ART_INLINE = re.compile(r"제\s*\d+\s*조(?:\s*의\s*\d+)?")
MAX_CHUNK = 6000
NOTFOUND = "등록된 규정에서 근거를 찾지 못했습니다. 소관부서에 문의해 주세요."


def norm(s): return re.sub(r"\s+", " ", s).strip()
def key(s): return re.sub(r"\s+", "", s)
def bare(s): return re.sub(r"[^0-9A-Za-z가-힣]", "", s)


# ---------- 수집 ----------
def read_text(p):
    ext = p.suffix.lower()
    if ext in (".txt", ".md"):
        b = p.read_bytes()
        try: return b.decode("utf-8")
        except UnicodeDecodeError: return b.decode("cp949", errors="replace")
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join(pg.extract_text() or "" for pg in PdfReader(p).pages)
    if ext in (".hwp", ".hwpx"):
        import win32com.client as w
        hwp = w.Dispatch("HWPFrame.HwpObject")
        hwp.XHwpWindows.Item(0).Visible = True  # 보안 확인창이 뜨면 눌러야 함
        try:
            assert hwp.Open(str(p), "", "forceopen:true"), "열기 실패"
            return hwp.GetTextFile("TEXT", "")
        finally:
            hwp.Quit()
    return None


def split(doc, text):
    """조(條) 단위로 자르고, 너무 긴 조는 같은 조 번호로 나눔. 조가 없으면 문단 묶음."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    ms = list(ART_HEAD.finditer(text))
    cases = list(CASE_HEAD.finditer(text)) if "[질문" in text else []
    if cases:  # 상황별 매뉴얼: 사례 번호(예: 83-1) 단위
        parts = [(f"사례{m.group(1)}", text[m.start(): n.start() if n else len(text)])
                 for m, n in zip(cases, cases[1:] + [None])]
    elif ms:
        parts = [(key(m.group(1)), text[m.start(): n.start() if n else len(text)])
                 for m, n in zip(ms, ms[1:] + [None])]
    else:
        parts = [(f"본문{i + 1}", t) for i, t in enumerate(re.split(r"\n\s*\n", text))]
    out = []
    for art, body in parts:
        body = norm(body)
        for i in range(0, len(body), MAX_CHUNK):
            if body[i:i + MAX_CHUNK].strip():
                out.append({"doc": doc, "art": art, "text": body[i:i + MAX_CHUNK]})
    return out


def ingest():
    chunks = []
    for p in sorted(DOCS.glob("*")):
        t = read_text(p)
        if t is None: continue
        c = split(p.stem, t)
        print(f"{p.name}: {len(c)}개 조문, {len(t):,}자" + ("  ← 글자 거의 없음(스캔본?)" if len(t) < 500 else ""))
        chunks += c
    CORPUS.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    print(f"→ {CORPUS} ({len(chunks)}개)")


# ---------- 검색 (글자 2-gram BM25: 띄어쓰기 차이에 강함) ----------
def grams(s):
    s = key(s.lower())
    return [s[i:i + 2] for i in range(len(s) - 1)]


class Index:
    def __init__(self, chunks):
        self.c = chunks
        self.tf = [Counter(grams(c["doc"] + c["art"] + c["text"])) for c in chunks]
        self.ln = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.ln) / max(len(self.ln), 1)
        df, n = Counter(g for t in self.tf for g in t), len(chunks)
        self.idf = {g: math.log(1 + (n - d + .5) / (d + .5)) for g, d in df.items()}

    def search(self, q, k=10):  # ponytail: 전수 스캔. 조문 수만 개 넘으면 역색인으로
        qg, k1, b, sc = set(grams(q)), 1.5, .75, []
        for i, t in enumerate(self.tf):
            s = sum(self.idf[g] * t[g] * (k1 + 1) / (t[g] + k1 * (1 - b + b * self.ln[i] / self.avg))
                    for g in qg if g in t)
            if s: sc.append((s, i))
        return [self.c[i] for _, i in sorted(sc, reverse=True)[:k]]


# ---------- 근거 정리: 목차 제거, 중복 제거, 선결 조항 ----------
def rank(doc):  # 규정 위계: 법령 > 약관 > 세칙 > 지침 > 매뉴얼
    if doc.startswith("상황별"): return 4
    if "지침" in doc: return 3
    if "세칙" in doc: return 2
    if "약관" in doc: return 1
    return 0


def is_toc(c):  # "제8조 (전기사용신청) ······ 7" 같은 목차 줄
    return bool(re.search(r"[·.]{6,}", c["text"])) and len(c["text"]) < 300


def dedupe(chunks, th=0.6):
    """거의 같은 내용(약관을 세칙·지침이 그대로 옮긴 경우 등)은 상위 규정 하나만 남김."""
    out, sigs = [], []
    for c in chunks:
        if is_toc(c): continue
        s = set(grams(c["text"][:600]))
        dup = next((i for i, t in enumerate(sigs) if s and len(s & t) / len(s | t) > th), None)
        if dup is None:
            out.append(c); sigs.append(s)
        elif rank(c["doc"]) < rank(out[dup]["doc"]):
            out[dup], sigs[dup] = c, s
    return out


GATE_10MW = [("분산에너지활성화특별법시행령", "제25조"), ("분산에너지활성화특별법", "제23조"),
             ("분산에너지활성화특별법", "제24조"), ("기본공급약관시행세칙", "제4조"),
             ("기본공급약관", "제8조"), ("전기사업법시행령", "제5조의5")]


def gate_chunks(chunks):
    """10MW 이상 신·증설의 선결 요건(전력계통영향평가·대량 사전요청) 조문."""
    out = []
    for d, a in GATE_10MW:
        out += [c for c in chunks if c["doc"].split("_")[0] == d and c["art"] == a and not is_toc(c)
                and (d != "기본공급약관시행세칙" or "계통영향" in c["text"])
                and (d != "전기사업법시행령" or "대량" in c["text"])]
    return out


REF = re.compile(r"(기본공급약관\s*시행세칙|기본공급약관|보완공급약관|선택공급약관|영업업무처리지침|요금업무처리지침|"
                 r"수요관리업무처리지침|전기사업법\s*시행령|전기사업법\s*시행규칙|전기사업법|"
                 r"분산에너지\s*활성화\s*특별법\s*시행령|분산에너지\s*활성화\s*특별법)[』」\s]*(제\s*\d+\s*조(?:\s*의\s*\d+)?)")


def refs_to_official(manual_chunks, corpus, limit=6):
    """매뉴얼 사례가 '규정 근거'로 적어 둔 조항(예: 기본공급약관 제89조)의 공식 조문 원문을 찾아옴."""
    out, seen = [], set()
    for m in manual_chunks:
        for d, a in REF.findall(m["text"]):
            k = (key(d), key(a))
            if k in seen: continue
            seen.add(k)
            out += [c for c in corpus if key(c["doc"].split("_")[0]) == k[0] and c["art"] == k[1] and not is_toc(c)][:2]
            if len(out) >= limit: return out[:limit]
    return out


def kw_of(text):
    """질문 속 용량을 kW로. '4만kW', '15MW', '12,000킬로와트' 등. 가장 큰 값."""
    best = 0
    for n, man, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*(만)?\s*(MW|㎿|메가와트|kW|KW|kw|㎾|킬로와트)", text):
        v = float(n.replace(",", "")) * (10000 if man else 1)
        best = max(best, v * 1000 if unit in ("MW", "㎿", "메가와트") else v)
    return best


# ---------- 답변 + 근거 검증 ----------
SYSTEM = """너는 한국전력공사 직원의 업무처리 문의에 답한다. 사용자 메시지의 <조문>만 근거로 쓴다.
규칙:
1. <조문>에 없는 규정명, 조항 번호, 수치, 절차를 절대 만들지 않는다. 일반 상식이나 기억으로 보충하지 않는다.
2. 답변의 모든 근거는 citations에 남긴다. id는 조문 id, quote는 그 조문에서 글자 그대로 복사한 핵심 문구(한 문장 이내).
3. <조문>만으로 답할 수 없으면 found=false로 하고, answer에 어떤 규정이 더 필요해 보이는지 한 줄로 쓴다.
4. 여러 규정이 겹치거나 우선순위가 문제면 조문에 적힌 우선 적용 기준을 근거로 설명한다. 조문에 우선순위가 없으면 없다고 말한다.
5. answer는 실무 처리 방법 중심으로, 단계가 있으면 번호를 붙여 간결하게 쓴다. 조항을 언급할 때는 "기본공급약관 제00조"처럼 문서명과 함께 쓴다."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["found", "answer", "citations"],
          "properties": {"found": {"type": "boolean"}, "answer": {"type": "string"},
                         "citations": {"type": "array", "items": {
                             "type": "object", "additionalProperties": False, "required": ["id", "quote"],
                             "properties": {"id": {"type": "string"}, "quote": {"type": "string"}}}}}}


def locate(quote, text, th=0.9):
    """quote와 90% 이상 같은 원문 구간을 찾아 원문 그대로 돌려줌. 없으면 None.
    모델이 괄호 속 몇 글자를 빠뜨리는 식의 베끼기 실수만 허용 (구간이 인용보다 25% 넘게 길면 거부)."""
    qb = bare(quote)
    pos = [i for i, ch in enumerate(text) if bare(ch)]
    tb = "".join(text[i] for i in pos)
    if len(qb) < 6: return None
    a = SequenceMatcher(None, qb, tb, autojunk=False).find_longest_match(0, len(qb), 0, len(tb))
    if a.size < 6: return None
    off = max(0, a.b - a.a - len(qb) // 4)  # 가장 긴 일치 구간 주변만 비교
    win = tb[off:a.b + (len(qb) - a.a) + len(qb) // 4]
    blocks = [b for b in SequenceMatcher(None, qb, win, autojunk=False).get_matching_blocks() if b.size >= 4]
    if not blocks: return None
    s, e = off + blocks[0].b, off + blocks[-1].b + blocks[-1].size
    if sum(b.size for b in blocks) >= th * len(qb) and e - s <= 1.25 * len(qb):
        return text[pos[s]:pos[e - 1] + 1]
    return None


def verify(res, given):
    """인용이 실제 조문에 있는지, 답변에 나온 조항 번호가 인용 근거 안에 있는지 대조. 문제 없으면 None."""
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    if not res["citations"]: return "근거 인용 없음"
    cited = []
    for c in res["citations"]:
        ch = byid.get(c["id"])
        if not ch: return f"존재하지 않는 근거 {c['id']}"
        # 기호(※, **, 따옴표 등) 차이는 무시하고 글자·숫자만 대조. "A ... B"처럼 생략한 인용은 조각마다 같은 조문에 있어야 함
        parts = [bare(p) for p in re.split(r"\.{3,}|…|\n", c["quote"]) if len(bare(p)) >= 6]
        if not parts: return f"인용문이 너무 짧음 ({ch['doc']} {ch['art']})"
        has = lambda g: all(p in bare(g["text"]) for p in parts)
        if not has(ch) or rank(ch["doc"]) == 4:
            # 출처가 틀렸거나 매뉴얼(가이드)을 인용한 경우: 같은 문장이 있는 실제 위치로 고침(상위 규정 우선)
            order = sorted(range(len(given)), key=lambda i: (rank(given[i]["doc"]), given[i] is not ch))
            hits = [i for i in order if has(given[i])]
            if hits:
                c["id"], ch = f"C{hits[0] + 1}", given[hits[0]]
            else:  # 몇 글자 빠뜨린 인용: 원문과 90% 이상 일치하면 그 자리의 원문 그대로로 바꿈 (지어낸 인용은 여전히 차단)
                fix = next(((i, s) for i in order if (s := locate(c["quote"], given[i]["text"]))), None)
                if not fix: return f"인용문이 원문과 다름 ({ch['doc']} {ch['art']}): \"{c['quote'][:80]}\""
                c["id"], c["quote"], ch = f"C{fix[0] + 1}", fix[1], given[fix[0]]
        cited.append(ch)
    # 답에 나온 조항은 이번에 제공한 근거 조문(given) 안에 실제로 있어야 함 → 지어낸 조항 차단
    for a in ART_INLINE.findall(res["answer"]):
        k = key(a)
        if not any(k == ch["art"] or k in key(ch["text"]) for ch in given):
            return f"제공된 근거에 없는 조항 언급: {a}"
    return None


def ask(q, idx, client):
    given = idx.search(q)
    if not given: return {"ok": False, "answer": NOTFOUND, "sources": []}
    ctx = "\n".join(f'<조문 id="C{i + 1}" 문서="{c["doc"]}" 조="{c["art"]}">\n{c["text"]}\n</조문>'
                    for i, c in enumerate(given))
    r = client.beta.messages.create(
        model=MODEL, max_tokens=16000, system=SYSTEM,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"{ctx}\n\n질문: {q}"}])
    near = [f"{c['doc']} {c['art']}" for c in given[:5]]
    if r.stop_reason != "end_turn":
        return {"ok": False, "answer": f"답변 생성 실패({r.stop_reason}). 다시 시도해 주세요.", "near": near}
    res = json.loads(next(b.text for b in r.content if b.type == "text"))
    if not res["found"]:
        return {"ok": False, "answer": f"{NOTFOUND}\n({res['answer']})", "near": near}
    err = verify(res, given)
    if err:
        return {"ok": False, "answer": f"근거 검증에 실패해 답변을 보류했습니다: {err}\n소관부서에 문의해 주세요.", "near": near}
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    return {"ok": True, "answer": res["answer"],
            "sources": [{"doc": byid[c["id"]]["doc"], "art": byid[c["id"]]["art"], "quote": c["quote"]}
                        for c in res["citations"]]}


# ---------- 웹 ----------
PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>업무 규정 문의</title>
<style>body{font-family:'맑은 고딕',sans-serif;max-width:760px;margin:24px auto;padding:0 16px;line-height:1.6}
textarea,input{width:100%;box-sizing:border-box;font:inherit;padding:8px}textarea{height:110px}
button{margin-top:8px;padding:10px 20px;font:inherit}#a{white-space:pre-wrap;margin-top:16px}
.src{background:#f3f5f9;border-left:4px solid #1f3864;padding:8px 12px;margin:6px 0;font-size:.92em}
.warn{color:#a00}small{color:#666}</style></head><body>
<h2>업무 규정 문의</h2><small>등록된 법령·약관·규정 원문에서만 답하며, 근거가 확인되지 않으면 답하지 않습니다. 고객 개인정보는 입력하지 마세요.</small>
<p><input id="pw" type="password" placeholder="접속 암호"></p>
<textarea id="q" placeholder="예) 신규공급 시 가공지역과 지중지역이 섞여 있으면 시설부담금은 어떤 기준으로 산정하나요?"></textarea>
<button id="b">질문</button><div id="a"></div><div id="s"></div>
<script>
const pw=document.getElementById('pw');pw.value=localStorage.pw||'';
document.getElementById('b').onclick=async()=>{localStorage.pw=pw.value;
 const a=document.getElementById('a'),s=document.getElementById('s');a.className='';a.textContent='규정 검토 중...';s.textContent='';
 const r=await fetch('/ask',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pw:pw.value,q:document.getElementById('q').value})});
 const d=await r.json();a.textContent=d.answer;if(!d.ok)a.className='warn';
 for(const x of d.sources||[]){const e=document.createElement('div');e.className='src';e.textContent=`[${x.doc} ${x.art}] "${x.quote}"`;s.append(e)}
 if(d.near&&d.near.length){const e=document.createElement('small');e.textContent='참고로 검색된 조문: '+d.near.join(', ');s.append(e)}};
</script></body></html>"""


def serve():
    import anthropic
    pw = os.environ.get("QA_PASSCODE")
    if not pw: sys.exit("QA_PASSCODE 환경변수(접속 암호)를 먼저 설정하세요.")
    idx, client = Index(json.loads(CORPUS.read_text(encoding="utf-8"))), anthropic.Anthropic()

    class H(BaseHTTPRequestHandler):
        def send(self, code, obj):
            body = obj.encode() if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8" if isinstance(obj, str) else "application/json")
            self.end_headers(); self.wfile.write(body)

        def do_GET(self): self.send(200, PAGE)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            if self.path != "/ask" or n > 8000: return self.send(400, {"ok": False, "answer": "잘못된 요청"})
            try: d = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except ValueError: return self.send(400, {"ok": False, "answer": "잘못된 요청"})
            if not hmac.compare_digest(str(d.get("pw", "")).encode(), pw.encode()):
                return self.send(401, {"ok": False, "answer": "접속 암호가 틀렸습니다."})
            q = str(d.get("q", "")).strip()[:1000]
            if not q: return self.send(400, {"ok": False, "answer": "질문을 입력하세요."})
            try: res = ask(q, idx, client)
            except Exception as e: res = {"ok": False, "answer": f"오류: {type(e).__name__}. 잠시 후 다시 시도해 주세요."}; print(repr(e))
            with LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%F %T"), "q": q, **res}, ensure_ascii=False) + "\n")
            self.send(200, res)

    port = int(os.environ.get("PORT", 8000))
    print(f"조문 {len(idx.c)}개 로드, http://localhost:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


def selftest():  # 가상의 테스트 문구(실제 규정 아님)로 분할·검색·검증만 점검
    t = "테스트규정\n제1조(목적) 이 규정은 시험용이다.\n제2조(부담금) 가공지역은 A방식으로 산정한다.\n제2조의2(혼재) 혼재 시 지중 기준을 우선 적용한다.\n"
    c = split("테스트규정", t)
    assert [x["art"] for x in c] == ["제1조", "제2조", "제2조의2"], c
    idx = Index(c)
    assert idx.search("지중 혼재 우선")[0]["art"] == "제2조의2"
    g = idx.search("부담금 혼재")
    i = next(n for n, x in enumerate(g) if x["art"] == "제2조의2") + 1
    ok = {"found": True, "answer": "테스트규정 제2조의2에 따라 지중 기준 우선", "citations": [{"id": f"C{i}", "quote": "지중 기준을 우선 적용한다"}]}
    assert verify(ok, g) is None
    assert verify({**ok, "citations": [{"id": f"C{i}", "quote": "가공 기준을 우선 적용한다"}]}, g)  # 지어낸 인용
    assert verify({**ok, "answer": "제9조에 따라 처리"}, g)                                     # 없는 조항
    assert verify({**ok, "citations": [{"id": "C99", "quote": "지중 기준을 우선 적용한다"}]}, g)  # 없는 근거
    print("selftest ok")


if __name__ == "__main__":
    {"ingest": ingest, "serve": serve, "selftest": selftest}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
