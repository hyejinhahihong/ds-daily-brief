"""Claude Duet 루틴용 결정적 도구 (2026-12-14). LLM 호출·네트워크·추가 설치 없음.

루틴은 수집·평가·집필을 직접 하고, 저장소 규칙이 걸린 부분(해시, 스키마 검증,
seen.json, 피드백 가중치)은 이 스크립트로 처리한다. 시스템 python3 + pydantic/yaml 만 사용.
(collectors.base 는 httpx/feedparser 를 import 하므로 normalize_url 을 여기 복제한다.
 두 구현은 tests 없이도 같은 결과를 내야 한다 — 바꿀 땐 둘 다 바꿀 것.)

  python3 -m src.duet_tools hash <url> [<url> ...]      # url_hash + seen 여부
  python3 -m src.duet_tools publish <draft.json>         # 검증 → published 저장 → seen 갱신
  python3 -m src.duet_tools feedback                     # 피드백 가중치 재계산·출력
  python3 -m src.duet_tools weekly <weekly.json>         # 주간 JSON 검증 후 data/weekly/ 저장
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import yaml

from .config import ROOT, now_kst
from .dedup import load_seen, prune, save_seen, update_seen
from .models import TIER_MULTIPLIER, Item
from .publish import save_published

FEEDBACK_PATH = ROOT / "data" / "feedback.json"
WEEKLY_DIR = ROOT / "data" / "weekly"
CATEGORIES = ROOT / "config" / "categories.yaml"

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "ref", "ref_src", "source", "fbclid", "gclid", "mc_cid",
    "mc_eid", "_hsenc", "_hsmi",
}


def normalize_url(url: str) -> str:
    p = urlparse(url.strip())
    scheme = p.scheme.lower() or "https"
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    query = urlencode(
        [(k, v) for k, v in parse_qsl(p.query) if k.lower() not in _TRACKING_PARAMS]
    )
    path = p.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode("utf-8")).hexdigest()


def _category_ids() -> list[str]:
    cfg = yaml.safe_load(CATEGORIES.read_text(encoding="utf-8"))
    return [c["id"] for c in cfg["categories"]]


# --------------------------------------------------------------------------
# publish
# --------------------------------------------------------------------------
def publish(draft_path: str) -> None:
    """draft = {"run_date": "YYYY-MM-DD", "items": [...], "dropped": [{url,title,category}]}.

    items 는 Item 필드 그대로. url_hash / tier_multiplier / collected_at 은 비어 있으면 채운다.
    dropped = 평가했지만 싣지 않은 후보 — 다음 날 다시 뜨지 않게 seen 에만 기록.
    """
    draft = json.loads(Path(draft_path).read_text(encoding="utf-8"))
    run_date = draft["run_date"]
    cats = set(_category_ids())
    now = now_kst().isoformat()
    items: list[Item] = []
    for row in draft["items"]:
        row = dict(row)
        row["url_hash"] = url_hash(row["url"])
        row.setdefault("tier_multiplier", TIER_MULTIPLIER.get(row.get("source_tier", 3), 0.85))
        row.setdefault("collected_at", now)
        it = Item(**row)
        if it.category not in cats:
            raise SystemExit(f"알 수 없는 category: {it.category} ({it.url})")
        if it.level == "심화" and not (it.easy_explainer and it.key_concepts):
            raise SystemExit(f"심화 항목은 easy_explainer·key_concepts 가 필요: {it.url}")
        items.append(it)
    hashes = [it.url_hash for it in items]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("같은 URL 이 두 번 들어 있음")
    if sum(it.is_top3 for it in items) > 3:
        raise SystemExit("is_top3 가 3개를 넘음")

    out = save_published(items, run_date)
    seen = load_seen()
    seen = update_seen(seen, items, run_date)
    for d in draft.get("dropped", []):
        h = url_hash(d["url"])
        seen.setdefault(h, {"url": d["url"], "title": d.get("title", ""),
                            "category": d.get("category"), "source_tier": d.get("source_tier"),
                            "first_seen": run_date, "tags": []})
    seen = prune(seen)
    save_seen(seen)
    by_cat: dict[str, int] = {}
    for it in items:
        by_cat[it.category] = by_cat.get(it.category, 0) + 1
    print(f"[publish] {out.relative_to(ROOT)} · {len(items)}건 · seen {len(seen)}")
    print("[publish] 카테고리: " + ", ".join(f"{k} {v}" for k, v in by_cat.items()))


# --------------------------------------------------------------------------
# feedback — 슬랙 DM 👍/👎 → 카테고리 가중치
# --------------------------------------------------------------------------
WINDOW_DAYS = 30
STEP = 0.05          # 신호 1점당 가중치 변화
DISLIKE_WEIGHT = 2   # 👎 는 👍 의 2배로 센다 (싫은 건 더 확실한 신호)
MESSAGE_WEIGHT = 0.3  # 본문 메시지 반응은 그날 실린 모든 카테고리에 약하게
W_MIN, W_MAX = 0.7, 1.2


def compute_weights(events: list[dict], today: date, cat_ids: list[str]) -> dict[str, float]:
    """events: [{"date","category","signal": +1|-1,"scope": "item"|"message"}, ...]"""
    cutoff = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    score = {c: 0.0 for c in cat_ids}
    for e in events:
        if e.get("date", "") < cutoff or e.get("category") not in score:
            continue
        s = 1.0 if e["signal"] > 0 else -float(DISLIKE_WEIGHT)
        if e.get("scope") == "message":
            s *= MESSAGE_WEIGHT
        score[e["category"]] += s
    return {c: round(min(W_MAX, max(W_MIN, 1 + STEP * v)), 3) for c, v in score.items()}


def load_feedback() -> dict:
    if FEEDBACK_PATH.exists():
        return json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
    return {"processed": [], "events": [], "weights": {}, "updated_at": None}


def feedback() -> None:
    fb = load_feedback()
    today = now_kst().date()
    cutoff = (today - timedelta(days=90)).isoformat()   # 90일 지난 이벤트는 정리
    fb["events"] = [e for e in fb.get("events", []) if e.get("date", "") >= cutoff]
    fb["weights"] = compute_weights(fb["events"], today, _category_ids())
    fb["updated_at"] = now_kst().isoformat()
    FEEDBACK_PATH.write_text(json.dumps(fb, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[feedback] 가중치: " + ", ".join(f"{k} {v}" for k, v in fb["weights"].items()))


# --------------------------------------------------------------------------
# weekly
# --------------------------------------------------------------------------
def weekly(path: str) -> None:
    """{"week":"2026-W51","week_start","week_end","headline","themes":[{title,summary,items:[{run_date,url}]}]}

    items 는 url 로 적어도 되고(여기서 url_hash 로 바꿈) url_hash 로 적어도 된다.
    """
    wk = json.loads(Path(path).read_text(encoding="utf-8"))
    for k in ("week", "week_start", "week_end", "headline", "themes"):
        if k not in wk:
            raise SystemExit(f"weekly 필드 누락: {k}")
    for th in wk["themes"]:
        for ref in th.get("items", []):
            if "url_hash" not in ref:
                ref["url_hash"] = url_hash(ref.pop("url"))
    wk["schema_version"] = "1"
    wk["generated_at"] = now_kst().isoformat()
    WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
    out = WEEKLY_DIR / f"{wk['week']}.json"
    out.write_text(json.dumps(wk, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[weekly] {out.relative_to(ROOT)} · 주제 {len(wk['themes'])}개")


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "hash":
        seen = load_seen()
        for u in args:
            h = url_hash(u)
            print(f"{h} {'SEEN' if h in seen else 'new'} {u}")
    elif cmd == "publish":
        publish(args[0])
    elif cmd == "feedback":
        feedback()
    elif cmd == "weekly":
        weekly(args[0])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
