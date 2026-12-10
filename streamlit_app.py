"""Streamlit Cloud용 화면 (Gemini). 검색·검증 로직은 app.py 재사용.
Secrets: GEMINI_API_KEY, APP_PASSCODE, (선택) GEMINI_MODEL
"""
import hmac, json, os, re
import streamlit as st


def secret(name, default=None):
    """Hugging Face Spaces는 환경변수, Streamlit Cloud는 st.secrets로 전달."""
    if os.environ.get(name): return os.environ[name]
    try: return st.secrets.get(name, default)
    except Exception: return default
from google import genai
from google.genai import errors, types
from app import Index, verify, NOTFOUND

st.set_page_config(page_title="업무 규정 문의", page_icon="⚡")
st.title("⚡ 업무 규정 문의 (시제품)")
st.caption("등록된 약관·지침 원문에서만 답하며, 인용이 원문과 일치하지 않으면 답하지 않습니다. 고객 개인정보는 입력하지 마세요.")

PASSCODE = secret("APP_PASSCODE")
if not PASSCODE:
    st.error("관리자: APP_PASSCODE(접속 암호)를 Secrets에 설정해 주세요.")
    st.stop()
pw = st.text_input("접속 암호", type="password")
if not hmac.compare_digest(pw.encode(), PASSCODE.encode()):
    st.stop()

# 답변 절차: 질문 이해(쟁점) → 해당 조항 판단 → 결론 → 처리 절차. 필드 순서대로 생성되므로 순서가 곧 사고 순서.
SYSTEM = """너는 한국전력공사 영업·요금 실무 선임이다. 후배 직원의 업무 질문에 사용자 메시지의 <조문>만 근거로 답한다.

답하는 순서:
1. 쟁점: 질문자가 처한 상황과 실제로 알고 싶은 것을 한 문장으로 정리한다.
2. 판단: <조문> 중 이 쟁점에 실제로 적용되는 조항만 고른다. 질문 상황에 해당하지 않는 경우·조항은 버린다. 모든 경우를 나열하지 않는다.
3. 결론: 질문에 대한 직접적인 답을 1~2문장으로 쓴다. "○○지침 제○조에 따라 ~합니다" 형태로, 무엇을 어떻게 하면 되는지 단정적으로 쓴다.
4. 처리절차: 실무자가 실제로 할 일을 순서대로 2~5단계, 각 한 문장으로 쓴다.
5. 확인사항: 질문만으로 상황이 특정되지 않아 결론이 달라질 수 있으면, 무엇을 확인하면 되는지와 그 경우의 차이를 한 문장씩 쓴다(최대 3개). 없으면 빈 배열.

규칙:
- <조문>에 없는 규정명, 조항 번호, 수치, 절차를 만들지 않는다. 기억이나 상식으로 보충하지 않는다.
- citations에는 결론과 절차의 근거가 된 조문만 넣는다. quote는 그 조문에서 글자 그대로 복사한 핵심 문구(한 문장 이내).
- "상황별고객응대매뉴얼"은 실무 사례 자료다. 비슷한 사례가 있으면 처리 방법을 참고하되, 법령·약관·지침 조문이 함께 있으면 그 조문을 결론의 근거로 우선 쓰고, 매뉴얼과 조문이 다르면 조문을 따른다. 매뉴얼 사례 앞의 [규정대조: …] 표시가 '일치'가 아니면 그 사례만으로 결론을 내리지 말고, 확인사항에 "해당 매뉴얼 사례의 근거 규정 원문 확인 필요"를 적는다.
- <조문>만으로 답할 수 없으면 found=false로 하고, 결론에 어떤 규정이 더 필요한지 한 줄로 쓴다.
- 조항을 언급할 때는 "영업업무처리지침 제66조"처럼 문서명과 함께 쓴다. 문장은 짧고 명료하게 쓴다."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["쟁점", "found", "결론", "처리절차", "확인사항", "citations"],
          "properties": {
              "쟁점": {"type": "string"},
              "found": {"type": "boolean"},
              "결론": {"type": "string"},
              "처리절차": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
              "확인사항": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
              "citations": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False, "required": ["id", "quote"],
                  "properties": {"id": {"type": "string"}, "quote": {"type": "string"}}}}}}


@st.cache_resource
def load():
    with open("corpus.json", encoding="utf-8") as f:
        idx = Index(json.load(f))
    client = genai.Client(api_key=secret("GEMINI_API_KEY"))
    if secret("GEMINI_MODEL"):
        return idx, client, [secret("GEMINI_MODEL")]
    # 이 키로 쓸 수 있는 flash 모델을 최신순으로. 혼잡(503)·한도(429)면 다음 모델로 넘어감
    names = [m.name.split("/")[-1] for m in client.models.list()
             if "generateContent" in (m.supported_actions or [])]
    ok = [n for n in names if "flash" in n and not any(
        x in n for x in ("image", "tts", "live", "audio", "exp", "preview"))]
    models = sorted([n for n in ok if "lite" not in n], reverse=True) + sorted([n for n in ok if "lite" in n], reverse=True)
    return idx, client, models or names[:1]


idx, client, MODELS = load()
with st.expander("등록된 규정"):
    st.write(", ".join(sorted({c["doc"] for c in idx.c})))
    st.caption("사용 모델(순서대로 시도): " + ", ".join(MODELS[:4]))


def generate(contents, config):
    for i, m in enumerate(MODELS[:4]):
        try:
            return client.models.generate_content(model=m, contents=contents, config=config)
        except (errors.ServerError, errors.ClientError) as e:
            if e.code not in (429, 500, 503) or i == min(len(MODELS), 4) - 1: raise


def ask(q):
    given = idx.search(q)
    if not given: return {"ok": False, "결론": NOTFOUND}
    ctx = "\n".join(f'<조문 id="C{i + 1}" 문서="{c["doc"]}" 조="{c["art"]}">\n{c["text"]}\n</조문>'
                    for i, c in enumerate(given))
    r = generate(f"{ctx}\n\n질문: {q}",
                 types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0,
                                             response_mime_type="application/json", response_json_schema=SCHEMA))
    res = json.loads(r.text)
    near = [f"{c['doc']} {c['art']}" for c in given[:5]]
    if not res["found"]: return {"ok": False, "결론": f"{NOTFOUND}\n\n({res['결론']})", "near": near}
    # 결론·절차·확인사항 전체를 대상으로 인용·조항 번호 검증
    body = "\n".join([res["결론"], *res["처리절차"], *res["확인사항"]])
    err = verify({"answer": body, "citations": res["citations"]}, given)
    if err: return {"ok": False, "결론": f"근거 검증에 실패해 답변을 보류했습니다: {err}\n\n소관부서에 문의해 주세요.", "near": near}
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    return {"ok": True, **res,
            "sources": [(byid[c["id"]]["doc"], byid[c["id"]]["art"], c["quote"]) for c in res["citations"]]}


# 질문마다 새로 답함 (대화 기록을 쓰지 않아 앞 대화가 섞이지 않음)
q = st.text_area("질문", placeholder="예) 신규공급 시 가공지역과 지중지역이 섞여 있으면 시설부담금은 어떤 기준으로 산정하나요?")
if st.button("질문하기", type="primary"):
    if not q.strip():
        st.warning("질문을 입력해 주세요.")
        st.stop()
    with st.spinner("규정 검토 중..."):
        try: res = ask(q.strip()[:1000])
        except Exception as e: res = {"ok": False, "결론": f"오류: {type(e).__name__} - {e}"}
    print(json.dumps({"q": q, **res}, ensure_ascii=False))  # Streamlit 로그에서 품질 점검용
    if not res["ok"]:
        st.warning(res["결론"])
        if res.get("near"): st.caption("참고로 검색된 조문: " + ", ".join(res["near"]))
        st.stop()
    st.caption(f"쟁점: {res['쟁점']}")
    st.success(f"**결론**  \n{res['결론']}")
    if res["처리절차"]:
        st.markdown("**처리 절차**\n\n" + "\n".join(f"{i}. {re.sub(r'^\s*\d+[.)]\s*', '', s)}" for i, s in enumerate(res["처리절차"], 1)))
    if res["확인사항"]:
        st.warning("**확인할 사항**\n\n" + "\n".join(f"- {s}" for s in res["확인사항"]))
    with st.expander(f"근거 조문 {len(res['sources'])}건 (원문 그대로 인용, 자동 검증 통과)"):
        for doc, art, quote in res["sources"]:
            st.info(f"**{doc} {art}**\n\n\"{quote}\"")
