# Nyx × Live2D 表情與動作串接規格指南

> **適用對象**：Nyx 內建 Web 舞台（通用 Cubism 3/4 模型熱切換）與獨立開發之 Live2D 前端渲染專案  
> **對應 Nyx 版本**：FastAPI + WebSocket 串流事件流（`src/nyx/web/app.py`、`src/nyx/live2d/`、`static/index.html`）

---

## 零、快速上手：Cubism SDK 取得與通用模型熱切換

Nyx 支援**即插即用的通用 Cubism 3/4 模型熱切換**，無需修改任何程式碼即可將自己的 Live2D 模型套用至任意角色。

### 1. 取得 `live2dcubismcore.min.js`（開源必讀）

`live2dcubismcore.min.js` 為 Live2D Inc. 的專有核心執行期（Cubism SDK for Web Core），受 Live2D 專有授權規範：

1. 前往 Live2D 官方下載頁：[Live2D Cubism SDK for Web](https://www.live2d.com/en/sdk/download/web/)。
2. 解壓後取出 `Core/live2dcubismcore.min.js`。
3. 放入下列任一路徑（Nyx 後端與前端皆會自動偵測）：
   - `static/live2d/lib/live2dcubismcore.min.js`（預設路徑）
   - `static/live2d/live2dcubismcore.min.js`

> **優雅降級**：若尚未放置 `live2dcubismcore.min.js` 或沒有任何模型資料夾，Nyx 會自動以靜默剪影／純文字模式運行，不影響任何聊天、記憶或語音功能；`GET /api/capabilities` 的 `live2d.sdk_present` 會回報 `false`。

### 2. 放入任意 Cubism 3/4 模型資料夾

將你的模型資料夾（需包含 `*.model3.json`、`.moc3`、貼圖與選填的 `.exp3.json` / `.motion3.json`）放入：

```text
static/live2d/models/<model_id>/
```

- `<model_id>` 僅允許英數字、底線 `_`、連字號 `-` 與單點 `.`（嚴格禁止 `..` 或路徑穿越字元）。
- 放置後無需重啟後端：打開 Web 設定頁 → **「Live2D 模型與動作」** 分頁 → 點擊 **「重新掃描」** 即可即時偵測。

### 3. 在 UI 配對表情、動作群組與構圖微調

在設定頁 **「Live2D 模型與動作」** 分頁中：
1. 選擇目標角色與套用的 `<model_id>`。
2. 點擊偵測到的表情或動作群組按鈕即可在舞台 **「即時試播」**。
3. 可點擊 **「自動配對」** 依大小寫與常見別名自動對應 Nyx 情緒（`neutral` / `happy` / `sad` / `angry` / `surprised` / `thinking` / `idle` 與角色自訂情緒），或手動以 `group:index` 綁定各動作群組。
4. 拖動 **縮放（`0.5x ~ 2.5x`）**、**水平偏移（`-50% ~ +50%`）** 與 **垂直偏移（`-50% ~ +50%`）** 滑桿微調構圖（以容器寬高相對比例儲存，跨桌面／手機直屏皆不跑版），亦可一鍵 **「重設構圖」**。
5. 點擊 **「儲存並即時套用」** 即持久化至 `data/llm_ops.db` 的 `live2d_bindings` 表並熱切換舞台模型；點擊 **「重設預設」** 則恢復角色卡 `[live2d]` 預設值。

### 4. Live2D 模型與綁定 REST API

| 端點 | 說明 |
| :--- | :--- |
| `GET /api/live2d/models` | 即時掃描 `static/live2d/models/`，回傳 `sdk_present` 與各模型之 `model_id`、`model_url`、`expressions`、`motions`、`lip_sync_params`、`eye_blink_params` |
| `GET /api/live2d/bindings/{character_id}` | 取得該角色目前的模型、表情／動作映射與構圖設定 |
| `PUT /api/live2d/bindings/{character_id}` | 驗證並持久化模型綁定與構圖微調，同時回傳合併後的最新 `emotion_profile` |
| `DELETE /api/live2d/bindings/{character_id}` | 刪除自訂綁定，重設回角色卡預設設定 |
| `GET /api/characters/{character_id}/emotion-profile` | 合併 `live2d_bindings` 與模型實際資產下發 SSOT 配方（若目標模型不存在回傳 `model_url: null` 與 `live2d_enabled: false`） |

---

## 一、串接總覽與情緒識別機制

Nyx **不依賴額外情感分類模型**，而是由 LLM 依據角色卡白名單內嵌 `[EMO:TAG]`，再由後端狀態機 `SpeechStreamChunker` 即時解析、剝離並透過 WebSocket 推送結構化事件：

1. **跨 Chunk 安全解析**：即使 LLM 串流把 `[EMO:SIGH]` 切成多個碎片，後端都會安全緩衝並轉成標準化小寫 `emotion`（如 `"sigh"`）。
2. **表情切換自動分句**：若角色在一輪回覆中改變情緒，後端會先送出前一句，再以新 `chunk` 推送新 `emotion`，確保 Live2D 表情與字幕／語音不錯位。
3. **工具執行可視化**：當角色上網查詢、看天氣或檢查 NAS 時，後端會推送 `tool_status` 事件，可直接觸發「思考／查詢中」動作。

---

## 二、WebSocket 事件流與 Live2D 狀態機對照

### 1. 連線位址與對話請求
- **連線**：`ws://<nyx-host>:<port>/ws/chat/{character_id}`（`kuro` / `haruka` / `rin`）
- **送出訊息**：
  ```json
  { "text": "幫我查一下明天台北天氣", "incognito": false }
  ```
- **查詢角色清單**：`GET /api/characters`（取得 `character_id`、`name`、`tagline`）

### 2. 事件對應 Live2D 行為表

| 事件 `type` | 關鍵欄位 | 建議 Live2D 狀態機行為 |
| :--- | :--- | :--- |
| `tool_status` (`start`) | `tool_name`, `summary` | 切換至 **Thinking / Checking** 動作（例如托腮、看螢幕、思考表情） |
| `tool_status` (`end`) | `tool_name`, `duration_ms` | 結束工具動畫，準備承接回覆 |
| `ttft` | `ttft_ms` | 首字已產生；若仍在思考動作則平滑收尾，準備進入說話狀態 |
| `chunk` | `text`, `emotion` | **核心驅動事件**：切換表情（僅當 `emotion !== null`）並播放說話動作／口型 |
| `done` | `session_id`, `total_ms` | 生成結束；待最後一句語音（或文字節奏）播完後，延遲 `1.5~3s` 平滑回到 **Idle**（呼吸／自然眨眼） |
| `error` | `message` | 停止說話動畫與口型，安全回到 **Idle** |

---

## 三、關鍵規則：`emotion: null` 與安全 Fallback

> **這是最容易踩坑的細節，請務必遵守：**

Nyx 的分句器在送出第 1 個 `chunk` 後會清空內部暫存情緒，因此**同一輪回覆若只有開頭出現 `[EMO:...]`，後續分句的 `emotion` 欄位會是 `null`**。

- `chunk.emotion !== null`：查表切換對應表情（若不在映射表中，fallback 至 `neutral`）。
- `chunk.emotion === null`：**不要重置成 `neutral`！請維持當前正在顯示的表情不變**，直到收到下一個非空 `emotion` 或整輪播完進入 Idle。

---

## 四、三角色情緒白名單與 Live2D 映射建議

每個角色在 `characters/*.toml` 都有專屬情緒集合，建議為每個角色建立獨立的 `emotionMap`：

### 1. 黑曜 `kuro`（冷靜吐槽型）
| `emotion` 值 | 情緒語意 | 建議 Live2D 表情／動作設計 |
| :--- | :--- | :--- |
| `neutral` | 冷靜待機（預設） | 平靜眼神、自然呼吸眨眼 |
| `sigh` | 嘆氣無奈 | 微微垂眼、輕微呼氣肩膀下沉 |
| `smirk` | 壞笑／調侃 | 單邊嘴角上揚、挑眉 |
| `deadpan` | 無語／死魚眼 | 半瞇眼、平嘴、微側頭 |
| `slight_smile` | 難得的淺笑肯定 | 柔和嘴角微揚、眼神放鬆 |
| `serious` | 認真專注 | 眉頭微皺、身體微傾、眼神直視 |

### 2. 晴香 `haruka`（溫柔日常型）
| `emotion` 值 | 情緒語意 | 建議 Live2D 表情／動作設計 |
| :--- | :--- | :--- |
| `neutral` | 溫和待機（預設） | 柔和目光、自然微笑 |
| `warm_smile` | 溫暖微笑 | 彎眼笑、微微歪頭 |
| `happy` | 開心雀躍 | 亮眼大笑、輕快點頭或小幅度晃動 |
| `worried` | 擔心關心 | 八字眉、微張嘴、身體微前傾 |
| `shy` | 害羞臉紅 | 臉頰紅暈、眼神微閃躲 |
| `gentle` | 溫柔安撫 | 柔眼輕笑、緩慢點頭 |

### 3. 凜 `rin`（活潑損友型）
| `emotion` 值 | 情緒語意 | 建議 Live2D 表情／動作設計 |
| :--- | :--- | :--- |
| `neutral` | 輕鬆待機（預設） | 精神飽滿的待機姿勢 |
| `grin` | 得意咧嘴笑 | 露齒笑、自信抬頭 |
| `excited` | 超興奮 | 星星眼／亮眼、大幅度活力動作 |
| `teasing` | 調皮吐槽 | 瞇眼笑、歪頭帶點捉弄感 |
| `shocked` | 驚訝誇張 | 睜大眼、張嘴、微微後仰 |
| `laugh` | 哈哈大笑 | 閉眼笑、肩膀輕微抖動 |

---

## 五、與 TTS 播放及口型同步（LipSync）的對齊建議

1. **表情切換要綁定「播放時間點」，不要綁定「WebSocket 收到時間點」**
   - 若有接 TTS：把 `{ text, emotion }` 放進與 TTS 共用的播放佇列，**等該句音訊真正開始播放（`audio.onplay`）時**才呼叫 Live2D 切換 `emotion`，避免第 1 句還在唸、表情就先跳到第 3 句。
2. **有 TTS 時的口型同步（推薦 Web Audio API）**
   - 將播放中的 `AudioNode` 接上 `AnalyserNode`，在 `requestAnimationFrame` 中計算即時 RMS 音量，經平滑濾波（Lerp）映射到 Live2D 的 `ParamMouthOpenY`（`0.0 ~ 1.0`），完全零後端額外開銷。
3. **無 TTS（夜間卸載純文字降級模式）的優雅回退**
   - 依 `chunk.text.length` 估算簡短說話動畫時間（例如每字 `80~120ms`，上限 `3s`），播完即關閉口型並回到 Idle。

---

## 六、前端串接狀態機參考骨架（JavaScript）

```js
class Live2DEmotionController {
  constructor(applyExpression, playMotion, setIdle) {
    this.applyExpression = applyExpression; // (charId, emo) => void
    this.playMotion = playMotion;           // (charId, motionName) => void
    this.setIdle = setIdle;                 // (charId) => void
    this.currentEmotion = "neutral";
    this.idleTimer = null;
  }

  onEvent(charId, msg) {
    clearTimeout(this.idleTimer);

    if (msg.type === "tool_status") {
      if (msg.status === "start") this.playMotion(charId, "thinking");
      return;
    }

    if (msg.type === "chunk") {
      // emotion 為 null 時保持前一個表情不變
      if (msg.emotion) {
        this.currentEmotion = msg.emotion;
        this.applyExpression(charId, this.currentEmotion);
      }
      // 若無 TTS，可在此觸發短暫文字說話動畫；若有 TTS，請改在該句 audio.onplay 時觸發
      return;
    }

    if (msg.type === "done" || msg.type === "error") {
      this.idleTimer = setTimeout(() => {
        this.currentEmotion = "neutral";
        this.setIdle(charId);
      }, 2500);
    }
  }
}
```

---

## 七、測試用長短句事件序列（可直接 Mock 驗證表情切換與延續）

### A. 短句範例（5 組，測單次表情切換與回 Idle）

```json
[
  {
    "character_id": "kuro",
    "events": [
      { "type": "ttft", "ttft_ms": 510.2 },
      {
        "type": "chunk",
        "text": "總算搞定了，算你還有點耐心。",
        "raw_text": "[EMO:SLIGHT_SMILE] 總算搞定了，算你還有點耐心。",
        "emotion": "slight_smile"
      },
      { "type": "done", "session_id": 1, "ttft_ms": 510.2, "first_chunk_ms": 680.5, "total_ms": 740.0 }
    ]
  },
  {
    "character_id": "haruka",
    "events": [
      { "type": "ttft", "ttft_ms": 480.0 },
      {
        "type": "chunk",
        "text": "早安呀，昨晚有睡好嗎？",
        "raw_text": "[EMO:WARM_SMILE] 早安呀，昨晚有睡好嗎？",
        "emotion": "warm_smile"
      },
      { "type": "done", "session_id": 2, "ttft_ms": 480.0, "first_chunk_ms": 620.1, "total_ms": 690.3 }
    ]
  },
  {
    "character_id": "rin",
    "events": [
      { "type": "ttft", "ttft_ms": 455.8 },
      {
        "type": "chunk",
        "text": "蛤？你又熬夜打電動喔！",
        "raw_text": "[EMO:TEASING] 蛤？你又熬夜打電動喔！",
        "emotion": "teasing"
      },
      { "type": "done", "session_id": 3, "ttft_ms": 455.8, "first_chunk_ms": 601.4, "total_ms": 650.0 }
    ]
  },
  {
    "character_id": "kuro",
    "events": [
      { "type": "ttft", "ttft_ms": 530.1 },
      {
        "type": "chunk",
        "text": "行吧，這鍋我陪你一起看。",
        "raw_text": "[EMO:SIGH] 行吧，這鍋我陪你一起看。",
        "emotion": "sigh"
      },
      { "type": "done", "session_id": 1, "ttft_ms": 530.1, "first_chunk_ms": 695.0, "total_ms": 720.4 }
    ]
  },
  {
    "character_id": "haruka",
    "events": [
      { "type": "ttft", "ttft_ms": 495.3 },
      {
        "type": "chunk",
        "text": "謝謝你還記得我喜歡抹茶呢。",
        "raw_text": "[EMO:SHY] 謝謝你還記得我喜歡抹茶呢。",
        "emotion": "shy"
      },
      { "type": "done", "session_id": 2, "ttft_ms": 495.3, "first_chunk_ms": 640.2, "total_ms": 705.9 }
    ]
  }
]
```

### B. 長句範例（5 組，測 `emotion: null` 表情維持、中途二段切表情與工具思考動畫）

```json
[
  {
    "name": "長句 1（kuro：sigh 觸發後，第 2、3 句 emotion=null 必須維持 sigh 不閃回 neutral）",
    "character_id": "kuro",
    "events": [
      { "type": "ttft", "ttft_ms": 540.0 },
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
      },
      { "type": "done", "session_id": 1, "ttft_ms": 540.0, "first_chunk_ms": 780.0, "total_ms": 1620.0 }
    ]
  },
  {
    "name": "長句 2（haruka：表情二段切換 worried -> gentle，第 3 句延續 gentle）",
    "character_id": "haruka",
    "events": [
      { "type": "ttft", "ttft_ms": 505.0 },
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
      },
      { "type": "done", "session_id": 2, "ttft_ms": 505.0, "first_chunk_ms": 740.0, "total_ms": 1750.0 }
    ]
  },
  {
    "name": "長句 3（rin：含 tool_status 思考動畫 -> excited 三段連發）",
    "character_id": "rin",
    "events": [
      {
        "type": "tool_status",
        "status": "start",
        "tool_name": "get_weather",
        "call_id": "call_1",
        "risk_level": "read_only",
        "duration_ms": null,
        "summary": "查詢週末台北天氣"
      },
      {
        "type": "tool_status",
        "status": "end",
        "tool_name": "get_weather",
        "call_id": "call_1",
        "risk_level": "read_only",
        "duration_ms": 412.5,
        "summary": "查詢週末台北天氣完成"
      },
      { "type": "ttft", "ttft_ms": 960.0 },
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
      },
      { "type": "done", "session_id": 3, "ttft_ms": 960.0, "first_chunk_ms": 1180.0, "total_ms": 2110.0 }
    ]
  },
  {
    "name": "長句 4（kuro：deadpan -> serious 表情轉折 + 含技術數字）",
    "character_id": "kuro",
    "events": [
      { "type": "ttft", "ttft_ms": 590.0 },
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
      },
      { "type": "done", "session_id": 1, "ttft_ms": 590.0, "first_chunk_ms": 830.0, "total_ms": 1890.0 }
    ]
  },
  {
    "name": "長句 5（rin：laugh 開場四段長輸出，測長時間表情延續與結尾回歸 Idle）",
    "character_id": "rin",
    "events": [
      { "type": "ttft", "ttft_ms": 520.0 },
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
      },
      { "type": "done", "session_id": 3, "ttft_ms": 520.0, "first_chunk_ms": 760.0, "total_ms": 2240.0 }
    ]
  }
]
```
