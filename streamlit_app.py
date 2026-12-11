"""업무 규정 문의 (대화형 화면). 질의응답 엔진은 qa.py, 환경변수 설명도 qa.py 참고. 접속 암호: APP_PASSCODE
"""
import hmac, html, json, os, re, threading, time, urllib.request
import streamlit as st


def secret(name, default=None):
    """Render·HF는 환경변수, Streamlit Cloud는 st.secrets로 전달."""
    if os.environ.get(name): return os.environ[name]
    try: return st.secrets.get(name, default)
    except Exception: return default


def h(s):  # 모델 출력은 항상 이스케이프 후 HTML에 넣음 (빈 줄이 HTML 블록을 끊지 않게 줄바꿈은 <br>)
    return html.escape(str(s)).replace("\n", "<br>")


def step(s): return h(re.sub(r"^\s*(\d+\s*단계\s*[:.]?|\d+[.)])\s*", "", s))


st.set_page_config(page_title="업무 규정 문의 · 한전 남서울본부", page_icon="⚡", layout="centered")

st.markdown("""
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css">
<style>
:root { --paper:#FAFBFC; --ink:#18212B; --navy:#1E4B86; --slate:#5B6675; --hair:#DCE2EA; --amber:#B7791F; --amber-bg:#FBF5EA; }
.stApp, .stApp *:not([data-testid="stIconMaterial"]) { font-family:"Pretendard Variable", Pretendard, -apple-system, "Malgun Gothic", sans-serif !important; }
.stApp { background:var(--paper); color:var(--ink); }
.stApp p, .stApp li, .stApp div, .stApp h1, .stApp h4, .stApp span { word-break:keep-all !important; overflow-wrap:break-word; }
#MainMenu, footer, [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stSidebar"], [data-testid="collapsedControl"] { display:none !important; }
header[data-testid="stHeader"] { background:transparent; height:0; }
.block-container { max-width:760px; padding-top:3.2rem; padding-bottom:7rem; }

.mast h1 { font-size:2.05rem; font-weight:700; letter-spacing:-0.035em; line-height:1.2; margin:0; padding:0; color:var(--ink); }
.mast p { margin:.55rem 0 0; color:var(--slate); font-size:.95rem; line-height:1.65; max-width:62ch; }
.mast svg { display:block; width:100%; height:30px; margin:1.1rem 0 1.6rem; }
.mast .org { font-size:.86rem; color:var(--navy); font-weight:600; margin-bottom:.5rem; }

.q { margin:2.2rem 0 .9rem; padding-left:.9rem; border-left:3px solid var(--hair); color:var(--slate); font-size:.98rem; line-height:1.6; }
.ans { background:#fff; border:1px solid var(--hair); border-radius:10px; padding:1.5rem 1.6rem 1.3rem; }
.ans .issue { color:var(--slate); font-size:.86rem; margin-bottom:.4rem; }
.ans .concl { font-size:1.22rem; font-weight:650; line-height:1.55; letter-spacing:-0.015em; margin:0 0 .9rem; }
.ans h4 { font-size:.9rem; font-weight:700; color:var(--navy); margin:1.3rem 0 .45rem; padding:0; }
.ans p, .ans li { font-size:.97rem; line-height:1.72; }
.ans ol, .ans ul { margin:0; padding-left:1.3rem; }
.ans li { margin:.2rem 0; }
.ans .check li::marker { color:var(--amber); }
.src { list-style:none; padding:0 !important; }
.src li { display:flex; gap:.6rem; align-items:baseline; padding:.45rem 0; border-top:1px solid #EEF1F5; font-size:.9rem !important; }
.src li:first-child { border-top:0; }
.tag { flex:none; font-size:.74rem; font-weight:700; padding:.1rem .45rem; border-radius:4px; }
.tag.rule { color:var(--navy); background:#E8EFF8; }
.tag.manual { color:var(--slate); background:#EEF0F3; }
.tag.web { color:var(--amber); background:var(--amber-bg); }
.src .where { font-weight:600; }
.src .quote { color:var(--slate); }
.src a { color:var(--navy); text-decoration:underline; text-underline-offset:2px; }
.notice { border-radius:8px; padding:.8rem 1rem; font-size:.9rem; line-height:1.6; margin-bottom:1.1rem; }
.notice.web { background:var(--amber-bg); color:#7A4F12; border:1px solid #EBD6B0; }
.notice.manual { background:#F1F3F6; color:#3E4855; border:1px solid var(--hair); }
.notice.gate { background:#EDF2F9; color:#203F6B; border:1px solid #CBD9EC; }
.notice b { font-weight:700; }
.miss { background:#fff; border:1px dashed #C7CFDA; border-radius:10px; padding:1.1rem 1.3rem; color:#3E4855; font-size:.95rem; line-height:1.65; }
.miss .near { color:var(--slate); font-size:.86rem; margin-top:.5rem; }

.foot { margin-top:3.5rem; padding-top:1rem; border-top:1px solid var(--hair); color:var(--slate); font-size:.82rem; line-height:1.7; }
.foot b { color:var(--ink); font-weight:600; }

[data-testid="stChatInput"] textarea { font-size:1rem !important; }
[data-testid="stChatInput"] > div { border-radius:10px !important; border-color:var(--hair) !important; }
.stTextInput input { background:#fff; }
.stButton button { border-radius:8px; border:1px solid var(--hair); color:var(--slate); background:#fff; font-size:.85rem; }
.stButton button:hover { border-color:var(--navy); color:var(--navy); }
a:focus-visible, button:focus-visible, textarea:focus-visible, input:focus-visible { outline:2px solid var(--navy) !important; outline-offset:2px; }
@media (max-width:640px) { .block-container { padding-top:2rem; } .mast h1 { font-size:1.6rem; } .ans { padding:1.1rem 1.1rem 1rem; } }
</style>
""".replace("\n\n", "\n"), unsafe_allow_html=True)  # 빈 줄이 있으면 마크다운이 HTML 블록을 끊음

# 배전선로: 전주 사이로 전선이 처지는 모양. 화면 폭에 맞춰 늘어남
poles = range(0, 721, 120)
sag = "".join(f"Q{x + 60} 19 {x + 120} 7 " for x in poles if x < 720)
ticks = "".join(f'<line x1="{x}" y1="3" x2="{x}" y2="29" stroke="#1E4B86" stroke-width="2.2"/>'
                f'<line x1="{x - 7}" y1="7" x2="{x + 7}" y2="7" stroke="#1E4B86" stroke-width="2"/>' for x in poles)
st.markdown(f"""<div class="mast">
<div class="org">한국전력공사 남서울본부</div>
<h1>업무 규정 문의</h1>
<p>영업·요금·수요관리 업무를 물어보면 법령·약관·세칙·지침 원문을 찾아 근거와 함께 답합니다.
규정에 없으면 상황별 매뉴얼 사례로, 매뉴얼에도 없으면 판례·법리 해석으로 안내하고 그 사실을 표시합니다.</p>
<svg viewBox="0 0 720 30" preserveAspectRatio="none" aria-hidden="true">
<path d="M0 7 {sag}" fill="none" stroke="#1E4B86" stroke-width="1.4" vector-effect="non-scaling-stroke"/>{ticks}</svg>
</div>""", unsafe_allow_html=True)

FOOT = """<div class="foot"><b>한국전력공사 남서울본부 제작</b> · 시제품<br>
답변은 업무 참고용입니다. 최종 처리는 소관부서 확인 후 진행하고, 고객 개인정보는 입력하지 마세요.</div>"""

@st.cache_resource
def keep_awake():
    """무료 서버는 15분간 접속이 없으면 잠들고 깨는 데 1분 가까이 걸림 → 10분마다 자기 주소를 호출해 깨어 있게 함."""
    url = os.environ.get("RENDER_EXTERNAL_URL")  # Render가 넣어 주는 공개 주소
    if not url: return
    def loop():
        while True:
            time.sleep(600)
            try: urllib.request.urlopen(url + "/_stcore/health", timeout=30).read()
            except Exception as e: print("keep_awake", type(e).__name__)
    threading.Thread(target=loop, daemon=True).start()


keep_awake()
PASSCODE = secret("APP_PASSCODE")
if not PASSCODE:
    st.error("관리자: APP_PASSCODE(접속 암호)를 설정해 주세요.")
    st.stop()
if not st.session_state.get("auth"):  # 통과하면 암호 칸은 숨김
    pw = st.text_input("접속 암호", type="password", placeholder="안내받은 접속 암호를 입력하세요")
    if not hmac.compare_digest(pw.encode(), PASSCODE.encode()):
        st.markdown(FOOT, unsafe_allow_html=True)
        st.stop()
    st.session_state.auth = True
    st.rerun()

from qa import ask, WEB_NOTE


def show(res):
    if not res["ok"]:
        near = f'<div class="near">참고로 검색된 위치: {h(", ".join(res["near"]))}</div>' if res.get("near") else ""
        st.markdown(f'<div class="miss">{h(res["결론"])}{near}</div>', unsafe_allow_html=True)
        return
    out = ['<div class="ans">']
    if res.get("web"):
        out.append(f'<div class="notice web"><b>지침·규정 근거 없음 — 판례·법리 해석 기반 답변</b><br>{h(WEB_NOTE)}</div>')
    elif not res["sources"]:
        out.append('<div class="notice manual"><b>공식 규정 근거 미확인</b><br>상황별 매뉴얼 실무 사례를 바탕으로 한 안내입니다. '
                   '처리 전 관련 지침·약관 등 별도 규정을 반드시 확인하세요.</div>')
    if res.get("big"):
        out.append('<div class="notice gate"><b>선결 요건 적용</b><br>10MW 이상 신·증설이므로 전력계통영향평가 대상 여부부터 검토합니다.</div>')
    if res.get("쟁점"): out.append(f'<div class="issue">{h(res["쟁점"])}</div>')
    out.append(f'<p class="concl">{h(res["결론"])}</p>')
    if res.get("설명"): out.append(f'<p>{h(res["설명"])}</p>')
    if res.get("처리절차"):
        out.append("<h4>처리 절차</h4><ol>" + "".join(f"<li>{step(s)}</li>" for s in res["처리절차"]) + "</ol>")
    if res.get("확인사항"):
        out.append('<h4>확인할 사항</h4><ul class="check">' + "".join(f"<li>{step(s)}</li>" for s in res["확인사항"]) + "</ul>")
    if res.get("web"):
        out.append('<h4>참고한 외부 자료</h4><ul class="src">' + "".join(
            f'<li><span class="tag web">외부 판례</span><a href="{h(u)}" target="_blank" rel="noopener noreferrer">{h(t)}</a></li>'
            for t, u in res["web"]) + "</ul>")
    elif res["sources"]:
        out.append('<h4>근거</h4><ul class="src">' + "".join(
            f'<li><span class="tag rule">규정</span><span><span class="where">{h(w)}</span> '
            f'<span class="quote">“{h(q)}”</span></span></li>' for w, q in res["sources"]) + "</ul>")
    else:
        out.append('<h4>참고 사례</h4><ul class="src">' + "".join(
            f'<li><span class="tag manual">매뉴얼</span><span><span class="where">{h(w)}</span> '
            f'<span class="quote">“{h(q)}”</span></span></li>' for w, q in res.get("manual", [])) + "</ul>")
    out.append("</div>")
    st.markdown("".join(out), unsafe_allow_html=True)


st.session_state.setdefault("chat", [])
if st.session_state.chat and st.button("새 대화 시작"):
    st.session_state.chat = []
    st.rerun()

for m in st.session_state.chat:
    if m["role"] == "user":
        st.markdown(f'<div class="q">{h(m["q"])}</div>', unsafe_allow_html=True)
    else:
        show(m["res"])

if q := st.chat_input("업무 질문을 입력하세요 (예: 4만kW 데이터센터 신규 접수 절차는?)"):
    q = q.strip()[:1000]
    prev = next(({"q": m["q"], **m.get("res", {})} for m in reversed(st.session_state.chat) if m["role"] == "user"), None)
    if prev:  # 직전 답의 결론도 맥락으로
        last = st.session_state.chat[-1].get("res", {})
        prev["결론"] = last.get("결론", "")
    st.session_state.chat.append({"role": "user", "q": q})
    st.markdown(f'<div class="q">{h(q)}</div>', unsafe_allow_html=True)
    t0 = time.time()
    with st.spinner("규정을 찾아 검토하고 있습니다"):
        try: res = ask(q, prev)
        except Exception as e: res = {"ok": False, "결론": f"오류: {type(e).__name__} - {e}"}
    res["sec"] = round(time.time() - t0, 1)
    print(json.dumps({"q": q, **res}, ensure_ascii=False))  # 서버 로그에서 품질 점검용
    show(res)
    st.session_state.chat.append({"role": "assistant", "res": res})

st.markdown(FOOT, unsafe_allow_html=True)
