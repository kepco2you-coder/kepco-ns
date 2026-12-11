"""업무 규정 문의 (대화형, Gemini). 검색·검증 로직은 app.py 재사용.
환경변수(또는 Streamlit Secrets): GEMINI_API_KEY, APP_PASSCODE, (선택) GEMINI_MODEL
(선택) FALLBACK_API_KEY[, FALLBACK_BASE_URL, FALLBACK_MODEL]: Gemini 한도 초과 시 쓰는 OpenAI 호환 무료 AI (기본 Groq)
"""
import hmac, json, os, re, time, urllib.error, urllib.request
import streamlit as st
from google import genai
from google.genai import errors, types
from app import Index, verify, dedupe, gate_chunks, kw_of, rank, refs_to_official, NOTFOUND


def secret(name, default=None):
    """Render·HF는 환경변수, Streamlit Cloud는 st.secrets로 전달."""
    if os.environ.get(name): return os.environ[name]
    try: return st.secrets.get(name, default)
    except Exception: return default


def md(s):  # 마크다운에서 '~'가 취소선으로 바뀌는 문제 방지 (예: 10.12.~10.23.)
    return str(s).replace("~", "\\~")


st.set_page_config(page_title="업무 규정 문의", page_icon="⚡")
st.title("⚡ 업무 규정 문의 (시제품)")
st.caption("법령·약관·세칙·지침·상황별 매뉴얼 원문에서만 답하며, 모든 답에 근거 위치를 표시합니다. "
           "인용이 원문과 다르면 답하지 않습니다. 고객 개인정보는 입력하지 마세요.")

PASSCODE = secret("APP_PASSCODE")
if not PASSCODE:
    st.error("관리자: APP_PASSCODE(접속 암호)를 설정해 주세요.")
    st.stop()
pw = st.text_input("접속 암호", type="password")
if not hmac.compare_digest(pw.encode(), PASSCODE.encode()):
    st.stop()

SYSTEM = """너는 한국전력공사 영업·요금·수요관리 업무를 20년 넘게 해 온 선임 전문가다. 신입 직원이 업무 처리 방법을 물으면, 사용자 메시지의 <조문>만 근거로 차근차근 설명해 준다.

생각하는 순서:
1. 쟁점: 질문자의 상황(고객 유형·계약종별, 계약전력/용량, 공급방식·지역, 신규/증설/변경 등)과 실제로 알고 싶은 것을 한 문장으로 정리한다. 단어가 일치하는지보다 상황이 무엇인지 본다.
2. 선결 요건: 결론보다 먼저 따져야 할 전제가 있으면 그것부터 판단한다. 특히 계약전력 10MW(10,000kW) 이상 신규 또는 증설(10MW 미만에서 증설로 10MW 이상이 되는 경우 포함)은 전력계통영향평가 대상 여부를 가장 먼저 판단한다. 대상은 "규모 조건(분산에너지 활성화 특별법 시행령 제25조, 10MW 이상)"과 "지역 조건(같은 법 제23조, 기후에너지환경부장관이 지정·고시한 대상 지역)"을 모두 충족할 때이며, 제외 사유(법 제23조 제1항 각 호)도 확인한다. 10MW 이상이라는 이유만으로 대상이라고 단정하지 않는다. 그다음 기본공급약관시행세칙 제4조에 따른 검토결과 통보서·제외 확인서 제출을 다룬다. 대량 사용자의 사전 공급요청 시기(전기사업법 시행령 제5조의5)도 함께 확인한다.
3. 종합 판단: 관련 조문들의 관계를 엮어서 판단한다. 위계는 법령 > 약관 > 세칙 > 지침 > 상황별 매뉴얼이다. 같은 내용이 약관과 세칙·지침에 겹치면 상위 규정을 근거로 하고 하위 규정은 세부 절차로 덧붙인다. 질문 상황에 해당하지 않는 조문은 버린다.
4. 결론: 질문에 대한 직접적인 답을 1~2문장으로 단정적으로 쓴다.
5. 설명: 신입 직원이 이해하도록 "왜 그렇게 처리하는지"를 2~4문장으로 쓴다. 조문 간 관계와 판단 이유를 쓴다.
6. 처리절차: 실무 순서대로 2~6단계. 각 단계 끝에 괄호로 근거 위치를 붙인다. 예: "(근거: 기본공급약관 제23조의2)"
7. 확인사항: 상황에 따라 결론이 달라지는 지점과 무엇을 확인해야 하는지 (최대 3개, 없으면 빈 배열).

규칙:
- <조문>에 없는 규정명·조항 번호·수치·절차를 만들지 않는다. 기억이나 상식으로 보충하지 않는다. 이전 대화 내용은 맥락 파악용일 뿐 근거로 쓰지 않는다.
- citations에는 결론·설명·절차에 쓴 근거 조문을 모두 넣는다. quote는 그 조문에서 글자 그대로 복사한 핵심 문구(한 문장 이내).
- 조항을 언급할 때는 문서명과 함께 쓴다(예: "영업업무처리지침 제66조", "상황별 고객응대 매뉴얼 사례 64-1").
- "상황별고객응대매뉴얼"은 근거가 아니라 "실무에서 이렇게 처리한다"는 가이드다. 처리 순서·응대 방법을 참고하는 데만 쓰고, 결론·설명·절차의 근거와 citations는 반드시 법령·약관·세칙·지침 조문에서 가져온다. 매뉴얼 사례를 근거 조항처럼 쓰지 않는다. 공식 조문으로 뒷받침되지 않는 내용은 확인사항에 "공식 규정 근거 확인 필요"로 적는다.
- <조문>만으로 답할 수 없으면 found=false로 하고, 결론에 어떤 규정이 더 필요한지 한 줄로 쓴다.
- 문장은 짧고 명료하게, 존댓말로 쓴다."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["쟁점", "found", "결론", "설명", "처리절차", "확인사항", "citations"],
          "properties": {
              "쟁점": {"type": "string"}, "found": {"type": "boolean"},
              "결론": {"type": "string"}, "설명": {"type": "string"},
              "처리절차": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
              "확인사항": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
              "citations": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False, "required": ["id", "quote"],
                  "properties": {"id": {"type": "string"}, "quote": {"type": "string"}}}}}}

EXPAND = """너는 한전 영업·요금 업무 검색 도우미다. 직원 질문을 규정 검색어로 바꾼다.
- 일상 표현을 업무 용어로 바꾼다(예: 전기 새로 넣기→신규 전기사용신청, 태양광 상계→요금상계거래, 전기 끊기→전기사용계약 해지·공급정지).
- 관련 법령·약관·세칙·지침의 조항 제목에 나올 법한 용어를 5~10개 낸다.
- capacity_kw: 신청 후 최종 계약전력을 kW로 환산한 값(없으면 0). 증설이면 기존 계약전력 + 증설량의 합계다(예: 8MW 사용 중 3MW 증설 → 11000). 1MW=1,000kW, 1만kW=10,000kW.
- 신규·증설 건이면 신증설=true."""
EXP_SCHEMA = {"type": "object", "additionalProperties": False,
              "required": ["업무분류", "검색어", "capacity_kw", "신증설"],
              "properties": {"업무분류": {"type": "string"},
                             "검색어": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                             "capacity_kw": {"type": "number"}, "신증설": {"type": "boolean"}}}


@st.cache_resource
def load():
    with open("corpus.json", encoding="utf-8") as f:
        idx = Index(json.load(f))
    if not secret("GEMINI_API_KEY"): return idx, None, []
    client = genai.Client(api_key=secret("GEMINI_API_KEY"))
    # 이 키로 쓸 수 있는 flash 모델을 최신순으로. 혼잡(503)·한도(429)면 다음 모델로 (한도는 모델별)
    names = [m.name.split("/")[-1] for m in client.models.list()
             if "generateContent" in (m.supported_actions or [])]
    ok = [n for n in names if "flash" in n and not any(
        x in n for x in ("image", "tts", "live", "audio", "exp"))]
    # 정식 → lite → preview 순 (preview도 모델별 한도가 따로라 마지막 예비로)
    tier = lambda n: ("preview" in n, "lite" in n)
    models = sorted(sorted(ok, reverse=True), key=tier)
    pin = secret("GEMINI_MODEL")  # 지정해도 고정하지 않고 맨 앞에만 둠
    if pin: models = [pin] + [m for m in models if m != pin]
    return idx, client, models or names[:1]


idx, client, MODELS = load()
# 검색어 풀기처럼 가벼운 일은 빠른 lite 모델 먼저 (없으면 일반 모델)
LITE = [m for m in MODELS if "lite" in m] + [m for m in MODELS if "lite" not in m]


# Gemini 한도가 다 차면 쓰는 무료 대체 AI (OpenAI 호환 API, 기본: Groq)
FB_KEY = secret("FALLBACK_API_KEY")
FB_URL = secret("FALLBACK_BASE_URL", "https://api.groq.com/openai/v1")
FB_MODEL = secret("FALLBACK_MODEL", "openai/gpt-oss-120b")


def fallback(contents, system, schema):
    body = {"model": FB_MODEL, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": f"{system}\n\n반드시 다음 JSON 스키마에 맞는 JSON 객체 하나만 출력:\n"
                                                       f"{json.dumps(schema, ensure_ascii=False)}"},
                         {"role": "user", "content": contents}]}
    req = urllib.request.Request(FB_URL.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {FB_KEY}", "Content-Type": "application/json",
                                  "User-Agent": "ns-rules/1.0"})  # 기본 Python-urllib UA는 Cloudflare가 403 차단
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(json.load(r)["choices"][0]["message"]["content"])
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"대체 AI {e.code}: {e.read().decode(errors='replace')[:300]}") from None


def generate(contents, system, schema, models=None):
    models = (models or MODELS)[:4] if client else []
    cfg = types.GenerateContentConfig(system_instruction=system, temperature=0,
                                      response_mime_type="application/json", response_json_schema=schema)
    for i, m in enumerate(models):
        try:
            return json.loads(client.models.generate_content(model=m, contents=contents, config=cfg).text)
        except (errors.ServerError, errors.ClientError) as e:
            if e.code not in (429, 500, 503): raise
            if i == len(models) - 1 and not FB_KEY: raise
    if not FB_KEY: raise RuntimeError("GEMINI_API_KEY 또는 FALLBACK_API_KEY가 필요합니다")
    return fallback(contents, system, schema)


def where(c):  # 근거 위치를 사람이 읽기 좋게
    d = c["doc"].replace("상황별고객응대매뉴얼_", "상황별 고객응대 매뉴얼(").replace("_", " ")
    if c["doc"].startswith("상황별"): return f"{d}) {c['art'].replace('사례', '사례 ')}"
    return f"{d} {c['art']}"


def ask(q, prev):
    # 1) 질문을 업무 용어·검색어로 풀기 (이어지는 질문이면 앞 질문도 함께)
    base = f"{prev['q']}\n{q}" if prev else q
    exp = generate(base, EXPAND, EXP_SCHEMA, LITE)
    kw = max(exp.get("capacity_kw") or 0, kw_of(base))
    # 2) 검색 → 선결 조항(10MW 이상) 우선 → 목차·중복 제거
    found = idx.search(" ".join([base, exp["업무분류"], *exp["검색어"]]), 30)
    big = kw >= 10000  # 분산에너지법 시행령 제25조: 10MW(10,000kW) 이상, 증설로 10MW 이상이 되는 경우 포함
    given = dedupe((gate_chunks(idx.c) if big else []) + found)[:14]
    # 매뉴얼 사례가 근거로 적어 둔 공식 조문(예: 기본공급약관 제89조) 원문을 함께 제공
    given = dedupe(given + refs_to_official([c for c in given if rank(c["doc"]) == 4], idx.c))[:20]
    if not given: return {"ok": False, "결론": NOTFOUND}
    ctx = "\n".join(f'<조문 id="C{i + 1}" 위치="{where(c)}">\n{c["text"]}\n</조문>' for i, c in enumerate(given))
    note = (f"\n\n[선결 확인] 질문의 용량이 약 {kw:,.0f}kW로 10MW 이상입니다. 전력계통영향평가 대상 여부부터 판단하세요."
            if big else "")
    hist = f"\n\n[이전 대화 — 맥락 참고용, 근거 아님]\n질문: {prev['q']}\n결론: {prev.get('결론', '')}" if prev else ""
    res = generate(f"{ctx}{hist}{note}\n\n질문: {q}", SYSTEM, SCHEMA)
    near = [where(c) for c in given[:6]]
    if not res["found"]: return {"ok": False, "결론": f"{NOTFOUND}\n\n({res['결론']})", "near": near}
    # 3) 결론·설명·절차·확인사항 전체를 원문과 대조
    body = "\n".join([res["결론"], res["설명"], *res["처리절차"], *res["확인사항"]])
    err = verify({"answer": body, "citations": res["citations"]}, given)
    if err: return {"ok": False, "결론": f"근거 검증에 실패해 답변을 보류했습니다: {err}\n\n소관부서에 문의해 주세요.", "near": near}
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    srcs = sorted({(where(byid[c["id"]]), rank(byid[c["id"]]["doc"]), c["quote"]) for c in res["citations"]},
                  key=lambda x: x[1])
    official = [(w, qu) for w, r, qu in srcs if r < 4]          # 근거: 법령·약관·세칙·지침만
    guides = sorted({where(c) for c in given if rank(c["doc"]) == 4})[:5]  # 매뉴얼은 참고용
    if not official:
        return {"ok": False, "near": guides,
                "결론": "공식 규정(법령·약관·세칙·지침) 근거를 확인하지 못해 답변을 보류했습니다. "
                        "아래 매뉴얼 사례는 참고용이며 근거가 아닙니다. 소관부서에 문의해 주세요."}
    return {"ok": True, **res, "big": big, "sources": official, "guides": guides}


def show(res):
    if not res["ok"]:
        st.warning(md(res["결론"]))
        if res.get("near"): st.caption("참고로 검색된 위치: " + md(", ".join(res["near"])))
        return
    if res.get("big"): st.info("**선결 요건 적용**: 10MW 이상 신·증설 → 전력계통영향평가 대상 여부부터 검토")
    st.caption(md(f"쟁점: {res['쟁점']}"))
    st.success(md(f"**결론**  \n{res['결론']}"))
    st.markdown(md(f"**설명**  \n{res['설명']}"))
    if res["처리절차"]:
        st.markdown("**처리 절차**\n\n" + "\n".join(
            f"{i}. {md(re.sub(r'^\s*(\d+\s*단계\s*[:.]?|\d+[.)])\s*', '', s))}" for i, s in enumerate(res["처리절차"], 1)))
    if res["확인사항"]:
        st.warning("**확인할 사항**\n\n" + "\n".join(
            f"- {md(re.sub(r'^\s*(\d+\s*단계\s*[:.]?|\d+[.)])\s*', '', s))}" for s in res["확인사항"]))
    st.markdown("**근거 위치** (법령·약관·세칙·지침 원문 그대로 인용, 자동 검증 통과)")
    for w, quote in res["sources"]:
        st.markdown(md(f"- **{w}** — \"{quote}\""))
    if res.get("guides"):
        st.caption("참고한 실무 가이드(근거 아님): " + md(", ".join(res["guides"])))
    if res.get("sec"): st.caption(f"응답 시간 {res['sec']}초")


with st.sidebar:
    st.markdown("**등록된 규정**")
    st.caption(md(", ".join(sorted({c["doc"] for c in idx.c}))))
    st.caption("사용 모델(순서대로 시도): " + ", ".join(MODELS[:4] + ([FB_MODEL] if FB_KEY else [])))
    if st.button("대화 새로 시작"):
        st.session_state.chat = []

st.session_state.setdefault("chat", [])
for m in st.session_state.chat:
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.markdown(md(m["q"]))
        else:
            show(m["res"])

if q := st.chat_input("업무 질문을 입력하세요 (예: 4만kW 데이터센터 신규 접수 절차는?)"):
    q = q.strip()[:1000]
    prev = next(({"q": m["q"], **m.get("res", {})} for m in reversed(st.session_state.chat) if m["role"] == "user"), None)
    if prev:  # 직전 답의 결론도 맥락으로
        last = st.session_state.chat[-1].get("res", {})
        prev["결론"] = last.get("결론", "")
    st.session_state.chat.append({"role": "user", "q": q})
    with st.chat_message("user"): st.markdown(md(q))
    with st.chat_message("assistant"):
        t0 = time.time()
        with st.spinner("규정 검토 중..."):
            try: res = ask(q, prev)
            except Exception as e: res = {"ok": False, "결론": f"오류: {type(e).__name__} - {e}"}
        res["sec"] = round(time.time() - t0, 1)
        print(json.dumps({"q": q, **res}, ensure_ascii=False))  # 서버 로그에서 품질 점검용
        show(res)
    st.session_state.chat.append({"role": "assistant", "res": res})
