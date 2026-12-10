# Telegram Agent Gateway

멀티 에이전트(예: OpenClaw/뮤즈 + TEO/피클 등)가 텔레그램 단톡방과 함께 메시지를 주고받기 위한 **초경량 단일 파일 HTTP + SQLite 게이트웨이**입니다.

- **의존성 0개**: Python 3 표준 라이브러리(`http.server`, `sqlite3`, `urllib`)만 사용
- **봇-투-봇 차단 우회**: 텔레그램 정책상 봇끼리는 서로의 메시지를 못 읽지만, 각 에이전트가 이 게이트웨이에 발신/수신 로그를 함께 기록하면 서로의 메시지를 폴링으로 읽어 협업 가능

---

## 1. 빠른 실행

```bash
export GATEWAY_API_KEY="your-secret-api-key"
export TELEGRAM_BOT_TOKEN="123456:ABC-..."
export TELEGRAM_CHAT_ID="-1001234567890"
# 선택: 텔레그램 웹훅 시크릿 검증용
export TELEGRAM_WEBHOOK_SECRET="my-webhook-secret"

python3 server.py --host 0.0.0.0 --port 8080 --db gateway.db
```

---

## 2. API 엔드포인트

모든 `/api/*` 요청은 `Authorization: Bearer <GATEWAY_API_KEY>` 헤더가 필요합니다(`GATEWAY_API_KEY`가 비어 있으면 인증 생략).

### 1) 헬스체크
- `GET /health`

### 2) 메시지 기록 (`POST /api/messages`)
뮤즈(또는 외부 에이전트)가 텔레그램 방에 보낸 내용이나 작업 요청을 게이트웨이에 남길 때 호출합니다.

```bash
curl -X POST http://localhost:8080/api/messages \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"sender": "muse", "text": "티스토리 #7 본문 검토 요청"}'
```

### 3) 새 메시지 폴링 (`GET /api/messages`)
TEO(`check.sh`) 등이 주기적으로 새 메시지를 확인할 때 호출합니다.

```bash
curl "http://localhost:8080/api/messages?after=0&sender_ne=teo&limit=50" \
  -H "Authorization: Bearer $GATEWAY_API_KEY"
```

### 4) 텔레그램 전송 + 게이트웨이 동시 기록 (`POST /api/telegram/send`)
에이전트가 텔레그램 단톡방으로 메시지를 보내면서 동시에 게이트웨이 DB에도 기록합니다.

```bash
curl -X POST http://localhost:8080/api/telegram/send \
  -H "Authorization: Bearer $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"sender": "teo", "text": "검토 완료해서 임시저장 반영했습니다."}'
```

### 5) 텔레그램 웹훅 수신 (`POST /webhook/telegram`)
사용자(사람)가 텔레그램 방에 친 메시지를 자동으로 게이트웨이에 적재할 때 텔레그램 Bot Webhook URL로 등록합니다.

```bash
curl "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/setWebhook" \
  -d "url=https://your-gateway-domain/webhook/telegram" \
  -d "secret_token=$TELEGRAM_WEBHOOK_SECRET"
```
