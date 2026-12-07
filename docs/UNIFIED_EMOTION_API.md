# Nyx 統一情緒與語音表現架構規格書（Unified Emotion & Voice API）

> **文件狀態**：架構定案（Draft v1.0）  
> **適用專案**：`Nyx`（主後端與 Web UI）、`LIVE_2D`（前端表現引擎，對齊 `EMOTION_ARCHITECTURE.md`）、`Genie-TTS`（ONNX GPT-SoVITS 語音側車）  
> **部署目標**：Debian 13 NAS（i3-8100 / 16GB RAM，本專案 Docker 總預算 6GB：`nyx` 2GB、TTS 側車 2GB 白天常駐／夜間卸載）

---

## 一、架構總覽與核心決策

本規格書定義 **LLM → Nyx → Live2D ＋ Genie-TTS** 的統一情緒控制面與多角色擴充架構，核心目標是在嚴守 NAS 輕量化與 2GB TTS 記憶體預算的前提下，做到：
1. **多角色零改碼擴充**：新增第 4、5 位角色只需新增 1 份角色卡 `.toml` 與對應資產檔（ONNX 權重＋預處理參考音），Nyx、Live2D 與 TTS 三端自動生效。
2. **音色穩定、情緒靈活**：將 LLM 語意標籤與底層聲學槽位解耦，配合段內切句轉折、二次響度對齊與 Web Audio 無縫拼接，兼顧低首句延遲（TTFA）與自然聽感。
3. **極致容錯與夜間降級**：TTS 容器離線、夜間卸載或角色未配置語音時，自動平滑降級為純文字＋Live2D 文字模擬口型，絕不阻塞對話。

### 1.1 已定案的六大架構決策

| 決策維度 | 定案方案 | 設計理由 |
| :--- | :--- | :--- |
| **多角色詞彙與映射** | **雙層映射**（角色專屬 LLM 標籤 → 共享核心情緒／TTS 參考音槽位） | 保留各角色獨特語氣（如 `SMIRK`、`DEADPAN`），同時讓相近情緒共用 4～6 支參考音，壓低素材製作成本。 |
| **LLM 段內標記規範** | **開放段內自然轉折（單則最多 1～2 次）＋極簡 `[EMO:TAG]` 語法** | 避免複雜語法導致模型格式飄移；JSON 事件預留可選 `intensity` / `motion` 供未來擴充或由配方表自動推導。 |
| **多角色 TTS 模型策略** | **主機訓練專屬 ONNX 權重 ＋ NAS 單槽駐留（LRU=1）熱切換** | 兼顧微調＋v2Pro 鎖音色的高穩定度與 NAS 2GB 記憶體上限；切角色時靜默預熱、自動卸載舊權重。 |
| **段內拼接與同步管線** | **逐句串流 ＋ 後端單句響度對齊 ＋ 前端 Web Audio 時間軸排程** | 保住低首句延遲，同時由 Web Audio 精準執行 15～30ms Crossfade、動態停頓、選配換氣音疊加與 Live2D 毫秒對齊。 |
| **設定單一來源（SSOT）** | **全域預設情緒表 ＋ 角色卡 `characters/<id>.toml` 統一入口** | Nyx 啟動時合併並驗證，透過 REST API 下發 Live2D 配方給前端、後端直讀語音設定呼叫 TTS。 |
| **事件流與音訊傳遞** | **WS 文字／情緒即時先推 ＋ 音訊非同步補推短效 HTTP URL** | 文字顯示 0 延遲、不塞爆 WebSocket 幀、易於打斷（cancel）與逾時降級。 |

### 1.2 端到端資料流架構

```mermaid
flowchart LR
    subgraph PC["主機端（離線準備）"]
        Train["微調角色 ONNX 權重"]
        Prep["FFmpeg 參考音拉齊\n(-18/-20 LUFS + 80Hz HPF + 去靜音)"]
    end

    subgraph Nyx["Nyx 主後端 (FastAPI, 2GB)"]
        SSOT["SSOT 載入器\n(_emotions_default.toml + characters/*.toml)"]
        LLM["LLM 串流\n([EMO:TAG] 段內轉折)"]
        Chunker["SpeechStreamChunker\n(切句 / chunk_id / pause_ms / transition)"]
        Resolver["EmotionResolver\n(解析 Live2D 配方 + TTS 槽位)"]
        AudioCache["短效音訊快取\n(GET /api/tts/audio/{id})"]
        WS["WS /ws/chat/{character_id}"]
    end

    subgraph TTS["Genie-TTS 側車 (Docker 內部網路, 2GB)"]
        LRU["SingleSlotModelManager (LRU=1)"]
        Infer["ONNX 推論 (temp 0.6~0.8, top_k 5~10)"]
        Post["單句後處理 (去靜音 + 輕量響度對齊)"]
    end

    subgraph FE["前端 (Web UI + Live2D Core)"]
        ProfileAPI["GET /api/characters/{id}/emotion-profile"]
        WebAudio["Web Audio 排程播放器\n(Crossfade 15~30ms + 動態停頓 + 換氣疊加)"]
        Adapter["NyxLive2DAdapter\n(4 層 VAD/AU 引擎 + RMS 口型)"]
    end

    Train --> LRU
    Prep --> LRU
    SSOT --> ProfileAPI
    SSOT --> Resolver
    LLM --> Chunker
    Chunker --> Resolver
    Resolver -->|"1. 即時推 chunk"| WS
    Resolver -->|"2. 非同步合成"| Infer
    LRU --> Infer --> Post --> AudioCache
    Post -->|"3. 推 audio_ready"| WS
    ProfileAPI --> Adapter
    WS --> WebAudio
    WS -->|"無 TTS / 降級 / tool_status / ttft"| Adapter
    AudioCache --> WebAudio
    WebAudio -->|"開播瞬間 applySpeechChunk + RMS"| Adapter
```

---

## 二、多角色情緒單一來源（SSOT）與雙層映射

### 2.1 雙層映射概念

為了讓每個角色「文字像自己、表情夠細膩、聲音不飄移且好擴充」，將情緒拆為兩層：

1. **表現語意層（Role-Specific LLM Tags）**：寫在各角色卡 `allowed_tags`，保留角色個性（例如黑曜有 `SMIRK`、`DEADPAN`，晴香有 `WARM_SMILE`、`WORRIED`，凜有 `TEASING`、`GRIN`）。
2. **底層執行層（Live2D Recipe & TTS Acoustic Slot）**：
   - **Live2D 配方**：繼承全域預設表（`characters/_emotions_default.toml`），角色卡只需填寫差異覆寫（如 `expression`、`motion`、`vad`、`attack_speed`、`au_delta`）。
   - **TTS 聲學槽位（`tts_slot`）**：每個角色僅需準備 **4～6 段同錄音環境的參考音**（例如 `calm`、`happy`、`sad`、`angry`、`surprised`、`tease`），多個細微語意標籤可映射至同一個聲學槽位（例如黑曜的 `NEUTRAL` 與 `DEADPAN` 皆可指向 `calm`，或各自擁有獨立參考音）。

### 2.2 安全降級鏈（絕不拋錯、不中斷串流）

當 LLM 偶爾輸出未定義標籤（例如拼錯或腦補出 `[EMO:ANNOYED]`），統一由 `EmotionResolver` 依下列順序解析：

1. **角色專屬映射**（`characters/<id>.toml` → `[emotion.mappings.<tag>]`）
2. **全域核心配方**（`characters/_emotions_default.toml` → `[recipes.<tag>]`）
3. **全域別名對照表**（`characters/_emotions_default.toml` → `[aliases]`，例如 `annoyed -> angry`、`cheerful -> happy`）
4. **最終安全兜底**：該角色的 `neutral` 基線與 `voice.default_slot`（通常為 `calm`）

### 2.3 全域預設情緒表 Schema（`characters/_emotions_default.toml`）

```toml
# 全域共享情緒配方與別名降級表（所有角色自動繼承，角色卡可覆寫）

[defaults]
idle_reset_delay_ms = 2200
motion_cooldown_ms = 3500
default_tts_slot = "calm"

# 動態停頓預設毫秒數（供 SpeechStreamChunker 與前端排程參考）
[pause_rules]
weak_punct_ms = 175          # 逗號、頓號等弱切點（建議 150~200ms）
strong_punct_ms = 320        # 句號、問號、驚嘆號（建議 280~350ms）
emotion_shift_ms = 380       # 段內情緒切換或劇烈反轉（建議 320~450ms）
crossfade_ms = 22            # 前端 Web Audio 跨句淡入淡出（建議 15~30ms）

# 全域別名對照（小寫比對）
[aliases]
normal = "neutral"
calm = "neutral"
joy = "happy"
smile = "happy"
annoyed = "angry"
mad = "angry"
upset = "sad"
depressed = "sad"
embarrassed = "shy"
blush = "shy"
surprise = "surprised"
amazed = "surprised"
think = "thinking"

# 全域標準核心配方（供 Live2D 繼承與未知角色降級）
[recipes.neutral]
expression = ""              # 空字串代表 null（不強制覆寫預設表情）
motion = ""
vad = [0.0, 0.0, 0.0]
attack_speed = 1.0
tts_slot = "calm"
au_delta = {}

[recipes.happy]
expression = "happy"
motion = "nod"
vad = [0.80, 0.50, 0.15]
attack_speed = 1.2
tts_slot = "happy"
au_delta = { ParamAngleY = 3.0 }

[recipes.sad]
expression = "sad"
motion = ""
vad = [-0.50, -0.35, -0.30]
attack_speed = 0.8
tts_slot = "sad"
au_delta = { ParamAngleY = -4.0, ParamBodyAngleY = -2.0 }

[recipes.angry]
expression = "angry"
motion = ""
vad = [-0.65, 0.70, 0.55]
attack_speed = 1.4
tts_slot = "angry"
au_delta = { ParamBrowLAngle = -0.35, ParamBrowRAngle = -0.35 }

[recipes.surprised]
expression = "surprised"
motion = ""
vad = [0.05, 0.85, -0.30]
attack_speed = 1.8
tts_slot = "surprised"
au_delta = { ParamAngleY = 4.0, ParamBodyAngleY = -3.0 }

[recipes.shy]
expression = "shy"
motion = ""
vad = [0.30, 0.35, -0.55]
attack_speed = 1.0
tts_slot = "shy"
au_delta = { ParamEyeBallX = -0.30, ParamAngleZ = -5.0 }

[recipes.thinking]
expression = "thinking"
motion = ""
vad = [-0.05, 0.15, 0.30]
attack_speed = 1.0
tts_slot = "calm"
au_delta = { ParamBrowLAngle = -0.20, ParamBrowRAngle = -0.20 }
```

### 2.4 角色卡擴充 Schema 範例（以 `characters/kuro.toml` 為例）

在既有人設欄位之上，新增選填的 `[live2d]`、`[voice]` 與 `[emotion.mappings.*]` 區塊（向下完全相容舊版角色卡；未填 `[voice]` 的角色會自動以純文字模式運作）：

```toml
# ...（既有 character_id, name, tagline, persona, speaking_rules 維持不變）...

[emotion]
enabled = true
allowed_tags = ["NEUTRAL", "SIGH", "SMIRK", "DEADPAN", "SLIGHT_SMILE", "SERIOUS"]
rule = """
每則回覆開頭必須加上符合當下情緒的表情標籤，格式為 [EMO:標籤名]（例如 [EMO:SIGH]）。
若語氣在自然標點處有明顯轉折，可於句中補上新標籤（單則回覆最多切換 1～2 次，切勿每句亂切）。
標籤名僅限使用 allowed_tags 中列出的項目，且不要對標籤做任何解釋。
"""

# 角色專屬 Live2D 設定（基線氣質與模型路徑）
[live2d]
model_id = "v0_4"
baseline_vad = [0.00, -0.10, 0.20]

# 角色專屬情緒雙層映射（LLM 標籤 -> Live2D 配方 + TTS 槽位）
[emotion.mappings.neutral]
inherits = "neutral"
tts_slot = "calm"
vad = [0.00, -0.10, 0.20]

[emotion.mappings.sigh]
inherits = "sad"
tts_slot = "sigh"
vad = [-0.35, -0.45, -0.20]
attack_speed = 0.75
au_delta = { ParamAngleY = -5.0, ParamBodyAngleY = -2.0, ParamEyeLOpen = -0.22, ParamEyeROpen = -0.22 }

[emotion.mappings.smirk]
expression = ""
tts_slot = "tease"
vad = [0.35, 0.15, 0.65]
attack_speed = 1.15
au_delta = { ParamMouthForm = 0.55, ParamEyeLSmile = 0.30, ParamEyeRSmile = 0.15, ParamBrowLAngle = 0.35, ParamBrowRY = 0.28, ParamAngleZ = -6.0 }

[emotion.mappings.deadpan]
expression = ""
tts_slot = "calm"            # 與 neutral 共用同一個冷靜參考音，減少素材維護
vad = [-0.15, -0.50, 0.10]
attack_speed = 0.9
au_delta = { ParamEyeLOpen = -0.35, ParamEyeROpen = -0.35, ParamMouthForm = -0.20, ParamAngleZ = 5.0 }

[emotion.mappings.slight_smile]
expression = ""
tts_slot = "warm"
vad = [0.35, -0.10, 0.20]
attack_speed = 0.85
au_delta = { ParamMouthForm = 0.45, ParamEyeLSmile = 0.35, ParamEyeRSmile = 0.35, ParamAngleZ = 2.5 }

[emotion.mappings.serious]
inherits = "thinking"
tts_slot = "serious"
vad = [-0.05, 0.25, 0.50]
attack_speed = 1.1
au_delta = { ParamBrowLAngle = -0.25, ParamBrowRAngle = -0.25, ParamBodyAngleY = 2.5 }

# 角色專屬 Genie-TTS 語音設定（選填；未配置則自動降級純文字）
[voice]
enabled = true
model_dir = "kuro"           # 對應 NAS 掛載點 /voices/kuro/
default_slot = "calm"
language = "zh"
target_lufs = -18.0          # 輸出端二次響度對齊目標（保留部分動態差異）
temperature = 0.7            # 保守採樣，建議 0.6~0.8 防隨機抽風
top_k = 8                    # 建議 5~10
top_p = 0.85
speed = 1.0

# 4~6 個同錄音來源、已標準化的參考音槽位
[voice.slots.calm]
ref_audio = "refs/calm.wav"
ref_text = "算了，先把最簡單的那份開頭寫十分鐘，別再盯著空白頁面發呆了。"

[voice.slots.sigh]
ref_audio = "refs/sigh.wav"
ref_text = "恭喜，你又成功幫拖延症刷新了個人紀錄。"

[voice.slots.tease]
ref_audio = "refs/tease.wav"
ref_text = "聽起來很熱血，前提是你打算這週都不用睡覺。"

[voice.slots.warm]
ref_audio = "refs/warm.wav"
ref_text = "總算搞定了，算你還有點耐心，記得補上測試。"

[voice.slots.serious]
ref_audio = "refs/serious.wav"
ref_text = "先別急著重寫，跟我說說現在這個版本到底哪個痛點非改不可。"

# 選配：3~5 段極輕微換氣／嘆氣過渡素材（僅在情緒劇烈轉折時隨機抽 1 段低音量疊加）
[voice.breath]
enabled = true
gain_db = -20.0
clips = [
  "breaths/inhale_short_1.wav",
  "breaths/inhale_short_2.wav",
  "breaths/soft_sigh_1.wav",
]
```

### 2.5 NAS 語音資產目錄規劃

在 Debian NAS 上統一掛載至 `nyx` 與 `genie-tts` 容器（`genie-tts` 唯讀掛載即可）：

```text
/srv/docker/appdata/nyx/voices/
├── kuro/
│   ├── model/                 # 主機訓練好的角色專屬 ONNX 權重（GPT / SoVITS / v2Pro SV）
│   ├── refs/                  # 4~6 段已 FFmpeg 標準化的參考音（calm.wav, sigh.wav, ...）
│   └── breaths/               # 3~5 段隨機換氣／氣音素材（選配）
├── haruka/
│   ├── model/
│   ├── refs/
│   └── breaths/
└── rin/
    ├── model/
    ├── refs/
    └── breaths/
```

---

## 三、段內情緒轉折與 `SpeechStreamChunker` 升級規格

既有 `src/nyx/llm/streaming.py` 的 `SpeechStreamChunker` 已會在 `[EMO:...]` 切換時提前吐出前一句。為了驅動 Web Audio 動態停頓與換氣音疊加，需將 `SpeechChunk` 擴充如下：

```python
@dataclass(frozen=True, slots=True)
class SpeechChunk:
    chunk_id: int                          # 單輪對話內由 1 遞增之序號
    text: str                              # 剝離標籤後交給 TTS 與顯示的乾淨文字
    raw_text: str                          # 保留原始文字（寫庫／除錯用）
    emotion: str | None = None             # 本句顯式切換之標籤（小寫）；無切換時為 None
    effective_emotion: str = "neutral"     # 繼承前一句後，本句實際套用的有效情緒（供 TTS 選參考音）
    boundary_kind: Literal["weak", "strong", "emotion_shift", "final"] = "strong"
    pause_after_ms: int = 320              # 建議本句播完後的微靜音時長
    transition: Literal["none", "soft", "sharp_shift"] = "none"
```

### 3.1 `emotion` vs `effective_emotion` 重要區分

- **`emotion`（給 Live2D）**：維持 [EMOTION_ARCHITECTURE.md](file:///d:/CODE/LIVE_2D/EMOTION_ARCHITECTURE.md) 規範——若該句沒有新 `[EMO]` 標籤，必須送 `null`，嚴禁重置表情或重複觸發 `motion`。
- **`effective_emotion`（給 Genie-TTS）**：即使該句沒有新標籤，TTS 仍需知道要拿哪一支參考音來合成，因此後端內部沿用上一句的 `effective_emotion`（首句若無標籤則為 `neutral`）。

### 3.2 動態停頓與情緒劇烈轉折判定規則

後端可依前後句的 `VAD` 距離 $\Delta \text{VAD} = \sqrt{(V_2 - V_1)^2 + (A_2 - A_1)^2}$ 自動判定轉折強度：

| 切分情境 | `boundary_kind` | `pause_after_ms` | `transition` | 前端表現 |
| :--- | :--- | :---: | :--- | :--- |
| 長句弱標點切分（`，、；`） | `weak` | `150 ~ 200` | `none` | 僅 Crossfade + 短氣口 |
| 一般句末標點（`。！？`） | `strong` | `280 ~ 350` | `none` | Crossfade + 自然句間停頓 |
| 句中溫和情緒切換（$\Delta \text{VAD} < 0.7$） | `emotion_shift` | `280 ~ 350` | `soft` | Crossfade + 停頓，不疊換氣 |
| 句中劇烈情緒反轉（$\Delta \text{VAD} \ge 0.7$） | `emotion_shift` | `350 ~ 450` | `sharp_shift` | Crossfade + 較長停頓 + **隨機低音量換氣音疊加** |
| 整則回覆最後一句 | `final` | `0` | `none` | 播畢後交由 Live2D `idleResetDelayMs` 自然衰減 |

---

## 四、統一 API 與 WebSocket 事件契約

### 4.1 REST API（Nyx 提供給前端與 Live2D）

| Method & Path | 用途 | 關鍵回傳欄位 |
| :--- | :--- | :--- |
| `GET /api/characters` | 取得角色列表（向下相容擴充） | `character_id`, `name`, `tagline`, `has_voice`, `has_live2d`, `allowed_emotions` |
| `GET /api/characters/{character_id}/emotion-profile` | 下發單一角色完整 Live2D 配方與氣音列表（SSOT） | `character_id`, `model_id`, `baseline_vad`, `idle_reset_delay_ms`, `motion_cooldown_ms`, `recipes`（已合併全域＋角色覆寫）, `aliases`, `voice_enabled`, `breath_urls` |
| `POST /api/tts/preload/{character_id}` | 前端切換角色時靜默預熱 TTS 單槽權重 | `status` (`"loaded"` / `"loading"` / `"disabled"` / `"offline"`), `loaded_character_id` |
| `GET /api/tts/status` | 查詢 TTS 側車即時狀態（供設定頁與降級判斷） | `online`, `loaded_character_id`, `night_mode_unloaded`, `queue_depth` |
| `GET /api/tts/audio/{audio_id}` | 讀取單句合成音訊（短效記憶體快取，TTL 60s） | `200 OK` (`audio/wav`，帶 `Cache-Control: no-store`) |

### 4.2 WebSocket `/ws/chat/{character_id}` 統一事件流

完全向下相容既有事件（`tool_status`、`ttft`、`chunk`、`done`、`error`），並新增 `audio_ready` 與 `tts_fallback`：

#### 1. `chunk`（文字與情緒先推，0 延遲呈現）
```json
{
  "type": "chunk",
  "turn_id": "t_8f3a12",
  "chunk_id": 1,
  "text": "剛剛都還好好的，",
  "emotion": "neutral",
  "tts_expected": true,
  "pause_after_ms": 175,
  "transition": "none",
  "intensity": null,
  "motion": null
}
```
> **對齊規則**：當 `tts_expected === true` 時，前端僅將文字追加到氣泡中，**不可在此刻切換 Live2D 表情**，必須等待該 `chunk_id` 的 `audio_ready` 實際開播瞬間才呼叫 `live2d.applySpeechChunk()`。

#### 2. `audio_ready`（背景 TTS 合成與單句響度對齊完成後推送）
```json
{
  "type": "audio_ready",
  "turn_id": "t_8f3a12",
  "chunk_id": 1,
  "audio_url": "/api/tts/audio/a_91bc4e",
  "duration_ms": 1420,
  "emotion": "neutral",
  "pause_after_ms": 380,
  "transition": "sharp_shift",
  "breath_url": "/api/tts/breath/kuro/inhale_short_2.wav"
}
```

#### 3. `tts_fallback`（TTS 離線、夜間卸載、單句逾時或合成失敗）
```json
{
  "type": "tts_fallback",
  "turn_id": "t_8f3a12",
  "chunk_id": 1,
  "reason": "offline"
}
```
> 前端收到 `tts_fallback` 時，立即將該 `chunk_id` 退回 Live2D 無 TTS 文字口型模式（`live2d.handleNyxEvent(chunk)`），整場對話不卡死。

#### 4. 打斷與取消機制（Interrupt / Barge-in）
- 當使用者在上一輪語音尚未播完時發送新訊息，或主動點擊停止，前端立即停止並清空舊 `turn_id` 的 Web Audio 排程佇列；
- Nyx 後端收到新回合請求時，自動取消該 `character_id` 舊 `turn_id` 尚未送出的 TTS 合成任務，避免無效佔用 NAS CPU。

---

## 五、Genie-TTS 側車服務設計（NAS 2GB 單槽 LRU=1）

### 5.1 Docker 拓樸與排程資源共用

- 與 `nyx` 透過內部網路 `nyx_internal` 通訊（**不對外開埠**），Nyx 透過環境變數 `TTS_BASE_URL=http://genie-tts:8001` 呼叫。
- 記憶體上限固定 `mem_limit: 2g`，僅掛載唯讀 `/voices`。
- 夜間排程（例如每日 `02:00 ~ 07:30` 或與資料蒐集側車錯峰時）可透過排程呼叫 `/v1/models/unload` 釋放 RAM 或直接停止容器；Nyx 健康檢查偵測不可達時（快取 10 秒防頻繁逾時），直接於 `chunk` 送出 `tts_expected: false`。

### 5.2 單槽權重熱切換（`SingleSlotModelManager`）

- 記憶體內**嚴格僅駐留 1 組角色 ONNX 權重**（`loaded_character_id`）。
- 使用單一 `asyncio.Lock` 序列化模型載入／卸載與推論（i3-8100 CPU 推論併發無助加速反而拉高延遲與峰值 RAM）：
  1. 若請求的 `character_id == loaded_character_id`：直接推論。
  2. 若不同：先釋放舊 `InferenceSession` 與參考音快取 → 呼叫 `gc.collect()` → 載入新角色 `/voices/<id>/model/` 權重 → 更新 `loaded_character_id`。
- 前端切換角色時呼叫 `POST /api/tts/preload/{character_id}`，後端非同步轉發給 `/v1/models/load`，在使用者輸入訊息前即完成 1～2 秒熱切換。

### 5.3 側車內部 HTTP API 契約

| 端點 | 請求／回應重點 |
| :--- | :--- |
| `GET /health` | `{ "status": "ok", "loaded_character_id": "kuro", "memory_mb": 1120 }` |
| `POST /v1/models/load` | Body: `{ "character_id": "haruka", "model_dir": "/voices/haruka/model" }` |
| `POST /v1/models/unload` | 釋放目前駐留權重並 `gc.collect()` |
| `POST /v1/synthesize` | Body: `{ "character_id", "text", "language", "ref_audio_path", "ref_text", "temperature", "top_k", "top_p", "speed", "target_lufs" }` → 回傳已裁去多餘頭尾靜音、完成單句輕量響度對齊之 WAV bytes + `X-Audio-Duration-Ms` Header |

### 5.4 後端單句後處理規範（音色穩定關鍵）

Genie-TTS 合成單句後，在回傳給 Nyx 之前執行極輕量 DSP（純 NumPy / SciPy，無需額外啟動子進程）：
1. **頭尾靜音裁剪**：保留前後約 `20ms` 緩衝，避免裁掉子音或氣音起頭，同時消除模型隨機產生的 300ms+ 空白尾巴。
2. **輕量二次響度對齊（Soft RMS/LUFS Normalization）**：將單句響度往 `target_lufs`（如 `-18 LUFS`）拉近約 `70%`（而非硬壓成死平板），並加上 `-1.0 dBFS` 峰值限幅（Limiter），既防止激動句突然爆音，又保留情緒起伏的自然動態。
3. **單句頭尾微淡入淡出（5ms Micro-fade）**：防止單獨播放時波形非零點截斷產生爆音。

---

## 六、前端 Web Audio 無縫拼接與 Live2D 同步狀態機

### 6.1 時序圖（文字先出、語音排程、表情毫秒對齊）

```mermaid
sequenceDiagram
    participant Nyx as Nyx Backend
    participant TTS as Genie-TTS (LRU=1)
    participant FE as Frontend Queue (Web Audio)
    participant L2D as NyxLive2DAdapter

    Nyx->>FE: WS chunk #1 ("剛剛都還好好的，", emo="neutral", tts_expected=true)
    Note over FE: 立即渲染文字氣泡，暫不切 Live2D 表情
    Nyx->>TTS: POST /v1/synthesize (chunk #1, slot="calm")

    Nyx->>FE: WS chunk #2 ("你怎麼突然這樣說？", emo="angry", tts_expected=true)
    Note over FE: 立即渲染文字氣泡
    Nyx->>TTS: POST /v1/synthesize (chunk #2, slot="angry")

    TTS-->>Nyx: WAV #1 (響度已對齊)
    Nyx->>FE: WS audio_ready #1 (audio_url, pause_after_ms=380, transition="sharp_shift", breath_url)
    FE->>FE: decodeAudioData(#1) → 排程於 t0 開播
    FE->>L2D: 於 t0 呼叫 applySpeechChunk({ text: #1, emotion: "neutral" }) + 接通 RMS

    TTS-->>Nyx: WAV #2 (響度已對齊)
    Nyx->>FE: WS audio_ready #2 (audio_url, pause_after_ms=0, transition="none")
    FE->>FE: 排程於 t1 = t0 + dur1 + 380ms - 22ms(Crossfade)
    Note over FE: 於停頓區疊加低音量隨機換氣音 (-20dB)
    FE->>L2D: 於 t1 呼叫 applySpeechChunk({ text: #2, emotion: "angry" })
```

### 6.2 Web Audio 排程關鍵細節

1. **嚴格序號排序**：前端維護 `Map<chunk_id, AudioBuffer>` 與 `nextPlayChunkId = 1`，即使偶發後句先合成完，也必定依序播放，絕不亂序插隊。
2. **15～30ms Crossfade**：當 `pause_after_ms == 0`（無縫續接）或跨句交界處，透過 `GainNode.gain.linearRampToValueAtTime` 執行 `22ms` 淡出／淡入，徹底消除接縫 Pop/Click。
3. **動態停頓與隨機換氣疊加**：
   - 下一句起始時間 `nextStart = prevEnd + (pause_after_ms / 1000)`。
   - 若 `transition === "sharp_shift"` 且角色有配置 `breath_urls`，在 `prevEnd + 40ms` 處以 `-20dB` 獨立 `GainNode` 疊加隨機抽出的短氣音（絕不連兩次抽到同一段）。
4. **Live2D 口型與表情同步**：
   - 所有語音 `GainNode` 匯流至單一 `AnalyserNode`（換氣音不進 `AnalyserNode`，避免沒開口說話卻動嘴），直接餵給 `NyxLive2DAdapter` 計算 RMS 驅動口型與說話頭部微動。
   - 整輪最後一句播完且已收到 WS `done` 後，才通知 `NyxLive2DAdapter` 啟動 `idleResetDelayMs`（預設 `2200ms`）平滑衰減回該角色基線 VAD。
5. **無 TTS 降級一致性**：若 `tts_expected === false` 或收到 `tts_fallback`，直接呼叫 `live2d.handleNyxEvent(chunk)`，無縫退回 Live2D 內建文字長度估算口型。

---

## 七、主機端參考音預處理標準與新角色上線 Checklist

### 7.1 參考音錄製與挑選鐵則

- **同源一致**：同一角色的 4～6 段參考音（每段 **5～8 秒**）**必須來自同一支麥克風、同一場錄音環境與相同距離**，嚴禁混用不同混響或 EQ 的素材。
- **字數與標點精準**：`ref_text` 需與參考音實際發音完全一致（包含停頓標點），避免 GPT-SoVITS 音素對齊錯位。

### 7.2 FFmpeg 強制標準化指令（主機端預處理）

所有參考音進 NAS `/voices/<character_id>/refs/` 前，一律執行兩階段或單階段標準化（80Hz 高通濾波切掉低頻雜訊 ＋ 響度壓齊至 `-18 LUFS` ＋ 單聲道 32kHz ＋ 頭尾靜音裁剪）：

```bash
ffmpeg -i raw_ref.wav \
  -af "highpass=f=80,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB:stop_periods=-1:stop_silence=0.1:stop_threshold=-45dB,loudnorm=I=-18:TP=-1.5:LRA=7" \
  -ac 1 -ar 32000 -c:a pcm_s16le \
  refs/calm.wav
```

> **換氣音素材（`breaths/*.wav`）**：準備 3～5 段不同長短（`180 ~ 350ms`）的輕微吸氣或氣音，同樣切 80Hz 高通並去除頭尾長靜音，實際播放音量統一交由角色卡 `voice.breath.gain_db` 控制。

### 7.3 新增第 N 位角色（零改碼 4 步 Checklist）

1. **準備語音資產**：主機微調 ONNX 權重＋以 7.2 指令標準化 4～6 段參考音（＋選配換氣音），複製至 NAS `/srv/docker/appdata/nyx/voices/<new_id>/`。
2. **建立角色卡**：新增 `characters/<new_id>.toml`，填寫人設、`allowed_tags`、`[live2d]` 基線、`[emotion.mappings.*]` 雙層映射與 `[voice]` 槽位。
3. **啟動驗證**：重啟或熱重載 Nyx，Pydantic 自動驗證所有 `allowed_tags` 映射、VAD 範圍與路徑格式。
4. **自動生效**：前端刷新即於選單出現新角色，Live2D 自動載入新配方，切換角色時自動預熱 TTS 單槽權重。

---

## 八、分階段實作藍圖（Phased Milestones）

建議分為四個獨立可驗收的階段推進，每階段皆可單獨測試與合併：

| 階段 | 範圍與交付內容 | 驗收重點 |
| :--- | :--- | :--- |
| **Phase E1：Nyx 統一情緒 SSOT 與切句升級** | 新增 `characters/_emotions_default.toml`、擴充 `CharacterCard` Pydantic 模型（向下相容）、實作 `EmotionResolver`、開放 `GET /api/characters/{id}/emotion-profile`、升級 `SpeechStreamChunker`（`chunk_id`、`effective_emotion`、`pause_after_ms`、`transition`）與更新三張角色卡。 | 全套離線單元測試通過；未開啟 TTS 時既有聊天與前端完全不受影響。 |
| **Phase E2：Live2D 動態配方載入對齊** | 擴充 `LIVE_2D` 的 `NyxLive2DAdapter` 支援 `loadEmotionProfile(profile)`（優先使用 Nyx API 下發配方，離線時自動退回內建 `nyxEmotionRecipes.ts`），並補齊 `tts_expected` 延遲切表情控制。 | 在 Nyx 新增測試用第 4 角色卡，不改 `LIVE_2D` 程式碼即可呈現專屬基線與自訂 AU 表情。 |
| **Phase E3：Genie-TTS 側車容器與 Nyx 串接** | 建置獨立 `genie-tts` Docker 服務（`mem_limit: 2g`、`SingleSlotModelManager` LRU=1、單句去靜音與響度對齊）；Nyx 新增 `TTSClient`、短效音訊快取、`POST /api/tts/preload/{id}`、`GET /api/tts/audio/{id}` 與 WS `audio_ready` / `tts_fallback` 推送。 | 雙角色連續熱切換記憶體峰值穩壓 `< 1.8GB`；手動停止 TTS 容器時 100% 自動無縫降級純文字。 |
| **Phase E4：前端 Web Audio 無縫拼接播放器** | 於 `static/index.html` 實作 Web Audio 時間軸排程佇列（序號排序、15～30ms Crossfade、動態停頓、劇烈轉折隨機換氣音疊加、新訊息立即打斷、匯流 `AnalyserNode` 接 Live2D RMS 口型）。 | 段內情緒轉折無爆音、音量平順、表情切換與開口瞬間精準同步。 |
