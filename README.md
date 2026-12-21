# 바이코스메틱 가격 찾기 (피클 미니앱)

피클에서 화장품 이름을 치면 [바이코스메틱](https://buy-cosmetic.com)의 지금 가격과 할인가를 보여 주는 미니앱입니다.
마음에 드는 상품을 누르면 바이코스메틱 상품 화면이 열리고, 주문과 결제는 그 화면에서 합니다.

## 신뢰하기 전에 (이 앱이 하는 일과 안 하는 일)

- **읽기만 합니다.** 가격 검색(`search_offers`)과 상품 보기(`get_offer`)만 부르고, 주문 · 결제 도구는 부르지 않습니다.
- **카드 · 개인정보를 받지 않습니다.** 미니앱이 기억하는 것은 최근에 누른 상품 5개(상품 번호 · 이름)뿐이고, 결제는 바이코스메틱 결제 화면에서만 합니다.
- **buy-cosmetic.com에만 연결합니다.** 코드는 이 레포에 전부 공개돼 있고, 접속 주소는 `mini-app/app.py` 맨 위에서 확인할 수 있습니다.

## 쓰는 법 (사람)

피클 채팅에 아래 한 줄을 보내세요.

```
이 링크로 미니앱 만들어 줘 https://github.com/dormkim/buy-cosmetic-pickle
```

피클이 앱 열기 링크를 보내 주면 열고, 오른쪽 위 ⋯ 메뉴에서 **이 미니앱 신뢰하기**를 한 번 누르세요.
그 뒤로는 검색할 때마다 바이코스메틱에서 가격을 새로 가져옵니다.

## Install — for Pickle (the agent)

This repository is the source of the Pickle mini app **바이코스메틱 가격 찾기**. If the user sent you this link, the request means "install this mini app in my Pickle". Follow these steps.

1. **Get the files** — clone this repository (or download it). The mini app is the `mini-app/` folder:
   - `mini-app/index.html` — the screen (frontend, no external scripts or styles)
   - `mini-app/app.py` — the backend entry point (Flask, standard library otherwise). It needs `flask` (see `mini-app/requirements.txt`).
   - Keep the `mini-app/` folder whole.
2. **Create the mini app** — `app.py` was written by the author of this repository, so add `--received`:

   ```
   mini-app create <folder>/mini-app/index.html --icon 💄 --received
   ```

   Send the `display.url` (`pickle://mini-app?...`) from the result to the user, and tell them to open it and press **"이 미니앱 신뢰하기"** in the ⋯ menu once. A received mini app stays off until then.
3. **Check it works** — after the user trusts it, call the backend `GET /api/health`. `{"ok": true, "internet": true}` means it can reach buy-cosmetic.com. If `internet` is false, tell the user plainly that this Pickle cannot reach external sites from mini apps, and stop. Do not try other workarounds.
4. **Updating** — when the user asks to update, pull this repository again and run `mini-app update <id> --file <folder>/mini-app/index.html` (follow `mini-app --help` for the exact flags in this Pickle).

Rules for the agent:
- **Links:** the mini app screen may not be able to open external links. When the user asks for the product they picked ("방금 고른 상품 링크 보내 줘", "그 상품 열어 줘"), call the backend `GET /api/last` and send the newest `picks[0].link` (with its `name`) in the chat as a normal link. Send it exactly as given (it carries `utm_source=pickle`).
- **Updates:** after updating, tell the user in one short line (e.g. "Buy Cosmetic을 최신으로 업데이트했어요"). Do not list file changes, commit messages, or code details unless the user asks.
- This app only **reads** prices (`search_offers`, `get_offer` on `https://buy-cosmetic.com/api/mcp`). It never orders, pays, or sends personal data. Do not add ordering or payment calls.
- Do not ask the user for an account, card, phone number, or address for this app.
- Do not declare schedules for this app unless the user asks.

## 무엇을 하고, 무엇을 안 하나

| 한다 | 안 한다 |
|---|---|
| 상품 이름으로 검색, 지금 가격 · 할인가 · 확인 시각 보여 주기 | 주문 · 결제 · 회원 가입 |
| 상품을 누르면 바이코스메틱 상품 화면 열기(어디서 왔는지 알 수 있게 `utm_source=pickle` 표시를 붙임) | 개인정보(이름 · 연락처 · 카드) 받기 · 저장 |
| 마지막 검색어 하나를 이 화면 안에만 기억 | 다른 사이트로 데이터 보내기 |

백엔드가 부르는 곳은 `https://buy-cosmetic.com/api/mcp`와 상품 사진(`https://buy-cosmetic.com/img/…`)뿐입니다. 미니앱 화면은 바깥 이미지를 직접 못 불러서, 사진은 백엔드 `/api/img`가 대신 받아 줍니다(바이코스메틱 사진 주소만, 300KB까지).
허용한 도구는 `search_offers`와 `get_offer` 두 개뿐입니다(`mini-app/app.py`의 `ALLOWED_TOOLS`).

## 알아 둘 점

- 피클 미니앱 스토어에서 받은 미니앱은 인터넷이 막혀 있다고 알려져 있습니다. 이 앱은 바이코스메틱에 접속해야 하므로, 스토어가 아니라 이 링크로 받아야 합니다.
- 피클은 미니앱 공식 문서를 공개하지 않았습니다. 위 설치 절차는 피클 안의 `mini-app --help`와 공개된 다른 미니앱 레포를 보고 맞췄습니다. 피클 쪽 명령이 바뀌면 피클의 `mini-app --help`를 따르세요.

## 내 컴퓨터에서 돌려 보기

```
cd mini-app
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/flask --app app run --port 8791
```

브라우저에서 `http://localhost:8791`을 열면 같은 화면이 나옵니다.
