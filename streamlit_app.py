"""Streamlit Cloud용 화면 (Gemini). 검색·검증 로직은 app.py 재사용.
Secrets: GEMINI_API_KEY, APP_PASSCODE, (선택) GEMINI_MODEL
"""
import hmac, json
import streamlit as st
from google import genai
from google.genai import errors, types
from app import Index, verify, SYSTEM, SCHEMA, NOTFOUND

st.set_page_config(page_title="업무 규정 문의", page_icon="⚡")
st.title("⚡ 업무 규정 문의 (시제품)")
st.caption("등록된 약관·지침 원문에서만 답하며, 인용이 원문과 일치하지 않으면 답하지 않습니다. 고객 개인정보는 입력하지 마세요.")

pw = st.text_input("접속 암호", type="password")
if not hmac.compare_digest(pw.encode(), st.secrets["APP_PASSCODE"].encode()):
    st.stop()


@st.cache_resource
def load():
    with open("corpus.json", encoding="utf-8") as f:
        idx = Index(json.load(f))
    client = genai.Client(api_key=st.secrets["GEMINI_API_KEY"])
    if st.secrets.get("GEMINI_MODEL"):
        return idx, client, [st.secrets["GEMINI_MODEL"]]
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
    if not given: return {"ok": False, "answer": NOTFOUND}
    ctx = "\n".join(f'<조문 id="C{i + 1}" 문서="{c["doc"]}" 조="{c["art"]}">\n{c["text"]}\n</조문>'
                    for i, c in enumerate(given))
    r = generate(f"{ctx}\n\n질문: {q}",
                 types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0,
                                             response_mime_type="application/json", response_json_schema=SCHEMA))
    near = [f"{c['doc']} {c['art']}" for c in given[:5]]
    res = json.loads(r.text)
    if not res["found"]: return {"ok": False, "answer": f"{NOTFOUND}\n\n({res['answer']})", "near": near}
    err = verify(res, given)
    if err: return {"ok": False, "answer": f"근거 검증에 실패해 답변을 보류했습니다: {err}\n\n소관부서에 문의해 주세요.", "near": near}
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    return {"ok": True, "answer": res["answer"],
            "sources": [(byid[c["id"]]["doc"], byid[c["id"]]["art"], c["quote"]) for c in res["citations"]]}


# 질문마다 새로 답함 (대화 기록을 쓰지 않아 앞 대화가 섞이지 않음)
q = st.text_area("질문", placeholder="예) 신규공급 시 가공지역과 지중지역이 섞여 있으면 시설부담금은 어떤 기준으로 산정하나요?")
if st.button("질문하기", type="primary"):
    if not q.strip():
        st.warning("질문을 입력해 주세요.")
        st.stop()
    with st.spinner("규정 검토 중..."):
        try: res = ask(q.strip()[:1000])
        except Exception as e: res = {"ok": False, "answer": f"오류: {type(e).__name__} - {e}"}
    print(json.dumps({"q": q, **res}, ensure_ascii=False))  # Streamlit 로그에서 품질 점검용
    (st.success if res["ok"] else st.warning)(res["answer"])
    for doc, art, quote in res.get("sources", []):
        st.info(f"**{doc} {art}**\n\n\"{quote}\"")
    if res.get("near"): st.caption("참고로 검색된 조문: " + ", ".join(res["near"]))
