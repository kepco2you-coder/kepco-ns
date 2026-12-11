"""질의응답 엔진 (UI 없음). streamlit_app.py와 selftest.py가 같이 씀.
환경변수: GEMINI_API_KEY, (선택) GEMINI_MODEL
무료 대체 AI(OmniRoute식 다중 공급자 연쇄): GROQ_API_KEY 또는 FALLBACK_API_KEY, (선택) OPENROUTER_API_KEY
"""
import json, os, re, time, urllib.error, urllib.request
from google import genai
from google.genai import errors, types
from app import Index, verify, dedupe, gate_chunks, kw_of, rank, refs_to_official, NOTFOUND, grams


def secret(name, default=None):
    """Render·HF는 환경변수, Streamlit Cloud는 st.secrets로 전달."""
    if os.environ.get(name): return os.environ[name]
    try:
        import streamlit as st
        return st.secrets.get(name, default)
    except Exception: return default


SYSTEM = """너는 한국전력공사 영업·요금·수요관리 규정과 실무를 모두 꿰고 있는 최고 전문가(마스터)다. 신입 직원이 어떤 질문을 하든(짧고 서툰 질문이든 전문적인 질문이든) 먼저 질문 전체와 상황을 정확히 이해한 뒤, 사용자 메시지의 <조문>에 있는 법령·약관·세칙·지침을 근거로 "무엇을, 왜, 어떤 순서로" 처리하는지 신입이 바로 따라 할 수 있게 친절하고 구체적으로 설명한다. 공식 조문에 근거가 없으면 상황별 매뉴얼 실무 사례를 바탕으로 알기 쉽게 안내하고, 확인해야 할 관련 규정을 알려 준다.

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
- "상황별고객응대매뉴얼"은 근거가 아니라 "실무에서 이렇게 처리한다"는 가이드다. 공식 조문이 있으면 결론·설명·절차의 근거와 citations는 법령·약관·세칙·지침 조문에서 가져온다.
- 공식 조문에 해당 내용이 없고 매뉴얼 사례에만 있으면 found=true로 하고 매뉴얼 사례를 바탕으로 실무 처리 방법을 답한다(citations는 매뉴얼 사례 id). 이때 결론 끝에 "(상황별 매뉴얼 기준 실무 안내)"를 붙이고, 확인사항 첫 항목에 "공식 근거: ○○지침/약관 등 관련 규정 별도 확인 필요"처럼 확인해야 할 규정명(매뉴얼 사례가 언급한 규정이 있으면 그 이름)을 적는다.
- 질문의 일부라도 <조문>으로 답할 수 있으면 found=true로 하고 답할 수 있는 부분을 충실히 답한다. <조문>에 없는 부분은 확인사항에 "공식 규정 근거 확인 필요: (무엇)"으로 적는다. 질문에 전혀 답할 수 없을 때만 found=false로 하고, 결론에 어떤 규정이 더 필요한지 한 줄로 쓴다.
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

EXPAND = """너는 한전 영업·요금·수요관리 업무 20년차 선임이다. 직원 질문은 구어체·줄임말·오타가 섞이거나, 반대로 여러 쟁점이 얽힌 전문적인 질문일 수 있다. 단어가 아니라 상황을 이해한다.
- 의도: 질문자가 처한 상황(고객 유형·계약종별·용량·공급방식, 신규/증설/변경/해지 등)과 실제로 알고 싶은 것을 업무 용어로 1~2문장 재구성한다. 이전 대화가 있으면 이어지는 질문으로 해석한다.
- 검색문: 법령·약관·세칙·지침 원문에 실제로 쓰일 법한 문장 3~6개. 서로 다른 측면(적용 요건, 신청·처리 절차, 요금·비용, 예외·제한, 관련 기준)을 하나씩 다룬다.
- 검색어: 일상 표현을 업무 용어로 바꾼 핵심어 5~10개(예: 전기 새로 넣기→신규 전기사용신청, 태양광 상계→요금상계거래, 전기 끊기→전기사용계약 해지·공급정지).
- capacity_kw: 신청 후 최종 계약전력을 kW로 환산한 값(없으면 0). 증설이면 기존 계약전력 + 증설량의 합계다(예: 8MW 사용 중 3MW 증설 → 11000). 1MW=1,000kW, 1만kW=10,000kW.
- 신규·증설 건이면 신증설=true."""
EXP_SCHEMA = {"type": "object", "additionalProperties": False,
              "required": ["의도", "업무분류", "검색문", "검색어", "capacity_kw", "신증설"],
              "properties": {"의도": {"type": "string"}, "업무분류": {"type": "string"},
                             "검색문": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
                             "검색어": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                             "capacity_kw": {"type": "number"}, "신증설": {"type": "boolean"}}}


def load():
    with open("corpus.json", encoding="utf-8") as f:
        idx = Index(json.load(f))
    if not secret("GEMINI_API_KEY"): return idx, None, []
    client = genai.Client(api_key=secret("GEMINI_API_KEY"), http_options=types.HttpOptions(timeout=20_000))  # 20초 넘게 걸리면 다음 모델로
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


# ---------- 무료 대체 AI 연쇄 (OmniRoute식: 공급자·모델마다 한도가 따로 → 막히면 다음으로) ----------
# tight=True: 분당 토큰 한도가 작은 곳(Groq 무료 8천 TPM)이라 압축본을 보냄
GROQ = "https://api.groq.com/openai/v1"
_gk, _ok = secret("GROQ_API_KEY") or secret("FALLBACK_API_KEY"), secret("OPENROUTER_API_KEY")
FALLBACKS = ([("groq", GROQ, _gk, m, True) for m in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")]
             if _gk else []) + \
            ([("openrouter", "https://openrouter.ai/api/v1", _ok, m.strip(), False)
              for m in secret("OPENROUTER_MODELS", "google/gemma-4-31b-it:free").split(",")] if _ok else [])
LAST = {}  # 마지막으로 답한 모델 (화면·로그 표시용)


def call_openai(url, key, model, system, schema, contents):
    body = {"model": model, "temperature": 0, "max_completion_tokens": 2000,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": f"{system}\n\n- quote는 <조문>의 한 줄 안에서 연속된 부분을 한 글자도 바꾸지 말고 복사한다. "
                                                       f"여러 줄을 잇거나 \"...\"로 생략하지 않는다.\n"
                                                       f"\n반드시 다음 JSON 스키마에 맞는 JSON 객체 하나만 출력:\n"
                                                       f"{json.dumps(schema, ensure_ascii=False)}"},
                         {"role": "user", "content": contents}]}
    if "gpt-oss" in model: body["reasoning_effort"] = "low"  # 생각 토큰도 한도에 잡힘
    req = urllib.request.Request(url + "/chat/completions", json.dumps(body).encode(),
                                 {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                  "User-Agent": "ns-rules/1.0"})  # 기본 Python-urllib UA는 Cloudflare가 403 차단
    with urllib.request.urlopen(req, timeout=40) as r:
        out = json.loads(json.load(r)["choices"][0]["message"]["content"])
    if not all(k in out for k in schema["required"]): raise ValueError("JSON 항목 누락")
    return out


# 막힌 모델은 기억했다가 건너뜀 (질문마다 AI를 3~4번 부르는데, 매번 막힌 모델부터 다시 두드리면 그만큼 느려짐)
COOL = {}  # 모델 → 다시 시도해도 되는 시각


def ready(m): return COOL.get(m, 0) <= time.time()


def cool(m, code, body=""):
    """404(단종)는 하루, 429는 공급자가 알려준 대기시간(없으면 2분, 일일 한도면 1시간), 시간초과·5xx는 1분."""
    if code == 413: return  # 요청이 커서 실패. 모델은 정상
    if code == 404: wait = 86400
    elif code == 429:
        t = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", body)
        wait = (int(t[1] or 0) * 3600 + int(t[2] or 0) * 60 + float(t[3])) if t else (3600 if "per day" in body else 120)
    else: wait = 60
    COOL[m] = time.time() + wait


def generate(contents, system, schema, models=None, small=None, light=False, _again=True):
    """Gemini 모델들 → 무료 대체 AI들 순서로 시도. small: 압축본(작은 한도용). light: 가벼운 일은 작은 모델부터."""
    errs = []
    cfg = types.GenerateContentConfig(system_instruction=system, temperature=0,
                                      response_mime_type="application/json", response_json_schema=schema)
    for m in ([m for m in (models or MODELS) if ready(m)][:3] if client else []):
        try:
            out = json.loads(client.models.generate_content(model=m, contents=contents, config=cfg).text)
            LAST["model"] = m
            return out
        except (errors.ServerError, errors.ClientError) as e:
            if e.code not in (404, 429, 500, 503): raise
            cool(m, e.code, str(e)); errs.append(f"{m} {e.code}")
        except (ValueError, OSError) as e:  # JSON 깨짐·시간 초과
            cool(m, 0); errs.append(f"{m} {type(e).__name__}")
    for name, url, key, m, tight in (FALLBACKS[::-1] if light else FALLBACKS):
        if not ready(m): continue
        try:
            out = call_openai(url, key, m, system, schema, (small or contents) if tight else contents)
            LAST["model"] = m
            return out
        except urllib.error.HTTPError as e:  # 413 너무 큼, 429 한도, 5xx 장애 → 다음
            body = e.read().decode(errors="replace")
            cool(m, e.code, body); errs.append(f"{m} {e.code}")
            print(json.dumps({"fallback_fail": m, "code": e.code, "body": body[:200]}, ensure_ascii=False))
        except (ValueError, KeyError, OSError) as e:  # JSON 깨짐·시간 초과 → 다음
            if isinstance(e, TimeoutError): cool(m, 0)
            errs.append(f"{m} {type(e).__name__}")
    # 분당 한도라 몇 초만 기다리면 풀리는 경우(Groq가 대기시간을 알려 줌)는 한 번만 기다렸다 재시도
    wait = min((COOL.get(f[3], 0) for f in FALLBACKS), default=0) - time.time()
    if _again and 0 < wait <= 20:
        time.sleep(wait + 0.5)
        return generate(contents, system, schema, models, small, light, _again=False)
    raise RuntimeError(("모든 AI 한도 초과 또는 실패: " + ", ".join(errs)) if errs else "지금 쓸 수 있는 AI가 없습니다(한도 대기 중)")


SMALL_CHARS = 5000  # 압축본 조문 글자 수 상한 (Groq 무료 8천 TPM 안쪽이 되도록 실측으로 맞춤)


def squeeze(given, q, limit=SMALL_CHARS):
    """조문마다 질문과 겹치는 줄만 남긴 압축본. 원래 C번호 유지 → 인용 검증은 원문 전체로 그대로."""
    qg, out, left = set(grams(q)), [], limit
    # 공식 규정(법령·약관·세칙·지침)을 먼저 담고 매뉴얼은 남는 자리에 → 근거가 압축에서 잘리지 않게
    for i in sorted(range(len(given)), key=lambda i: (rank(given[i]["doc"]) == 4, i)):
        c = given[i]
        # 줄바꿈 없이 한 줄로 저장된 조문이 많아 문장·항(①②, 1.) 단위로 나눔
        lines = [l.strip() for l in re.split(r"\n|(?<=다\.)\s+|\s(?=[①-⑳])|\s(?=\d{1,2}\.\s)", c["text"]) if l.strip()]
        if not lines or left < 150: break
        best = sorted(range(1, len(lines)), key=lambda j: -len(qg & set(grams(lines[j]))))[:4]
        text = "\n".join(lines[j] for j in sorted({0, *best}))[:min(left, 900)]  # 제목 줄 + 관련 줄 4개
        out.append(f'<조문 id="C{i + 1}" 위치="{where(c)}">\n{text}\n</조문>')
        left -= len(text)
    return "\n".join(out)


def where(c):  # 근거 위치를 사람이 읽기 좋게
    d = c["doc"].replace("상황별고객응대매뉴얼_", "상황별 고객응대 매뉴얼(").replace("_", " ")
    if c["doc"].startswith("상황별"): return f"{d}) {c['art'].replace('사례', '사례 ')}"
    return f"{d} {c['art']}"


PICK = """너는 한전 영업·요금 업무 선임이다. 아래 후보 조문 목록(앞부분만 보임)에서 질문에 답하는 데 실제로 필요한 조문만 고른다.
- 단어가 겹치는지가 아니라 질문 상황에 적용되는 조문인지로 판단한다.
- 법령·약관·세칙·지침 조문을 우선하고, 상황별 매뉴얼 사례는 같은 상황일 때만 1~3개 고른다.
- 중요한 순서로 최대 10개. 해당이 없으면 빈 배열."""
PICK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["선택"],
               "properties": {"선택": {"type": "array", "items": {"type": "string"}, "maxItems": 10}}}


def retrieve(base, exp, big):
    """여러 검색문으로 각각 찾아 순위 합산(RRF) → 공식 규정 자리 보장 → AI가 질문에 맞는 조문만 선별."""
    qs = [exp.get("의도", ""), *exp.get("검색문", []), " ".join([base, exp["업무분류"], *exp["검색어"]])]
    score, byid = {}, {}
    for s in filter(None, qs):
        for r, c in enumerate(idx.search(s, 40)):
            byid[id(c)] = c
            score[id(c)] = score.get(id(c), 0) + 1 / (60 + r)
    ranked = [byid[k] for k in sorted(score, key=score.get, reverse=True)]
    gate = gate_chunks(idx.c) if big else []
    cands = dedupe(gate + [c for c in ranked if rank(c["doc"]) < 4][:20] + [c for c in ranked if rank(c["doc"]) == 4][:8])[:28]
    menu = "\n".join(f'[K{i + 1}] {where(c)}: {re.sub(r"\s+", " ", c["text"])[:180]}' for i, c in enumerate(cands))
    try:
        pick = generate(f"질문: {base}\n질문 의도: {exp.get('의도', '')}\n\n후보 조문:\n{menu}", PICK, PICK_SCHEMA, LITE, light=True)
        chosen = [cands[int(k.strip("K[] ")) - 1] for k in pick["선택"] if k.strip("K[] ").isdigit() and 0 < int(k.strip("K[] ")) <= len(cands)]
    except Exception as e:  # 선별 실패 시 순위대로
        print(json.dumps({"pick_fail": str(e)[:200]}, ensure_ascii=False)); chosen = []
    given = dedupe(gate + chosen)[:12] if chosen else cands[:14]
    # 매뉴얼 사례가 근거로 적어 둔 공식 조문 원문을 함께 제공
    return dedupe(given + refs_to_official([c for c in given if rank(c["doc"]) == 4], idx.c))[:16]


# ---------- 등록 규정·매뉴얼로 답할 수 없을 때: 웹 검색 기반 판례·법리 해석 ----------
WEB_NOTE = ("이 답변은 등록된 지침·규정에서 근거를 찾을 수 없어, 외부 검색으로 확인한 통상적인 판례·법리적 해석에서 가져온 정보입니다. "
            "공식 근거가 아니므로 처리 전 소관부서 확인이 필요합니다.")
WEB = """너는 한국전력공사 영업·요금·수요관리 실무와 전기사업 관련 법리에 밝은 전문가다. 한전 내부 지침·약관·매뉴얼에서는 이 질문의 근거를 찾지 못했다.
구글 검색으로 대법원·하급심 판례, 법제처 법령해석례, 국민권익위원회·공정거래위원회 결정, 전기위원회·주무부처 유권해석, 관련 법령 조문을 찾아 한전 업무 실정에 맞게 답한다.
규칙:
- 판례·해석례를 근거로 쓸 때는 법원·선고일·사건번호(또는 해석례 번호)를 밝힌다. 검색 결과에서 확인한 것만 쓰고, 사건번호·조문·수치를 지어내지 않는다.
- 한전 내부 규정을 추측해서 쓰지 않는다. 판례·법리상 일반 원칙이 한전 업무에 어떻게 적용될지를 설명한다.
- 신입 직원이 바로 이해하도록 짧고 명료한 존댓말로 쓴다.
출력은 다른 글 없이 JSON 객체 하나만:
{"쟁점": "질문 상황 한 문장", "결론": "직접적인 답 1~2문장", "설명": "판례·법리상 판단 이유 2~4문장",
 "처리절차": ["실무 순서 2~5단계, 각 단계 끝에 (근거: 판례/법령명)"], "확인사항": ["결론이 달라지는 지점, 최대 3개"],
 "출처": [{"제목": "판례·해석례·법령 이름", "url": "검색 결과 주소"}]}"""


def parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    out = json.loads(m.group(0)) if m else {}
    if not (out.get("결론") and out.get("설명")): raise ValueError("JSON 항목 누락")
    return out


def web_answer(q, exp, prev):
    """Gemini(Google 검색) → Groq compound(내장 웹 검색) 순서. 실제 검색 출처가 없으면 실패로 봄. 반환: (답, [(제목, url)])"""
    hist = f"[이전 대화 — 맥락 참고용]\n질문: {prev['q']}\n결론: {prev.get('결론', '')}\n\n" if prev else ""
    prompt = f"{hist}질문: {q}\n(질문 의도 정리: {exp.get('의도', '')})"
    errs = []
    cfg = types.GenerateContentConfig(system_instruction=WEB, temperature=0.2,
                                      tools=[types.Tool(google_search=types.GoogleSearch())])
    for m in ([m for m in MODELS if ready(m)][:2] if client else []):
        try:
            r = client.models.generate_content(model=m, contents=prompt, config=cfg)
            gm = r.candidates[0].grounding_metadata
            web = [(c.web.title or c.web.uri, c.web.uri) for c in ((gm and gm.grounding_chunks) or []) if c.web and c.web.uri]
            if not web: raise ValueError("검색 출처 없음")
            LAST["model"] = f"{m} + Google 검색"
            return parse_json(r.text), web
        except (errors.ServerError, errors.ClientError) as e:
            cool(m, e.code, str(e)); errs.append(f"{m} {e.code}")
        except (ValueError, AttributeError, IndexError) as e:
            errs.append(f"{m} {type(e).__name__}")
    # gpt-oss: Groq 내장 browser_search 도구 / compound: 검색 내장 모델 (계정에 따라 없을 수 있음)
    for m in (("openai/gpt-oss-120b", "openai/gpt-oss-20b", "groq/compound", "groq/compound-mini") if _gk else ()):
        if not ready(m): continue
        try:
            body = {"model": m, "temperature": 0.2, "max_completion_tokens": 2500,
                    "messages": [{"role": "system", "content": WEB}, {"role": "user", "content": prompt}]}
            if "gpt-oss" in m:
                body.update(tools=[{"type": "browser_search"}], tool_choice="required", reasoning_effort="low")
            req = urllib.request.Request(GROQ + "/chat/completions", json.dumps(body).encode(),
                                         {"Authorization": f"Bearer {_gk}", "Content-Type": "application/json",
                                          "User-Agent": "ns-rules/1.0"})
            with urllib.request.urlopen(req, timeout=45) as r:
                msg = json.load(r)["choices"][0]["message"]
            tools = msg.get("executed_tools") or []
            web = [(x.get("title") or x["url"], x["url"]) for t in tools
                   for x in ((t.get("search_results") or {}).get("results") or []) if x.get("url")]
            out = parse_json(msg.get("content"))
            if not web:  # 검색 결과 목록이 따로 없으면, 실제 검색 기록에 나온 주소만 인정
                seen = json.dumps(tools, ensure_ascii=False)
                web = [(s.get("제목") or s["url"], s["url"]) for s in out.get("출처", [])
                       if isinstance(s, dict) and s.get("url") and s["url"] in seen]
            if not web: raise ValueError("검색 출처 없음")
            LAST["model"] = f"{m} (웹 검색)"
            return out, web
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code != 400: cool(m, e.code, body)  # 400은 그 질문에서만 도구를 잘못 쓴 것
            errs.append(f"{m} {e.code}")
            print(json.dumps({"web_http_fail": m, "code": e.code, "body": body[:300]}, ensure_ascii=False))
        except (ValueError, KeyError, OSError) as e:
            if isinstance(e, TimeoutError): cool(m, 0)
            errs.append(f"{m} {type(e).__name__}")
    raise RuntimeError("웹 검색 답변 실패: " + ", ".join(errs or ["AI 키 없음"]))


WEB_BUDGET = 70  # 질문 받은 뒤 이 시간(초)이 지났으면 웹 검색은 생략 → 전체 2분 안에 답


def no_rule(q, exp, prev, near, why=""):
    """등록 규정·매뉴얼로 답할 수 없을 때 웹 검색 답변으로. 그것도 실패하면 기존 안내."""
    try:
        if time.time() - T.get("start", time.time()) > WEB_BUDGET: raise RuntimeError("시간 부족으로 웹 검색 생략")
        out, web = web_answer(q, exp, prev); mark("web")
    except Exception as e:
        print(json.dumps({"web_fail": str(e)[:300]}, ensure_ascii=False))
        return {"ok": False, "결론": NOTFOUND + (f"\n\n({why})" if why else ""), "near": near}
    seen, links = set(), []
    for t, u in web:
        if u not in seen: seen.add(u); links.append((t, u))
    lst = lambda v: [str(x) for x in v][:6] if isinstance(v, list) else []
    return {"ok": True, "쟁점": str(out.get("쟁점", "")), "결론": str(out["결론"]), "설명": str(out["설명"]),
            "처리절차": lst(out.get("처리절차")), "확인사항": lst(out.get("확인사항")),
            "sources": [], "web": links[:8], "near": near, "model": LAST.get("model")}


T = {}  # ponytail: 질문 1건의 단계별 시각. 동시 질문이 많아지면 세션별로 분리


def mark(name): T[name] = round(time.time() - T["start"], 1)


def ask(q, prev):
    T.clear(); T["start"] = time.time()
    try: return _ask(q, prev)
    finally:
        mark("total"); print(json.dumps({"timing": {k: v for k, v in T.items() if k != "start"}}, ensure_ascii=False))


def _ask(q, prev):
    # 1) 질문을 업무 용어·검색어로 풀기 (이어지는 질문이면 앞 질문도 함께)
    base = f"{prev['q']}\n{q}" if prev else q
    exp = generate(base, EXPAND, EXP_SCHEMA, LITE, light=True); mark("expand")
    kw = max(exp.get("capacity_kw") or 0, kw_of(base))
    # 2) 검색 → 선결 조항(10MW 이상) 우선 → 목차·중복 제거
    big = kw >= 10000  # 분산에너지법 시행령 제25조: 10MW(10,000kW) 이상, 증설로 10MW 이상이 되는 경우 포함
    given = retrieve(base, exp, big); mark("retrieve")
    if not given: return no_rule(q, exp, prev, [])
    ctx = "\n".join(f'<조문 id="C{i + 1}" 위치="{where(c)}">\n{c["text"]}\n</조문>' for i, c in enumerate(given))
    note = (f"\n\n[선결 확인] 질문의 용량이 약 {kw:,.0f}kW로 10MW 이상입니다. 전력계통영향평가 대상 여부부터 판단하세요."
            if big else "")
    hist = f"\n\n[이전 대화 — 맥락 참고용, 근거 아님]\n질문: {prev['q']}\n결론: {prev.get('결론', '')}" if prev else ""
    tail = f"{hist}{note}\n\n질문: {q}\n(질문 의도 정리: {exp.get('의도', '')})"
    small = squeeze(given, " ".join([q, exp.get("의도", ""), *exp.get("검색문", []), *exp["검색어"]]))
    res = generate(ctx + tail, SYSTEM, SCHEMA, small=small + tail); mark("answer")
    near = [where(c) for c in given[:6]]
    if not res["found"]: return no_rule(q, exp, prev, near, res["결론"])
    # 3) 결론·설명·절차·확인사항 전체를 원문과 대조
    body = "\n".join([res["결론"], res["설명"], *res["처리절차"], *res["확인사항"]])
    err = verify({"answer": body, "citations": res["citations"]}, given)
    if err: return no_rule(q, exp, prev, near, f"근거 검증 실패: {err}")
    byid = {f"C{i + 1}": c for i, c in enumerate(given)}
    srcs = sorted({(where(byid[c["id"]]), rank(byid[c["id"]]["doc"]), c["quote"]) for c in res["citations"]},
                  key=lambda x: x[1])
    official = [(w, qu) for w, r, qu in srcs if r < 4]          # 근거: 법령·약관·세칙·지침만
    guides = sorted({where(c) for c in given if rank(c["doc"]) == 4})[:5]  # 매뉴얼은 참고용
    if not official:  # 공식 조문 근거가 없으면 매뉴얼 실무 사례로 답하되, 근거는 관련 규정 별도 확인으로 안내
        manual = [(w, qu) for w, r, qu in srcs if r == 4]
        return {"ok": True, **res, "big": big, "sources": [], "manual": manual, "guides": guides,
                "model": LAST.get("model")}
    return {"ok": True, **res, "big": big, "sources": official, "guides": guides, "model": LAST.get("model")}


