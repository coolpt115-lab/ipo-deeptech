"""미국 신규 상장(IPO) 중 딥테크 기업을 주 단위로 모아 data.json을 만든다.

흐름
1) Nasdaq IPO 캘린더(월별, 공모가 확정=priced)에서 2026-01-01 이후 상장을 모은다.
2) 처음 보는 기업만 Nasdaq 기업 소개(없으면 Finviz)로 영문 사업 설명을 붙인다.
3) SPAC·유닛·워런트 같은 보통주가 아닌 상품은 뺀다.
4) Gemini로 딥테크 여부·분야·한국어 사업 설명을 만든다 (처음 보는 기업만, 결과는 data/companies.json에 저장).
5) 월요일 시작 주로 묶어 data.json을 다시 만든다. 주가 두 달에 걸치면 목요일이 속한 달로 센다.

이미 분류한 기업은 다시 묻지 않으므로 매주 돌려도 새 상장분만 처리한다.
환경변수: GEMINI_API_KEY(필수, --no-llm 제외), GEMINI_MODEL, GEMINI_FALLBACK_MODELS
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "companies.json"
OUT = ROOT / "data.json"
START = dt.date(2026, 1, 1)
KST = dt.timezone(dt.timedelta(hours=9))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
NASDAQ_HEADERS = {
    "User-Agent": UA, "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/",
}

AREAS = ["반도체", "AI 인프라", "양자", "로보틱스", "우주항공", "첨단소재", "에너지 기술", "신약 플랫폼"]
NONE_AREA = "해당 없음"

MODEL = os.environ.get("GEMINI_MODEL") or "gemini-3.8-flash"
FALLBACK_MODELS = [m.strip() for m in (os.environ.get("GEMINI_FALLBACK_MODELS")
                   or "gemini-flash-latest,gemini-flash-lite-latest").split(",") if m.strip() and m.strip() != MODEL]
BATCH = 12

SPAC_RE = re.compile(r"acquisition|merger corp|blank check|\bspac\b|capital (investment )?corp\b", re.I)
NON_COMMON_RE = re.compile(r"\b(warrants?|rights?|units?|preferred|perpetual|notes? due)\b", re.I)


def notice(msg):
    print(f"::notice::{msg}" if os.environ.get("GITHUB_ACTIONS") else msg, flush=True)


def warn(msg):
    print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"경고: {msg}", flush=True)


def get(url, headers=None, tries=4, timeout=30):
    """GET + 재시도(연결 오류·429·5xx). 그 밖의 4xx는 바로 실패."""
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers or {"User-Agent": UA}, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"{r.status_code} {url}", response=r)
            r.raise_for_status()
            return r
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if (code and 400 <= code < 500 and code != 429) or i == tries - 1:
                raise
            time.sleep(3 * 2 ** i)


# ---------- 1) 수집 ----------

def month_keys(start, end):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield f"{y}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def fetch_ipos(today):
    rows = []
    for key in month_keys(START, today):
        data = get(f"https://api.nasdaq.com/api/ipo/calendar?date={key}", NASDAQ_HEADERS).json().get("data") or {}
        for x in ((data.get("priced") or {}).get("rows") or []):
            try:
                day = dt.datetime.strptime(x["pricedDate"], "%m/%d/%Y").date()
            except (KeyError, TypeError, ValueError):
                continue
            if not (START <= day <= today):
                continue
            rows.append({
                "id": x.get("dealID") or f"{x.get('proposedTickerSymbol')}-{day}",
                "ticker": (x.get("proposedTickerSymbol") or "").strip(),
                "company": (x.get("companyName") or "").strip(),
                "date": day.isoformat(),
                "exchange": x.get("proposedExchange") or "",
                "price": x.get("proposedSharePrice") or "",
                "deal_size": x.get("dollarValueOfSharesOffered") or "",
            })
        time.sleep(0.5)
    return rows


# ---------- 2) 기업 설명 ----------

def nasdaq_profile(ticker):
    try:
        d = get(f"https://api.nasdaq.com/api/company/{urllib.parse.quote(ticker)}/company-profile",
                NASDAQ_HEADERS, tries=2).json().get("data") or {}
    except Exception:
        return {}
    v = lambda k: ((d.get(k) or {}).get("value") or "").strip()
    return {"sector": v("Sector"), "industry": v("Industry"), "description": v("CompanyDescription")}


def finviz_description(ticker):
    try:
        text = get(f"https://finviz.com/quote.ashx?t={urllib.parse.quote(ticker)}&p=d", tries=2).text
    except Exception:
        return ""
    m = re.search(r'class="[^"]*quote_profile-bio[^"]*"[^>]*>(.*?)</div>', text, re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip() if m else ""


def skip_reason(c):
    if "'" in c["ticker"] or NON_COMMON_RE.search(c["company"]):
        return "보통주 아님"
    if SPAC_RE.search(c["company"]) or "blank check" in c.get("industry", "").lower():
        return "SPAC"
    return ""


# ---------- 3) Gemini 분류 ----------

SYSTEM = f"""너는 미국 신규 상장 기업을 한국 개인 투자자에게 소개하는 리서치 편집자다.
기업마다 두 가지를 한다.

1) 딥테크 여부(deeptech)와 분야(area)
   딥테크: 연구개발로 만든 핵심 기술이 사업의 중심이고, 특허·독자 플랫폼·제조 공정·데이터처럼
   따라 하기 어려운 기술 장벽이 있는 기업. 분야는 다음 중 하나다: {", ".join(AREAS)}.
   - 반도체: 칩 설계·장비·소재·패키징
   - AI 인프라: AI 모델·학습/추론 컴퓨팅·데이터센터 핵심 기술·AI 전용 소프트웨어 플랫폼
   - 신약 플랫폼: 여러 신약을 만들어 내는 기술 플랫폼(항체·유전자·세포·RNA 등)을 가진 바이오 기업.
     후보물질 하나만 개발하는 기업이나 의료기기 유통은 딥테크로 보지 않는다
   - 에너지 기술: 핵융합·소형 원자로·차세대 배터리·수소·전력 반도체 등 기술 기반 에너지 기업
   은행·보험·리츠·소비재·유통·외식·일반 소프트웨어(SaaS)·핀테크·부동산·중국 소형 서비스 기업 등은 딥테크가 아니다.
   딥테크가 아니면 deeptech=false, area="{NONE_AREA}".
2) 한국어 사업 설명(summary): 무엇을 만들어 누구에게 파는지 구체적으로 1~2문장, 80~150자.
   회사 이름 반복이나 "~하는 기업입니다" 같은 군더더기는 줄이고, 제품·기술·고객을 담는다.
reason: 딥테크로 본(또는 보지 않은) 근거를 한국어 한 문장 40자 이내로.
spac: 영업 사업 없이 다른 회사를 인수·합병하려고 만든 회사(SPAC·blank check)면 true. 이때 deeptech=false.

주어진 정보만 근거로 하고 모르는 사실을 지어내지 않는다. 설명이 비어 있으면 업종 정보로 짧게 쓰고
summary 끝에 "(공개 정보 부족)"을 붙인다. 투자 권유 표현은 쓰지 않는다. 입력받은 id를 그대로 돌려준다."""

SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "STRING"},
            "deeptech": {"type": "BOOLEAN"},
            "area": {"type": "STRING", "enum": AREAS + [NONE_AREA]},
            "summary": {"type": "STRING"},
            "reason": {"type": "STRING"},
            "spac": {"type": "BOOLEAN"},
        },
        "required": ["id", "deeptech", "area", "summary", "reason", "spac"],
    },
}


class PermanentError(Exception):
    pass


def gemini_call(model, prompt, key):
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA,
                                 "temperature": 0.2},
        },
        timeout=180,
    )
    if r.status_code in (429, 500, 502, 503, 504):
        raise requests.HTTPError(f"{r.status_code} {r.text[:200]}", response=r)
    if r.status_code == 404:
        raise LookupError(f"{model} 없음")
    if r.status_code >= 400:
        raise PermanentError(f"{r.status_code} {r.text[:300]}")
    parts = (((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    return json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))


def classify(batch, key):
    data = [{"id": c["id"], "company": c["company"], "ticker": c["ticker"], "sector": c.get("sector", ""),
             "industry": c.get("industry", ""), "description": c.get("description", "")[:1200]} for c in batch]
    prompt = "다음 기업들을 분류하고 설명해 줘.\n" + json.dumps(data, ensure_ascii=False, indent=1)
    last = None
    for model in [MODEL] + FALLBACK_MODELS:
        for attempt in range(3):
            try:
                res = gemini_call(model, prompt, key)
                return {x["id"]: dict(x, model=model) for x in res if isinstance(x, dict) and x.get("id")}
            except LookupError as e:
                notice(f"{e}, 다음 모델로")
                break
            except PermanentError:
                raise
            except (requests.RequestException, ValueError) as e:
                last = e
                wait = 30 * 2 ** attempt
                notice(f"{model} 일시 오류, {wait}초 후 재시도: {str(e)[:120]}")
                time.sleep(wait)
    raise RuntimeError(f"모든 모델 실패: {last}")


# ---------- 4) 주 묶기 ----------

NTH = ["첫째", "둘째", "셋째", "넷째", "다섯째"]


def week_of(day):
    monday = day - dt.timedelta(days=day.weekday())
    return monday, monday + dt.timedelta(days=3)  # (월요일, 목요일)


def build_weeks(cache, today):
    first_monday, _ = week_of(START)
    weeks, monday, nth_by_month = [], first_monday, {}
    while monday <= today:
        thursday = monday + dt.timedelta(days=3)
        ym = (thursday.year, thursday.month)
        nth_by_month[ym] = nth_by_month.get(ym, 0) + 1
        start, end = max(monday, START), monday + dt.timedelta(days=6)
        weeks.append({"key": f"{ym[0]}-{ym[1]:02d}-{nth_by_month[ym]}", "year": ym[0], "month": ym[1],
                      "nth": nth_by_month[ym], "label": f"{ym[1]}월 {NTH[nth_by_month[ym] - 1]} 주",
                      "start": start.isoformat(), "end": end.isoformat(),
                      "companies": [], "total": 0, "spac": 0, "pending": 0})
        monday += dt.timedelta(days=7)

    by_start = {w["start"]: w for w in weeks}
    for c in cache.values():
        day = dt.date.fromisoformat(c["date"])
        monday, _ = week_of(day)
        w = by_start.get(max(monday, START).isoformat())
        if not w:
            continue
        if c.get("skip") == "보통주 아님":
            continue
        w["total"] += 1
        if c.get("skip") == "SPAC":
            w["spac"] += 1
        elif "deeptech" not in c:
            w["pending"] += 1
        elif c["deeptech"]:
            w["companies"].append({k: c.get(k, "") for k in
                                   ("ticker", "company", "date", "exchange", "price", "deal_size",
                                    "sector", "industry", "area", "summary", "reason")})
    for w in weeks:
        w["companies"].sort(key=lambda x: (x["date"], x["company"]))
    # 진행 중인 이번 주는 상장이 있을 때만 보여 준다
    if weeks and dt.date.fromisoformat(weeks[-1]["end"]) > today and weeks[-1]["total"] == 0:
        weeks.pop()
    return list(reversed(weeks))  # 최신 주가 위로


# ---------- 실행 ----------

def load_cache():
    return json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}


def save_cache(cache):
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(dict(sorted(cache.items(), key=lambda kv: (kv[1]["date"], kv[0]))),
                               ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="수집·설명만 하고 분류는 건너뜀")
    args = ap.parse_args()

    today = dt.datetime.now(KST).date()
    cache = load_cache()

    rows = fetch_ipos(today)
    new = [r for r in rows if r["id"] not in cache]
    notice(f"상장 {len(rows)}건 확인, 새로 본 기업 {len(new)}건")
    for r in new:
        prof = nasdaq_profile(r["ticker"]) if r["ticker"] else {}
        r.update(prof)
        r["skip"] = skip_reason(r)
        if not r["skip"] and not r.get("description") and r["ticker"]:
            r["description"] = finviz_description(r["ticker"])
        cache[r["id"]] = r
        time.sleep(0.4)
    if new:
        save_cache(cache)

    for c in cache.values():  # 제외 규칙을 고쳤을 때 아직 분류 안 한 기업에도 반영
        if "deeptech" not in c:
            c["skip"] = skip_reason(c)
    todo = [c for c in cache.values() if not c.get("skip") and "deeptech" not in c]
    failed = False
    if todo and not args.no_llm:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            sys.exit("GEMINI_API_KEY가 없습니다")
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            try:
                res = classify(batch, key)
            except Exception as e:
                warn(f"분류 실패, 다음 실행 때 다시 시도: {e}")
                failed = True
                break
            for c in batch:
                x = res.get(c["id"])
                if x:
                    spac = bool(x.get("spac"))
                    if spac:
                        c["skip"] = "SPAC"
                    c.update(deeptech=bool(x["deeptech"]) and not spac,
                             area=x["area"] if x["deeptech"] and not spac else NONE_AREA,
                             summary=x["summary"].strip(), reason=x["reason"].strip(), model=x["model"])
            save_cache(cache)
            notice(f"분류 {min(i + BATCH, len(todo))}/{len(todo)}")

    weeks = build_weeks(cache, today)
    deep = sum(len(w["companies"]) for w in weeks)
    pending = sum(w["pending"] for w in weeks)
    out = {"updated": dt.datetime.now(KST).isoformat(timespec="minutes"), "start": START.isoformat(),
           "areas": AREAS, "weeks": weeks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    notice(f"{len(weeks)}주, 딥테크 {deep}건, 분류 대기 {pending}건")
    if failed or (pending and not args.no_llm):
        sys.exit(1)


if __name__ == "__main__":
    main()
