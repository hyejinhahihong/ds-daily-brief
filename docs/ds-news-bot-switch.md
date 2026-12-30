# ds-news 봇 DM 전환 안내

슬랙 알림을 본인 이름 DM에서 ds-news 봇 DM으로 옮기기 위한 준비물과 순서입니다.
전환 전까지는 지금처럼 매일 실행이 본인 DM으로 보냅니다.

## 구성
- `src/slack_notify.py`: 발행본(data/published/날짜.json)으로 TOP 3 본문과 댓글 3개를 지금과 같은 형식으로 보내고,
  data/feedback.json 의 messages[날짜]에 main_ts·댓글 ts를 `"via": "ds-news"`와 함께 기록합니다.
  같은 날짜 기록이 있으면 다시 보내지 않습니다. 토큰·채널 ID·슬랙 응답 본문은 로그에 남기지 않습니다.
- `.github/workflows/slack-notify.yml`: 발행 커밋이 main에 올라오면 실행. 저장소 변수
  `DS_NEWS_SLACK_ENABLED`가 `true`일 때만 자동 실행되고, 수동 실행은 기본이 시험 발송(기록 안 함)입니다.

## 필요한 봇 권한
- Bot Token Scope: `chat:write` 하나면 됩니다. 기존 봇 DM 채널로 보내므로 `im:write`는 필요 없습니다.
- 👍/👎 반응은 매일 실행이 사용자 본인 슬랙 연결로 봇 DM을 읽어 셉니다. 봇에 `reactions:read`는 필요 없습니다.
- App Home 의 Messages 탭이 켜져 있어야 DM이 보입니다.

## 사용자 할 일 (순서대로)
1. api.slack.com/apps → ds-news → OAuth & Permissions → Bot Token Scopes에 `chat:write`가 있는지 확인. 없으면 추가하고 Reinstall.
2. 같은 화면의 Bot User OAuth Token(xoxb-로 시작)을 복사. 채팅에는 붙여 넣지 않습니다.
3. GitHub 저장소 Settings → Secrets and variables → Actions → Secrets → New repository secret
   - `DS_NEWS_SLACK_BOT_TOKEN`: 2의 토큰
   - `DS_NEWS_SLACK_CHANNEL`: 봇과의 DM 채널 ID
4. 등록했다고 알려 주면: 이 브랜치를 main에 합치고(자동 실행은 꺼진 상태) 수동 시험 발송을 실행.
5. 시험 발송 확인: 휴대폰·PC에 ds-news 알림이 실제로 떴는지, 댓글 3개가 알림을 추가로 울렸는지 알려 주기.
   (봇 DM의 본문은 알림이 뜹니다. 댓글은 스레드를 팔로우 중이 아니면 보통 따로 울리지 않지만 설정에 따라 다를 수 있습니다.
   여러 번 울리면 댓글을 빼고 한 메시지로 합치는 안으로 바꿉니다.)
6. 전환: 저장소 Variables에 `DS_NEWS_SLACK_ENABLED` = `true` 추가 → 매일 실행 지시문을 아래처럼 바꾸면 끝.

## 매일 실행 지시문 수정안 (전환할 때 반영)
- 발송(Slack) 단계 교체: "저장소에 발행을 푸시하면 GitHub Actions slack-notify가 ds-news 봇 DM으로 TOP 3 알림과 댓글 3개를 보내고
  data/feedback.json 기록을 커밋한다. 이 세션은 슬랙에 직접 보내지 않는다. 푸시 몇 분 뒤 실행 결과와 feedback.json의 오늘 기록을 확인하고,
  실패했을 때만 본인 DM으로 대신 보낸 뒤 이유를 한 줄 보고한다."
- 피드백 읽기 교체: "👍/👎는 feedback.json에 via=ds-news로 기록된 메시지와 그 댓글의 반응만, 봇과의 DM에서 읽는다."
- "발송 뒤 feedback.json 메시지 기록 커밋" 지시는 삭제(Actions가 대신 함).
