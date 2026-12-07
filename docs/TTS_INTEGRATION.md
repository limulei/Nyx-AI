# Nyx × TTS 語音合成串接規格指南

> **適用對象**：獨立開發之 TTS 語音合成專案（如 GPT-SoVITS 或其他輕量本機 TTS 服務）  
> **對應 Nyx 版本**：FastAPI + WebSocket 分句串流（`src/nyx/web/app.py`、`src/nyx/llm/streaming.py`）  
> **目標部署環境**：Debian 13 NAS（Intel i3-8100 / 16GB RAM）

---

## 一、部署資源與錯峰降級原則

在 NAS 環境中，Nyx 整體 Docker 記憶體預算控制在 **6 GB** 內，TTS 服務定位如下：

- **記憶體上限**：建議 `mem_limit: 2g`。
- **錯峰排程（白天常駐／夜間卸載）**：TTS 容器與資料蒐集側車共用 `2 GB` 額度；夜間卸載期間，Nyx 前端／後端會偵測 TTS 不可用並**自動降級為純文字模式**，不影響文字對話。
- **CPU 友好原則**：i3-8100 無獨立 GPU（或採低負載推論），請採用**單佇列依序合成 + 預取下一句**策略，避免同時併發多句導致 CPU 滿載與首句延遲飆升。

---

## 二、Nyx 分句推送來源（WebSocket 協定）

Nyx 透過 WebSocket 即時切句並推送已清理乾淨的文字單元，TTS 端（或前端音訊協調層）直接消費即可。

### 1. 連線端點
```text
ws://<nyx-host>:<port>/ws/chat/{character_id}
```
目前內建角色 `character_id`：`kuro`、`haruka`、`rin`。

### 2. 送出對話請求（Client → Nyx）
```json
{
  "text": "剛剛終於把那個卡了兩天的 Bug 修掉了！",
  "incognito": false
}
```
> 連線保活：發送 `{"type": "ping"}`，Nyx 回傳 `{"type": "pong"}`。

### 3. Nyx 推送事件流（Nyx → Client）

| `type` | 說明 | TTS 端建議處理 |
| :--- | :--- | :--- |
| `ttft` | LLM 首字到達（`ttft_ms`） | 可選：預熱音訊播放上下文（`AudioContext.resume()`） |
| `tool_status` | 角色執行外部工具（`status`: `start` / `end`） | 忽略（不需發聲） |
| `chunk` | **核心分句事件**：包含可直接合成的純文字與情緒標籤 | **推入 TTS 合成佇列**，保留順序與 `emotion` |
| `done` | 本輪回覆結束（含延遲統計 `ttft_ms`、`first_chunk_ms`、`total_ms`） | 標記本輪句尾，等待佇列最後一句播完即可 |
| `error` | 本輪錯誤（`message`） | 停止並清空當前未完成的播放狀態 |

### 4. `chunk` 事件欄位說明
```json
{
  "type": "chunk",
  "text": "總算搞定了，算你還有點耐心。",
  "raw_text": "[EMO:SLIGHT_SMILE] 總算搞定了，算你還有點耐心。",
  "emotion": "slight_smile"
}
```

- **`text`**（TTS 必用）：已完成清理的純文字——**已剝離 `[EMO:...]` 標籤**、已折疊多餘換行、不會切斷小數點（如 `3.13`）與千分位數字（如 `1,000`）。
- **`raw_text`**：含原始 `[EMO:...]` 標籤的文字，僅供除錯／存檔，**不要送給 TTS 唸出**。
- **`emotion`**（選用，用於參考音訊／語氣風格切換）：統一為小寫字串（如 `"slight_smile"`），若為 **`null`** 代表本句延續同一輪上一個分句的情緒（若該輪第一句即為 `null`，則 fallback 為 `"neutral"`）。

### 5. Nyx 內建切句特性（`SpeechStreamChunker`）
TTS 專案不需自行重新斷句，Nyx 端已針對低首句延遲做好最佳化：
- **首句加速**：第 1 句軟切門檻 `first_chunk_soft_max = 15` 字（遇到 `，、；,;：` 即提前切出，讓 TTS 盡快開口）。
- **後續連貫**：第 2 句起軟切門檻 `soft_max_chars = 25` 字。
- **防過碎保護**：最短句長 `min_chars = 6` 字（過短感嘆詞如「蛤？」會自動併入下一句，避免 TTS 產生爆音或怪異尾音）。
- **情緒轉折自動切句**：若 LLM 在回覆中途切換 `[EMO:...]`，Nyx 會先送出前一句，避免同一段語音夾雜兩種情緒。

---

## 三、角色音色與情緒標籤對照表

所有 `emotion` 值皆為小寫英文，建議每個角色在 TTS 端配置一組「預設參考音訊（`neutral`）」與數組「情緒參考音訊（未配置的情緒自動回退至 `neutral`）」：

| `character_id` | 角色名稱 | 聲音氣質定位 | 合法 `emotion` 清單（小寫） |
| :--- | :--- | :--- | :--- |
| `kuro` | 黑曜 (Kuro) | 冷靜理性、簡潔俐落的吐槽系男聲／中性低音 | `neutral`, `sigh`, `smirk`, `deadpan`, `slight_smile`, `serious` |
| `haruka` | 晴香 (Haruka) | 柔和溫暖、貼近日常的溫柔女聲 | `neutral`, `warm_smile`, `happy`, `worried`, `shy`, `gentle` |
| `rin` | 凜 (Rin) | 精力充沛、輕快有節奏感的活潑女聲 | `neutral`, `grin`, `excited`, `teasing`, `shocked`, `laugh` |

> **容錯規則**：若收到不在上表的未知 `emotion` 或 `null`（且無前句情緒），一律安全回退到該角色的 `neutral`。

---

## 四、官方 RVC-Boss/GPT-SoVITS（`api_v2.py`）主對接與 OpenAI 相容備援

Nyx 內建四種 TTS Provider（`gpt_sovits` / `genie` / `openai_compat` / `disabled`），並支援透過 `FallbackTTSProvider` 在主引擎離線或單句失敗時自動無縫切換至備援引擎（`openai_compat`），雙雙離線時則自動降級純文字不中斷對話。

### 1. 啟動官方 GPT-SoVITS `api_v2.py`

在官方 [RVC-Boss/GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) 專案根目錄執行：

```bash
python api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml
```

> 若 Nyx 跑在 Docker 容器而 GPT-SoVITS 跑在宿主機或另一台主機，請將 `-a` 改為實際內部網卡位址（如 `0.0.0.0` 或內網 IP），並在 `.env` 填入對應 `TTS_BASE_URL`。

Nyx `GPTSoVITSProvider` 與官方 `api_v2.py` 的端點對應如下：

| 動作 | 官方端點 | Nyx 行為 |
| :--- | :--- | :--- |
| 探活 | `GET /openapi.json` | 強制 IPv4、10 秒快取；HTTP `200` 即視為 `online=True` |
| 角色預熱 | `GET /set_gpt_weights?weights_path=...`<br>`GET /set_sovits_weights?weights_path=...` | 僅在與上次載入路徑不同時依序呼叫（自動去重）；兩者皆留空時走 **Zero-Shot 模式** 直接回傳成功 |
| 單句合成 | `POST /tts` | `asyncio.Lock` 單佇列序列化呼叫，固定 `media_type="wav"`、`streaming_mode=false`，並以標準庫 `wave` 計算 `duration_ms` 與 `rtf` |

### 2. 角色卡 `[voice.gpt_sovits]` 設定與 `ref_audio_path` 路徑規則

在 `characters/<character_id>.toml` 的 `[voice]` 下方新增選填的 `[voice.gpt_sovits]` 與各情緒槽位 `[voice.gpt_sovits.slots.<slot>]`：

```toml
[voice]
enabled = true
default_slot = "calm"
language = "zh"
temperature = 0.7
top_k = 8
top_p = 0.85
speed = 1.0

[voice.gpt_sovits]
# 留空代表 Zero-Shot 模式（沿用 tts_infer.yaml 啟動時載入的預設模型）
gpt_weights_path = "GPT_weights_v2/kuro-e15.ckpt"
sovits_weights_path = "SoVITS_weights_v2/kuro_e8_s240.pth"
text_lang = "zh"
prompt_lang = "zh"
text_split_method = "cut5"
repetition_penalty = 1.35

[voice.gpt_sovits.slots.neutral]
ref_audio_path = "refs/kuro/neutral.wav"
prompt_text = "這段參考音對應的完整逐字稿。"
prompt_lang = "zh"

[voice.gpt_sovits.slots.calm]
ref_audio_path = "refs/kuro/calm.wav"
prompt_text = "平靜語氣參考音的完整逐字稿。"

[voice.gpt_sovits.slots.tease]
ref_audio_path = "refs/kuro/tease.wav"
prompt_text = "微帶吐槽語氣參考音的完整逐字稿。"
```

**`ref_audio_path` 路徑規則（重要）**：
- `ref_audio_path`（以及 `gpt_weights_path` / `sovits_weights_path`）皆是交由 **GPT-SoVITS `api_v2.py` 進程自行開啟的路徑**，因此必須以 **GPT-SoVITS 所在機器／容器的工作目錄或絕對路徑** 為準（而非 Nyx 容器內路徑）。
- 槽位查找順序：`request.tts_slot` → `neutral` → `default` → `voice.default_slot` → `[voice.gpt_sovits].ref_audio_path`。若完全未設定有效 `ref_audio_path`，Nyx 會直接回傳 `failure_reason="missing_ref_audio"`（不發無效 HTTP 請求，並於啟用備援時自動改走備援 Provider）。

### 3. `.env` / `.env.secrets` 與 `openai_compat` 自動備援設定

在 `.env` 設定（非機密）：

```env
TTS_ENABLED=true
TTS_PROVIDER=gpt_sovits
TTS_BASE_URL=http://127.0.0.1:9880

# 啟用 OpenAI 相容自動備援（主 GPT-SoVITS 離線、夜間卸載或單句 400 失敗時自動接手）
TTS_FALLBACK_PROVIDER=openai_compat
# 備援端點（例如官方 OpenAI https://api.openai.com/v1 或本機 Kokoro-FastAPI http://127.0.0.1:8880/v1）
TTS_OPENAI_BASE_URL=https://api.openai.com/v1
TTS_OPENAI_MODEL=tts-1
TTS_OPENAI_VOICE=alloy
# 僅填寫 .env.secrets 中的變數名稱，嚴禁在 .env 填入真實金鑰
TTS_OPENAI_API_KEY_REF=OPENAI_API_KEY
```

在 `.env.secrets` 填入對應金鑰（若使用免 Key 的本機 OpenAI 相容服務可留空）：

```env
OPENAI_API_KEY=你的真實金鑰
```

狀態觀測：
- `GET /api/tts/status` 與 `GET /api/capabilities`（`tts` 欄位）會即時回傳 `provider`、`fallback_provider` 與 `fallback_active`（當主引擎離線並已由備援接手時為 `true`）。

### 4. 相容既有 Genie-TTS 側車（`TTS_PROVIDER=genie`）

若仍使用既有 Genie-TTS 輕量側車，僅需將 `.env` 設為 `TTS_PROVIDER=genie` 與 `TTS_BASE_URL=http://127.0.0.1:8810`，並維持以下兩個側車端點即可完整相容：
- `GET /health`：HTTP `200 OK` 回傳 `{"status": "ok", "loaded_characters": [...]}`；夜間卸載回傳 `503`。
- `POST /tts`：接收 `{"character_id", "text", "emotion", "tts_slot", "format": "wav", "stream": false}` 並回傳 `audio/wav`。

---

## 五、播放佇列與打斷（Barge-in）規範

1. **嚴格保序**：每收到一個 `chunk` 立即發起合成（可限制同時最多 1~2 個請求），但**播放必須嚴格按照 `chunk` 抵達順序**。
2. **情緒繼承**：維護變數 `currentEmotion = "neutral"`；收到新 `chunk` 時：
   ```text
   if chunk.emotion is not null:
       currentEmotion = chunk.emotion
   送給 TTS 的 emotion = currentEmotion
   ```
   收到 `done` 或開啟新對話輪次時可重置或保留至下一輪首句覆寫。
3. **打斷與切換角色**：使用者在語音尚未播完前送出新訊息、點擊開新視窗或切換角色時，立即 `AbortController.abort()` 取消未完成的 TTS 請求、清空播放佇列並停止當前音訊。

---

## 六、測試用長短句範例（可直接作為 Mock 輸入）

### A. 短句範例（5 組，單輪 1 個 `chunk`）

```json
[
  {
    "character_id": "kuro",
    "chunks": [
      {
        "type": "chunk",
        "text": "總算搞定了，算你還有點耐心。",
        "raw_text": "[EMO:SLIGHT_SMILE] 總算搞定了，算你還有點耐心。",
        "emotion": "slight_smile"
      }
    ]
  },
  {
    "character_id": "haruka",
    "chunks": [
      {
        "type": "chunk",
        "text": "早安呀，昨晚有睡好嗎？",
        "raw_text": "[EMO:WARM_SMILE] 早安呀，昨晚有睡好嗎？",
        "emotion": "warm_smile"
      }
    ]
  },
  {
    "character_id": "rin",
    "chunks": [
      {
        "type": "chunk",
        "text": "蛤？你又熬夜打電動喔！",
        "raw_text": "[EMO:TEASING] 蛤？你又熬夜打電動喔！",
        "emotion": "teasing"
      }
    ]
  },
  {
    "character_id": "kuro",
    "chunks": [
      {
        "type": "chunk",
        "text": "行吧，這鍋我陪你一起看。",
        "raw_text": "[EMO:SIGH] 行吧，這鍋我陪你一起看。",
        "emotion": "sigh"
      }
    ]
  },
  {
    "character_id": "haruka",
    "chunks": [
      {
        "type": "chunk",
        "text": "謝謝你還記得我喜歡抹茶呢。",
        "raw_text": "[EMO:SHY] 謝謝你還記得我喜歡抹茶呢。",
        "emotion": "shy"
      }
    ]
  }
]
```

### B. 長句範例（5 組，模擬真實多段串流、數字保護與中途切情緒）

```json
[
  {
    "name": "長句 1（kuro：首句加速 + 後續沿用 emotion=null）",
    "character_id": "kuro",
    "chunks": [
      {
        "type": "chunk",
        "text": "恭喜，你又成功幫拖延症刷新了個人紀錄。",
        "raw_text": "[EMO:SIGH] 恭喜，你又成功幫拖延症刷新了個人紀錄。",
        "emotion": "sigh"
      },
      {
        "type": "chunk",
        "text": "算了，先挑最簡單的那份開頭寫十分鐘，",
        "raw_text": "算了，先挑最簡單的那份開頭寫十分鐘，",
        "emotion": null
      },
      {
        "type": "chunk",
        "text": "別再盯著空白頁面發呆了。",
        "raw_text": "別再盯著空白頁面發呆了。",
        "emotion": null
      }
    ]
  },
  {
    "name": "長句 2（haruka：中途從 worried 切換至 gentle）",
    "character_id": "haruka",
    "chunks": [
      {
        "type": "chunk",
        "text": "辛苦你了，忙到這麼晚一定又累又餓吧。",
        "raw_text": "[EMO:WORRIED] 辛苦你了，忙到這麼晚一定又累又餓吧。",
        "emotion": "worried"
      },
      {
        "type": "chunk",
        "text": "先去洗個熱水澡放鬆一下，",
        "raw_text": "[EMO:GENTLE] 先去洗個熱水澡放鬆一下，",
        "emotion": "gentle"
      },
      {
        "type": "chunk",
        "text": "晚點想聊什麼或單純發呆，我都在這裡陪你。",
        "raw_text": "晚點想聊什麼或單純發呆，我都在這裡陪你。",
        "emotion": null
      }
    ]
  },
  {
    "name": "長句 3（rin：強標點多句連續合成與無縫銜接）",
    "character_id": "rin",
    "chunks": [
      {
        "type": "chunk",
        "text": "喔喔終於肯出門曬太陽了！",
        "raw_text": "[EMO:EXCITED] 喔喔終於肯出門曬太陽了！",
        "emotion": "excited"
      },
      {
        "type": "chunk",
        "text": "想走吃爆夜市路線，還是去海邊吹風放空？",
        "raw_text": "想走吃爆夜市路線，還是去海邊吹風放空？",
        "emotion": null
      },
      {
        "type": "chunk",
        "text": "你選一個，我直接幫你排個不會踩雷的半日行程！",
        "raw_text": "你選一個，我直接幫你排個不會踩雷的半日行程！",
        "emotion": null
      }
    ]
  },
  {
    "name": "長句 4（kuro：含中英混排、小數點 3.13 與千分位 1,024 + 情緒轉折）",
    "character_id": "kuro",
    "chunks": [
      {
        "type": "chunk",
        "text": "聽起來很熱血，前提是你打算這週都不用睡覺。",
        "raw_text": "[EMO:DEADPAN] 聽起來很熱血，前提是你打算這週都不用睡覺。",
        "emotion": "deadpan"
      },
      {
        "type": "chunk",
        "text": "Python 3.13 跟記憶體 1,024 MB 的限制都還在，",
        "raw_text": "[EMO:SERIOUS] Python 3.13 跟記憶體 1,024 MB 的限制都還在，",
        "emotion": "serious"
      },
      {
        "type": "chunk",
        "text": "先跟我說說，現在這個版本到底哪個痛點非改不可？",
        "raw_text": "先跟我說說，現在這個版本到底哪個痛點非改不可？",
        "emotion": null
      }
    ]
  },
  {
    "name": "長句 5（rin：連續弱標點軟切四段，測長句佇列穩定度）",
    "character_id": "rin",
    "chunks": [
      {
        "type": "chunk",
        "text": "等等，這句台詞我是不是上個月也聽過一次？",
        "raw_text": "[EMO:LAUGH] 等等，這句台詞我是不是上個月也聽過一次？",
        "emotion": "laugh"
      },
      {
        "type": "chunk",
        "text": "好啦，既然你這次這麼認真敢立 Flag，",
        "raw_text": "好啦，既然你這次這麼認真敢立 Flag，",
        "emotion": null
      },
      {
        "type": "chunk",
        "text": "明天早上六點半沒看到你打卡的話，",
        "raw_text": "明天早上六點半沒看到你打卡的話，",
        "emotion": null
      },
      {
        "type": "chunk",
        "text": "我可是會把這段截圖下來笑你整整一週喔！",
        "raw_text": "我可是會把這段截圖下來笑你整整一週喔！",
        "emotion": null
      }
    ]
  }
]
```
