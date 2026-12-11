"""업무 규정 문의 (대화형 화면). 질의응답 엔진은 qa.py, 환경변수 설명도 qa.py 참고. 접속 암호: APP_PASSCODE
"""
import hmac, json, os, re, time
import streamlit as st


def secret(name, default=None):
    """Render·HF는 환경변수, Streamlit Cloud는 st.secrets로 전달."""
    if os.environ.get(name): return os.environ[name]
    try: return st.secrets.get(name, default)
    except Exception: return default


def md(s):  # 마크다운에서 '~'가 취소선으로 바뀌는 문제 방지 (예: 10.12.~10.23.)
    return str(s).replace("~", "\\~")


st.set_page_config(page_title="업무 규정 문의", page_icon="⚡")
st.title("⚡ 업무 규정 문의 (시제품)")
st.caption("법령·약관·세칙·지침 원문을 근거로 답하고, 인용 문구는 원문과 자동 대조해 근거 위치를 표시합니다. "
           "공식 근거가 없으면 상황별 매뉴얼 실무 사례로 안내하고 확인할 관련 규정을 알려 드립니다. "
           "규정·매뉴얼 모두에 없으면 외부 검색으로 판례·법리 해석을 찾아 답하며, 그 경우 답변에 따로 표시합니다. "
           "고객 개인정보는 입력하지 마세요.")

PASSCODE = secret("APP_PASSCODE")
if not PASSCODE:
    st.error("관리자: APP_PASSCODE(접속 암호)를 설정해 주세요.")
    st.stop()
pw = st.text_input("접속 암호", type="password")
if not hmac.compare_digest(pw.encode(), PASSCODE.encode()):
    st.stop()

from qa import ask, idx, MODELS, FALLBACKS, WEB_NOTE


def show(res):
    if not res["ok"]:
        st.warning(md(res["결론"]))
        if res.get("near"): st.caption("참고로 검색된 위치: " + md(", ".join(res["near"])))
        return
    if res.get("web"): st.error("**지침·규정 근거 없음 — 판례·법리 해석 기반 답변**  \n" + WEB_NOTE)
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
    if res.get("web"):
        st.markdown("**참고한 외부 자료** (판례·해석례·법령, 원문 직접 확인 필요)")
        for t, u in res["web"]:
            st.markdown(f"- [{md(t).replace('[', '(').replace(']', ')')}]({u})")
        if res.get("near"): st.caption("참고로 검색된 내부 규정 위치: " + md(", ".join(res["near"])))
    elif res["sources"]:
        st.markdown("**근거 위치** (법령·약관·세칙·지침 원문 그대로 인용, 자동 검증 통과)")
        for w, quote in res["sources"]:
            st.markdown(md(f"- **{w}** — \"{quote}\""))
    else:
        st.info("**공식 규정 근거 미확인**: 상황별 매뉴얼 실무 사례를 바탕으로 한 안내입니다. "
                "처리 전 관련 지침·약관 등 별도 규정을 반드시 확인하세요.")
        for w, quote in res.get("manual", []):
            st.markdown(md(f"- 참고 사례 **{w}** — \"{quote}\""))
    if res.get("guides"):
        st.caption("참고한 실무 가이드(근거 아님): " + md(", ".join(res["guides"])))
    if res.get("sec"): st.caption(f"응답 시간 {res['sec']}초 · 답한 모델 {res.get('model') or '-'}")


with st.sidebar:
    st.markdown("**등록된 규정**")
    st.caption(md(", ".join(sorted({c["doc"] for c in idx.c}))))
    st.caption("사용 모델(순서대로 시도): " + ", ".join(MODELS[:4] + [f[3] for f in FALLBACKS]))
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
