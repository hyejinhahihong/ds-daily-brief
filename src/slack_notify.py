"""ds-news 봇으로 데일리 브리프 알림을 슬랙 DM에 보낸다 (GitHub Actions 전용).

환경 변수
  SLACK_BOT_TOKEN  ds-news 앱의 봇 토큰 (저장소 Secret DS_NEWS_SLACK_BOT_TOKEN)
  SLACK_CHANNEL    보낼 DM 채널 ID (저장소 Secret DS_NEWS_SLACK_CHANNEL)
  SITE_BASE_URL    사이트 주소 (비우면 기본 Pages 주소)
  INPUT_DATE       YYYY-MM-DD, 비우면 오늘(KST)
  INPUT_TEST       "true"면 시험 발송: 앞에 [시험 발송]을 붙이고 feedback.json에 기록하지 않음
  DRY_RUN          "true"면 보내지 않고 메시지만 출력 (로컬 확인용)

보낸 뒤 data/feedback.json 의 messages[날짜]에 main_ts·댓글 ts를 기록한다.
같은 날짜 기록이 이미 있으면 다시 보내지 않는다. 토큰·채널 ID·슬랙 응답 본문은 출력하지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / "data" / "published"
FEEDBACK = ROOT / "data" / "feedback.json"
WEEKLY_HTML = ROOT / "weekly"
CATEGORIES = ROOT / "config" / "categories.yaml"
DEFAULT_BASE = "https://hyejinhahihong.github.io/ds-daily-brief"
KST = timezone(timedelta(hours=9))


def category_names() -> dict[str, str]:
    # 의존성 없이 categories.yaml 의 한 줄짜리 항목에서 id·name 만 읽는다.
    pat = re.compile(r'id:\s*([\w-]+).*?name:\s*"([^"]+)"')
    return {m.group(1): m.group(2) for m in pat.finditer(CATEGORIES.read_text(encoding="utf-8"))}


def build_texts(run_date: date, pub: dict, base: str, test: bool) -> tuple[str, list[tuple[str, str]]]:
    names = category_names()
    top = sorted((i for i in pub["items"] if i.get("is_top3")), key=lambda i: -i["final_score"])[:3]
    if len(top) < 3:
        raise SystemExit(f"TOP 3가 {len(top)}건뿐입니다")
    head = ("[시험 발송] " if test else "") + f"📰 AI & ML News Letter · {run_date:%m/%d}"
    lines = [head, "", "오늘의 TOP 3"]
    lines += [f"{n}. {i['title_ko']}" for n, i in enumerate(top, 1)]
    lines += ["", f"전체 보기 → {base}/news/{run_date:%Y/%m/%d}.html"]
    if run_date.weekday() == 0:  # 월요일이면 지난주 주간 정리 링크
        y, w, _ = (run_date - timedelta(days=7)).isocalendar()
        wk = f"{y}-W{w:02d}"
        if (WEEKLY_HTML / f"{wk}.html").exists():
            lines.append(f"이번 주 정리 → {base}/weekly/{wk}.html")
    lines.append("👍/👎 반응을 남기면 다음 선정에 반영돼요")
    replies = [(f"{n}. [{names.get(i['category'], i['category'])}] {i['title_ko']}", i["category"])
               for n, i in enumerate(top, 1)]
    return "\n".join(lines), replies


def post(token: str, channel: str, text: str, thread_ts: str | None = None) -> str:
    body = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False}
    if thread_ts:
        body["thread_ts"] = thread_ts
    req = urllib.request.Request(
        "https://slack.com/api/chat.postMessage",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        res = json.load(r)
    if not res.get("ok"):
        # 응답 전체에는 채널 정보가 들어 있어 오류 코드만 남긴다.
        raise SystemExit(f"슬랙 발송 실패: {res.get('error', 'unknown')}")
    return res["ts"]


def main() -> None:
    raw = os.environ.get("INPUT_DATE", "").strip()
    run_date = date.fromisoformat(raw) if raw else datetime.now(KST).date()
    test = os.environ.get("INPUT_TEST", "").lower() == "true"
    dry = os.environ.get("DRY_RUN", "").lower() == "true"
    base = (os.environ.get("SITE_BASE_URL") or DEFAULT_BASE).rstrip("/")

    pub_path = PUBLISHED / f"{run_date.isoformat()}.json"
    if not pub_path.exists():
        print(f"[notify] {run_date} 발행본이 없어 보내지 않습니다")
        return
    fb = json.loads(FEEDBACK.read_text(encoding="utf-8"))
    key = run_date.isoformat()
    if not test and key in fb.get("messages", {}):
        print(f"[notify] {key} 알림 기록이 이미 있어 다시 보내지 않습니다")
        return

    pub = json.loads(pub_path.read_text(encoding="utf-8"))
    main_text, replies = build_texts(run_date, pub, base, test)
    if dry:
        print(main_text)
        for t, _ in replies:
            print("  └", t)
        return

    token, channel = os.environ.get("SLACK_BOT_TOKEN", ""), os.environ.get("SLACK_CHANNEL", "")
    if not token:
        raise SystemExit("Secret DS_NEWS_SLACK_BOT_TOKEN 이 비어 있습니다")
    if not channel:
        raise SystemExit("보낼 DM 채널(DS_NEWS_SLACK_CHANNEL)이 비어 있습니다")
    main_ts = post(token, channel, main_text)
    items = {post(token, channel, t, thread_ts=main_ts): cat for t, cat in replies}
    print(f"[notify] {key} 알림 발송 완료 (댓글 {len(items)}개){' · 시험' if test else ''}")
    if test:
        return
    fb.setdefault("messages", {})[key] = {
        "main_ts": main_ts,
        "via": "ds-news",
        "categories": sorted({i["category"] for i in pub["items"]}),
        "items": items,
    }
    FEEDBACK.write_text(json.dumps(fb, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[notify] data/feedback.json 에 {key} 기록")


if __name__ == "__main__":
    sys.exit(main())
