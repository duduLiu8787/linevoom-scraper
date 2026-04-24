# linevoom-scraper

[繁體中文](#繁體中文) | [English](#english)

---

## 繁體中文

### 專案簡介

`linevoom-scraper` 是一個以 Python + Playwright 實作的單次執行（one-shot）腳本，用於抓取
指定 LINE VOOM 使用者頁面的最新貼文，對新貼文進行元素截圖，並透過 Telegram Bot 推送
至指定聊天。適合以 cron 排程定時執行，達成「有新 VOOM 貼文就收到 Telegram 通知」
的效果。

### 主要功能

- 支援多個 LINE VOOM 目標帳號（以逗號分隔 URL）
- Playwright 無頭 Chromium 自動載入頁面，並處理懶載入（scroll-based lazy loading）
- 自動點開「顯示更多」、展開長文後再截圖，確保截圖內容完整
- 截圖前暫時隱藏 `position: fixed` 頁首，避免 sticky header 蓋住貼文頂部
- 以 `data/seen.json` 記錄已推播的貼文 ID，避免重複通知
- 原子寫入（temp + rename）seen.json，避免程序被中斷導致檔案損毀
- 每次成功推送後立即持久化，單次執行中途失敗不會造成重送
- `--debug` 模式：只做截圖、不送 Telegram、不更新 `seen.json`，方便重複測試
- 日誌時間戳強制使用 UTC+8（台北時間）

### 系統需求

- Python 3.10 以上（程式碼使用了 `|` union 型別語法）
- Playwright 1.58.0 以上，並需安裝 Chromium runtime（如 chromium-1208）
- 可對外連線至 `linevoom.line.me` 與 `api.telegram.org`
- Telegram Bot Token 與目標 Chat ID

### 安裝步驟

```bash
# 1. 取得原始碼
git clone <your-repo-url> linevoom-scraper
cd linevoom-scraper

# 2. 建立虛擬環境並安裝相依套件
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 3. 安裝 Playwright 需要的 Chromium 瀏覽器
playwright install chromium

# 4. 建立設定檔
cp .env.example .env
# 接著編輯 .env，填入 LINE_VOOM_TARGETS、TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID
```

### 設定說明

`.env` 檔放在專案根目錄，由 `python-dotenv` 自動載入。必要變數如下：

| 變數 | 說明 |
|------|------|
| `LINE_VOOM_TARGETS` | 以逗號分隔的 LINE VOOM profile URL，例如 `https://linevoom.line.me/user/_xxxxxxxxxxxxxxxxxxxxx`。可填多個。 |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot 的 API token，由 `@BotFather` 取得。 |
| `TELEGRAM_CHAT_ID` | 接收通知的目標 chat id（可為個人、群組或頻道）。 |

在 `--debug` 模式下 Telegram 相關變數可省略，此時只會產生截圖。

### 使用方式

一次性執行：

```bash
source venv/bin/activate
./scraper.py            # 正常模式：送 Telegram、更新 seen.json
./scraper.py --debug    # 偵錯模式：只截圖，不送訊、不寫 seen.json
./scraper.py -v         # DEBUG log level
```

Cron 範例（每 10 分鐘檢查一次，日誌寫入 `cron.log`）：

```cron
*/10 * * * * cd /home/user/linevoom-scraper && ./venv/bin/python scraper.py >> cron.log 2>&1
```

#### 退出碼

| 退出碼 | 意義 |
|--------|------|
| `0` | 完全成功（或沒有新貼文） |
| `1` | 有貼文處理失敗、或執行過程中發生例外 |
| `2` | 設定不完整（缺少 `LINE_VOOM_TARGETS` 或 Telegram 憑證） |

### 目錄結構

```
linevoom-scraper/
├── scraper.py            # 主入口：解析參數、驅動流程、處理退出碼
├── voom.py               # Playwright 抓取邏輯、捲動觸發懶載入、截圖前處理
├── storage.py            # seen.json 讀寫（atomic write）、台北時區時間戳
├── telegram_client.py    # Telegram Bot sendPhoto HTTP 客戶端
├── requirements.txt      # Python 相依套件
├── .env.example          # 設定範本
├── .gitignore
├── LICENSE               # GPL-3.0 全文
├── README.md
└── data/                 # 執行期產生（自動建立）
    ├── seen.json         # 已看過貼文的 ID 索引
    └── screenshots/      # debug 模式或重試時的截圖暫存
```

### 授權

本專案採用 [GNU General Public License v3.0](./LICENSE) 授權。

---

## English

### Project description

`linevoom-scraper` is a one-shot Python + Playwright script that fetches the latest
posts from designated LINE VOOM user pages, takes an element screenshot of each new
post, and forwards it to a Telegram chat via a bot. It is designed to be driven by
cron so you get a Telegram notification whenever a tracked VOOM account publishes a
new post.

### Features

- Multiple LINE VOOM targets via a comma-separated list of profile URLs
- Headless Chromium via Playwright, with scroll-driven lazy loading
- Automatically clicks the "see more" button and force-expands long posts before
  capturing so screenshots show the full body
- Hides `position: fixed` overlays (the VOOM sticky header) during capture so the
  top of the article is not clipped
- Tracks already-delivered post IDs in `data/seen.json` to avoid duplicate pings
- Atomic writes (temp + rename) prevent `seen.json` corruption on crash
- State is persisted after every successful delivery, so a mid-run crash never
  causes re-sends
- `--debug` mode: take screenshots only, skip Telegram, leave `seen.json` untouched
- Log timestamps are forced to UTC+8 (Taipei time)

### Requirements

- Python 3.10 or newer (the code uses `|` union types)
- Playwright >= 1.58.0 with the Chromium runtime installed (e.g. chromium-1208)
- Network access to `linevoom.line.me` and `api.telegram.org`
- A Telegram Bot token and the destination chat id

### Installation

```bash
# 1. Clone
git clone <your-repo-url> linevoom-scraper
cd linevoom-scraper

# 2. Create a venv and install dependencies
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 3. Install the Chromium runtime Playwright needs
playwright install chromium

# 4. Create your config
cp .env.example .env
# Then edit .env and fill in LINE_VOOM_TARGETS, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
```

### Configuration

`.env` sits in the project root and is auto-loaded by `python-dotenv`. Required
variables:

| Variable | Purpose |
|----------|---------|
| `LINE_VOOM_TARGETS` | Comma-separated LINE VOOM profile URLs, e.g. `https://linevoom.line.me/user/_xxxxxxxxxxxxxxxxxxxxx`. Multiple entries allowed. |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot API token from `@BotFather`. |
| `TELEGRAM_CHAT_ID` | Destination chat id (private, group, or channel). |

In `--debug` mode the Telegram variables may be omitted; only screenshots are
produced.

### Usage

One-shot runs:

```bash
source venv/bin/activate
./scraper.py            # Normal: deliver to Telegram, update seen.json
./scraper.py --debug    # Debug: screenshots only, no Telegram, no state
./scraper.py -v         # DEBUG-level logging
```

Cron example (poll every 10 minutes, append to `cron.log`):

```cron
*/10 * * * * cd /home/user/linevoom-scraper && ./venv/bin/python scraper.py >> cron.log 2>&1
```

#### Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success (or no new posts found) |
| `1` | At least one post failed to process, or an exception occurred |
| `2` | Configuration incomplete (missing `LINE_VOOM_TARGETS` or Telegram credentials) |

### Project structure

```
linevoom-scraper/
├── scraper.py            # Entry point: argparse, orchestration, exit codes
├── voom.py               # Playwright fetching, lazy-load scrolling, screenshot prep
├── storage.py            # seen.json load/save (atomic), Taipei timestamps
├── telegram_client.py    # Minimal sendPhoto HTTP client
├── requirements.txt      # Python dependencies
├── .env.example          # Config template
├── .gitignore
├── LICENSE               # Full GPL-3.0 text
├── README.md
└── data/                 # Created at runtime
    ├── seen.json         # Post IDs already delivered
    └── screenshots/      # Temp / retry image store
```

### License

This project is licensed under the [GNU General Public License v3.0](./LICENSE).
