"""YouTube 零轉碼下載、三層字幕分流、24MB 分級 ASR、滾動摘要翻譯與工具層全離線測試。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nyx.characters import load_characters
from nyx.config import Settings
from nyx.core.chat_service import ChatService
from nyx.core.youtube_pipeline import (
    DEFAULT_TRANSLATION_BATCH_SIZE,
    GROQ_WHISPER_MODEL,
    IMPLICIT_CACHE_MAX_PREFIX_TOKENS,
    IMPLICIT_CACHE_MIN_PREFIX_TOKENS,
    CommandResult,
    SubtitleCue,
    YouTubeDailyQuotaGuard,
    YouTubePipelineService,
    check_auto_english_quality,
    estimate_token_count,
    filter_whisper_hallucinations,
    format_srt,
    parse_pipe_translation_reply,
    parse_srt,
    regroup_words_to_cues,
    sanitize_and_validate_cues,
    split_long_translated_cues,
)
from nyx.llm.base import BaseLLMProvider
from nyx.llm.types import ChatMessage, LLMGenerateOptions, StreamEvent, ToolCall
from nyx.memory import Database, ExternalKnowledgeStore, MediaStore, SessionStore
from nyx.tools import ToolContext, ToolRegistry, create_youtube_tools
from nyx.web.app import create_app


class FakeTranslationLLMProvider(BaseLLMProvider):
    """離線模擬背景翻譯＋摘要 LLM（支援 `id|譯文` 極簡行格式、三軌分流、並發觀察與漏行／越界注入）。"""

    def __init__(
        self,
        *,
        drop_id_once: int | None = None,
        inject_out_of_range_id: int | None = None,
        delay_seconds: float = 0.0,
        service_tier: str = "standard",
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._drop_id_once: int | None = drop_id_once
        self._dropped_done: bool = False
        self._inject_out_of_range_id: int | None = inject_out_of_range_id
        self._delay_seconds: float = delay_seconds
        self._service_tier: str = service_tier
        self._inflight: int = 0
        self.max_concurrency_seen: int = 0

    @property
    def service_tier(self) -> str:
        return self._service_tier

    @property
    def provider_name(self) -> str:
        return "fake_bg"

    @property
    def model_name(self) -> str:
        return "fake-flash-lite"

    @staticmethod
    def _extract_target_ids(user_text: str) -> list[int]:
        # 優先從 `id|原文` 行解析
        inline_ids: list[int] = []
        for raw_line in user_text.splitlines():
            line = raw_line.strip()
            if "|" in line:
                left = line.split("|", 1)[0].strip()
                if left.isdigit():
                    inline_ids.append(int(left))
        if inline_ids:
            return inline_ids

        # 軌道 B：從「第 X～Y 句」或「第 X 句」解析
        m_range = re.search(r"第\s*(\d+)\s*[～~-]\s*(\d+)\s*句", user_text)
        if m_range:
            return list(range(int(m_range.group(1)), int(m_range.group(2)) + 1))
        m_single = re.search(r"第\s*(\d+)\s*句", user_text)
        if m_single:
            return [int(m_single.group(1))]
        return []

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        self._inflight += 1
        if self._inflight > self.max_concurrency_seen:
            self.max_concurrency_seen = self._inflight
        try:
            if self._delay_seconds > 0:
                await asyncio.sleep(self._delay_seconds)
            user_text = messages[-1].text_content if messages else ""
            sys_text = system_instruction or ""
            self.calls.append(
                {
                    "system": sys_text,
                    "user": user_text,
                    "options": options,
                }
            )

            # 軌道 C Pass 1：全局摘要＋譯名表抽取
            if "請產出 SUMMARY、KEYWORDS 與 GLOSSARY" in user_text:
                return (
                    "SUMMARY: 全片結構化大意：深入解析 FastAPI、SQLite FTS5 與零轉碼 MKV 實作。\n"
                    "KEYWORDS: FastAPI, SQLite FTS5, Groq Whisper\n"
                    "GLOSSARY: FastAPI=FastAPI；FTS5=全文檢索索引；語氣保持自然口語。"
                )

            target_ids = self._extract_target_ids(user_text)
            out_lines: list[str] = []
            if "輸出全片 SUMMARY" in user_text:
                out_lines.append("SUMMARY: 全片結構化大意：深入解析影片核心主題與實作重點。")
                out_lines.append("KEYWORDS: 核心主題, 專有名詞A, 專有名詞B")

            for cid in target_ids:
                if (
                    self._drop_id_once is not None
                    and not self._dropped_done
                    and cid == self._drop_id_once
                    and len(target_ids) > 1
                ):
                    self._dropped_done = True
                    continue
                out_lines.append(f"{cid}|繁中翻譯第{cid}句內容。")

            if self._inject_out_of_range_id is not None and len(target_ids) > 1:
                out_lines.append(f"{self._inject_out_of_range_id}|這是越界多吐的干擾句。")

            return "\n".join(out_lines)
        finally:
            self._inflight -= 1

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        text = await self.generate(messages, system_instruction=system_instruction, options=options)
        yield text


class FakeChatToolProvider(BaseLLMProvider):
    """模擬主對話模型：第 1 輪發出工具呼叫，第 2 輪回傳角色自然口語回覆。"""

    def __init__(self, tool_call: ToolCall, final_reply: str) -> None:
        self._tool_call = tool_call
        self._final_reply = final_reply
        self.round_count = 0

    @property
    def provider_name(self) -> str:
        return "fake_main"

    @property
    def model_name(self) -> str:
        return "fake-main"

    async def generate(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> str:
        del messages, system_instruction, options
        return self._final_reply

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[str]:
        del messages, system_instruction, options
        yield self._final_reply

    async def stream_events(
        self,
        messages: Sequence[ChatMessage],
        *,
        system_instruction: str | None = None,
        options: LLMGenerateOptions | None = None,
    ) -> AsyncIterator[StreamEvent]:
        del messages, system_instruction
        self.round_count += 1
        if self.round_count == 1 and options is not None and options.tools:
            yield StreamEvent.from_tool_call(self._tool_call)
            return
        yield StreamEvent.text_delta(self._final_reply)


def _make_sample_srt(lines: list[str]) -> str:
    cues = [
        SubtitleCue(index=i, start_seconds=float(i - 1) * 2.0, end_seconds=float(i) * 2.0, text=t)
        for i, t in enumerate(lines, start=1)
    ]
    return format_srt(cues)


def _build_mock_command_runner(
    *,
    video_info: dict[str, Any],
    manual_srt: str | None = None,
    auto_en_srt: str | None = None,
    audio_bytes_size: int = 1024,
    compressed_bytes_size: int = 512,
    segment_count: int = 2,
    delay_seconds: float = 0.0,
) -> tuple[list[list[str]], Any]:
    """建立全離線 Mock 子程序執行器，記錄所有呼叫命令並模擬建立檔案。"""
    recorded_cmds: list[list[str]] = []

    async def _runner(cmd: Sequence[str], cwd: Path | None = None) -> CommandResult:
        del cwd
        cmd_list = [str(c) for c in cmd]
        recorded_cmds.append(cmd_list)
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

        prog = cmd_list[0]
        if prog == "yt-dlp":
            if "--dump-single-json" in cmd_list:
                return CommandResult(returncode=0, stdout=json.dumps(video_info, ensure_ascii=False))
            if "--write-subs" in cmd_list:
                out_idx = cmd_list.index("-o") + 1
                sub_dir = Path(cmd_list[out_idx]).parent
                sub_dir.mkdir(parents=True, exist_ok=True)
                if manual_srt:
                    (sub_dir / "sub.manual.srt").write_text(manual_srt, encoding="utf-8")
                return CommandResult(returncode=0)
            if "--write-auto-subs" in cmd_list:
                out_idx = cmd_list.index("-o") + 1
                sub_dir = Path(cmd_list[out_idx]).parent
                sub_dir.mkdir(parents=True, exist_ok=True)
                if auto_en_srt:
                    (sub_dir / "sub.en.srt").write_text(auto_en_srt, encoding="utf-8")
                return CommandResult(returncode=0)
            if "--merge-output-format" in cmd_list:
                out_idx = cmd_list.index("-o") + 1
                work_dir = Path(cmd_list[out_idx]).parent
                (work_dir / "raw.mkv").write_bytes(b"FAKE_MKV_STREAM")
                return CommandResult(returncode=0)
            if "-f" in cmd_list and "bestaudio" in cmd_list:
                out_idx = cmd_list.index("-o") + 1
                work_dir = Path(cmd_list[out_idx]).parent
                (work_dir / "audio.m4a").write_bytes(b"A" * audio_bytes_size)
                return CommandResult(returncode=0)

        if prog == "ffprobe":
            return CommandResult(returncode=0, stdout="aac\n")

        if prog == "ffmpeg":
            out_path = Path(cmd_list[-1])
            # 1. 抽音軌 (-vn -c:a copy)
            if "-vn" in cmd_list and "-c:a" in cmd_list and "copy" in cmd_list:
                out_path.write_bytes(b"A" * audio_bytes_size)
                return CommandResult(returncode=0)
            # 2. 壓縮 MP3 (-ac 1 -ar 16000 -b:a 32k)
            if "-ac" in cmd_list and "-ar" in cmd_list and "16000" in cmd_list:
                out_path.write_bytes(b"M" * compressed_bytes_size)
                return CommandResult(returncode=0)
            # 3. 切段 (-f segment)
            if "-f" in cmd_list and "segment" in cmd_list:
                seg_dir = out_path.parent
                seg_dir.mkdir(parents=True, exist_ok=True)
                for idx in range(segment_count):
                    (seg_dir / f"seg_{idx:03d}.mp3").write_bytes(b"S" * 256)
                return CommandResult(returncode=0)
            # 4. 內封軟字幕 (-map 0 -map 1 -c copy)
            if "-map" in cmd_list and "-c" in cmd_list and "copy" in cmd_list:
                out_path.write_bytes(b"FAKE_MUXED_MKV_WITH_SOFT_SUBS")
                return CommandResult(returncode=0)

        return CommandResult(returncode=1, stderr=f"Unexpected command: {cmd_list}")

    return recorded_cmds, _runner


@pytest.mark.asyncio
async def test_three_tier_subtitle_routing(tmp_path: Path) -> None:
    """驗證三層字幕分流：人工字幕／2026-02-04 後帶標點英文自動字幕／舊英文片與日文片退回 Groq ASR。"""
    db = Database(tmp_path / "nyx.db")
    await db.connect()
    try:
        ext_store = ExternalKnowledgeStore(db)
        out_dir = tmp_path / "Youtube_DLCC"
        temp_root = tmp_path / "tmp_yt"

        # --- 案例 1：人工上傳字幕 ---
        groq_calls: list[Path] = []

        async def _mock_groq(audio_path: Path, lang: str | None) -> dict[str, Any]:
            del lang
            groq_calls.append(audio_path)
            return {
                "duration": 10.0,
                "segments": [{"start": 0.0, "end": 4.0, "text": "Hello from Groq Whisper."}],
            }

        manual_srt = _make_sample_srt(["Welcome to the NAS architecture guide.", "Zero transcoding is fast."])
        cmds1, runner1 = _build_mock_command_runner(
            video_info={
                "id": "vid1",
                "title": "Manual Sub Video",
                "description": "Guide about ZFS and MKV.",
                "upload_date": "20250101",
                "language": "en",
                "subtitles": {"en": [{"ext": "vtt"}]},
                "automatic_captions": {"en": [{"ext": "vtt"}]},
            },
            manual_srt=manual_srt,
        )
        llm1 = FakeTranslationLLMProvider()
        svc1 = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=llm1,
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner1,
            groq_transcriber=_mock_groq,
        )
        res1 = await svc1.process_video("https://www.youtube.com/watch?v=vid1", download_video=True)
        assert res1.subtitle_source == "manual_subtitles"
        assert len(groq_calls) == 0
        assert res1.output_path is not None and res1.output_path.is_file()
        # 驗證暫存目錄已清除
        assert not (temp_root / res1.job_id).exists()
        assert any("--write-subs" in c for c in cmds1)

        # --- 案例 2：2026-02-04 後新版高品質英文自動字幕 ---
        good_auto_en = _make_sample_srt(
            [
                "Today we will build a lightweight NAS pipeline.",
                "First, let's check the subtitle quality!",
                "Does it have punctuation and capitalization? Yes.",
                "Zero transcoding saves CPU power.",
            ]
        )
        assert check_auto_english_quality(parse_srt(good_auto_en)) is True
        cmds2, runner2 = _build_mock_command_runner(
            video_info={
                "id": "vid2",
                "title": "New Auto EN Video",
                "description": "English tutorial after Feb 4 2026.",
                "upload_date": "20260204",
                "language": "en-US",
                "subtitles": {},
                "automatic_captions": {"en": [{"ext": "vtt"}]},
            },
            auto_en_srt=good_auto_en,
        )
        svc2 = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner2,
            groq_transcriber=_mock_groq,
        )
        res2 = await svc2.process_video("https://youtu.be/vid2", download_video=False)
        assert res2.subtitle_source == "auto_en_v2"
        assert len(groq_calls) == 0
        assert any("--write-auto-subs" in c for c in cmds2)

        # --- 案例 3a：舊英文片（早於 2026-02-04）退回 Groq ASR ---
        _, runner3a = _build_mock_command_runner(
            video_info={
                "id": "vid3a",
                "title": "Old English Video",
                "upload_date": "20250601",
                "language": "en",
                "subtitles": {},
                "automatic_captions": {"en": [{"ext": "vtt"}]},
            },
            auto_en_srt=good_auto_en,
        )
        svc3a = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner3a,
            groq_transcriber=_mock_groq,
        )
        res3a = await svc3a.process_video("https://www.youtube.com/watch?v=vid3a", download_video=True)
        assert res3a.subtitle_source == "groq_whisper"
        assert len(groq_calls) == 1

        # --- 案例 3b：2026-02-04 後但為舊版純小寫無標點流水帳英文自動字幕 -> 退回 Groq ASR ---
        bad_auto_en = _make_sample_srt(
            [
                "welcome to the channel today we talk about python",
                "and then we do some testing without any punctuation",
                "everything is lowercase all the way through",
            ]
        )
        assert check_auto_english_quality(parse_srt(bad_auto_en)) is False
        _, runner3b = _build_mock_command_runner(
            video_info={
                "id": "vid3b",
                "title": "Bad Auto EN Video",
                "upload_date": "20260301",
                "language": "en",
                "subtitles": {},
                "automatic_captions": {"en": [{"ext": "vtt"}]},
            },
            auto_en_srt=bad_auto_en,
        )
        svc3b = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner3b,
            groq_transcriber=_mock_groq,
        )
        res3b = await svc3b.process_video("https://www.youtube.com/watch?v=vid3b", download_video=True)
        assert res3b.subtitle_source == "groq_whisper"
        assert len(groq_calls) == 2

        # --- 案例 3c：日文影片（即使日期 >= 20260204）一律退回 Groq ASR ---
        _, runner3c = _build_mock_command_runner(
            video_info={
                "id": "vid3c",
                "title": "Japanese Dev Vlog",
                "upload_date": "20260501",
                "language": "ja",
                "subtitles": {},
                "automatic_captions": {"ja": [{"ext": "vtt"}]},
            },
        )
        svc3c = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner3c,
            groq_transcriber=_mock_groq,
        )
        res3c = await svc3c.process_video("https://www.youtube.com/watch?v=vid3c", download_video=True)
        assert res3c.subtitle_source == "groq_whisper"
        assert len(groq_calls) == 3
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_zero_transcode_and_24mb_compress_and_segment_stitching(tmp_path: Path) -> None:
    """驗證零轉碼參數、<=24MB 直送、>24MB 重壓 16kHz/32kbps MP3 及極端長片切段拼接時間偏移。"""
    db = Database(tmp_path / "nyx.db")
    await db.connect()
    try:
        ext_store = ExternalKnowledgeStore(db)
        out_dir = tmp_path / "Youtube_DLCC"
        temp_root = tmp_path / "tmp_yt"
        # 用 2048 bytes 模擬 24MB 門檻，不浪費測試磁碟空間
        threshold = 2048

        # --- 1. <= 門檻：零轉碼抽音軌直送 Groq + 零轉碼封裝軟字幕 ---
        cmds_small, runner_small = _build_mock_command_runner(
            video_info={
                "id": "small1",
                "title": "Small Audio Video",
                "upload_date": "20250101",
                "language": "ja",
                "subtitles": {},
                "automatic_captions": {},
            },
            audio_bytes_size=1024,  # <= threshold
        )
        groq_files_small: list[str] = []

        async def _groq_small(path: Path, lang: str | None) -> dict[str, Any]:
            del lang
            groq_files_small.append(path.name)
            return {
                "duration": 6.0,
                "segments": [{"start": 0.0, "end": 3.0, "text": "こんにちは、テストです。"}],
            }

        svc_small = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner_small,
            groq_transcriber=_groq_small,
            max_audio_bytes=threshold,
        )
        res_small = await svc_small.process_video("https://www.youtube.com/watch?v=small1", download_video=True)
        assert res_small.output_path is not None and res_small.output_path.exists()
        assert groq_files_small == ["audio.m4a"]

        # 檢查 yt-dlp 零轉碼合併參數
        dl_cmds = [c for c in cmds_small if c[0] == "yt-dlp" and "--merge-output-format" in c]
        assert len(dl_cmds) == 1
        assert dl_cmds[0][dl_cmds[0].index("--merge-output-format") + 1] == "mkv"

        # 檢查 ffmpeg 抽音軌零轉碼參數（無轉碼 mp3）
        extract_cmds = [c for c in cmds_small if c[0] == "ffmpeg" and "-vn" in c and "-c:a" in c]
        assert len(extract_cmds) == 1
        assert "copy" in extract_cmds[0]
        assert not any("libmp3lame" in c for c in cmds_small)

        # 檢查 ffmpeg 內封軟字幕嚴格參數
        mux_cmds = [c for c in cmds_small if c[0] == "ffmpeg" and "-map" in c]
        assert len(mux_cmds) == 1
        mux = mux_cmds[0]
        assert "-c" in mux and mux[mux.index("-c") + 1] == "copy"
        assert "language=zho" in mux
        assert "title=繁體中文 (AI)" in mux
        assert "-disposition:s:0" in mux and "default" in mux

        # --- 2. > 門檻但壓縮後 <= 門檻：觸發 16kHz 單聲道 32kbps MP3 重壓 ---
        cmds_med, runner_med = _build_mock_command_runner(
            video_info={
                "id": "med1",
                "title": "Medium Audio Video",
                "upload_date": "20250101",
                "language": "ja",
                "subtitles": {},
                "automatic_captions": {},
            },
            audio_bytes_size=4096,  # > threshold
            compressed_bytes_size=1500,  # <= threshold
        )
        groq_files_med: list[str] = []

        async def _groq_med(path: Path, lang: str | None) -> dict[str, Any]:
            del lang
            groq_files_med.append(path.name)
            return {
                "duration": 10.0,
                "segments": [{"start": 0.0, "end": 5.0, "text": "Compressed audio test."}],
            }

        svc_med = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner_med,
            groq_transcriber=_groq_med,
            max_audio_bytes=threshold,
        )
        await svc_med.process_video("https://www.youtube.com/watch?v=med1", download_video=True)
        assert groq_files_med == ["audio_compressed.mp3"]
        compress_cmds = [c for c in cmds_med if c[0] == "ffmpeg" and "libmp3lame" in c]
        assert len(compress_cmds) == 1
        assert "-ac" in compress_cmds[0] and "1" in compress_cmds[0]
        assert "-ar" in compress_cmds[0] and "16000" in compress_cmds[0]
        assert "-b:a" in compress_cmds[0] and "32k" in compress_cmds[0]
        assert not any("-f" in c and "segment" in c for c in cmds_med)

        # --- 3. 極端長片壓縮後仍 > 門檻：觸發 ffmpeg -f segment 切段並依偏移量拼接時間軸 ---
        cmds_long, runner_long = _build_mock_command_runner(
            video_info={
                "id": "long1",
                "title": "Ultra Long Podcast",
                "upload_date": "20250101",
                "language": "ja",
                "subtitles": {},
                "automatic_captions": {},
            },
            audio_bytes_size=8192,  # > threshold
            compressed_bytes_size=4096,  # 仍 > threshold -> 觸發切段
            segment_count=2,
        )
        groq_segments_seen: list[str] = []

        async def _groq_long(path: Path, lang: str | None) -> dict[str, Any]:
            del lang
            groq_segments_seen.append(path.name)
            if path.name.endswith("000.mp3"):
                return {
                    "duration": 3600.0,
                    "segments": [{"start": 1.0, "end": 4.0, "text": "First hour opening."}],
                }
            return {
                "duration": 1200.0,
                "segments": [{"start": 2.0, "end": 5.0, "text": "Second hour discussion."}],
            }

        svc_long = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=out_dir,
            temp_root=temp_root,
            command_runner=runner_long,
            groq_transcriber=_groq_long,
            max_audio_bytes=threshold,
            segment_duration_seconds=3600,
        )
        # 直接驗證切段拼接後時間軸偏移
        work_dir = temp_root / "check_seg"
        work_dir.mkdir(parents=True, exist_ok=True)
        raw_mkv = work_dir / "raw.mkv"
        raw_mkv.write_bytes(b"RAW")
        stitched_cues = await svc_long._transcribe_with_groq_fallback(
            info=await svc_long._fetch_video_info("https://www.youtube.com/watch?v=long1", work_dir),
            work_dir=work_dir,
            raw_mkv_path=raw_mkv,
        )
        assert groq_segments_seen == ["seg_000.mp3", "seg_001.mp3"]
        assert any("-f" in c and "segment" in c and "copy" in c for c in cmds_long)
        assert len(stitched_cues) == 2
        assert stitched_cues[0].start_seconds == pytest.approx(1.0)
        assert stitched_cues[1].start_seconds == pytest.approx(3602.0)
        assert stitched_cues[1].end_seconds == pytest.approx(3605.0)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_hallucination_filter_missing_line_retry_and_rolling_summary(tmp_path: Path) -> None:
    """驗證 Whisper 極短重複句過濾、漏行單句降級重試、滾動摘要跨批次傳遞與 0 額外摘要呼叫入庫。"""
    # 1. Whisper 極短重複句過濾（< 0.3s）
    noisy_cues = [
        SubtitleCue(index=1, start_seconds=0.0, end_seconds=1.5, text="Hello world"),
        SubtitleCue(index=2, start_seconds=1.5, end_seconds=1.7, text="Hello world"),  # 0.2s 重複 -> 合併
        SubtitleCue(index=3, start_seconds=1.7, end_seconds=1.85, text="Hello world"),  # 0.15s 重複 -> 合併
        SubtitleCue(index=4, start_seconds=2.0, end_seconds=4.0, text="Next sentence."),
    ]
    cleaned = filter_whisper_hallucinations(noisy_cues)
    assert len(cleaned) == 2
    assert cleaned[0].text == "Hello world"
    assert cleaned[0].end_seconds == pytest.approx(1.85)
    assert cleaned[1].text == "Next sentence."

    # 2. 多批次滾動摘要傳遞＋漏行重試＋直接入庫 knowledge_notes（0 額外摘要 API 呼叫）
    db = Database(tmp_path / "nyx.db")
    await db.connect()
    try:
        ext_store = ExternalKnowledgeStore(db)
        srt_lines = [
            "Line one introduces FastAPI.",
            "Line two explains SQLite FTS5.",
            "Line three discusses Groq Whisper.",
            "Line four wraps up zero transcoding.",
        ]
        _, runner = _build_mock_command_runner(
            video_info={
                "id": "roll1",
                "title": "Rolling Summary Demo",
                "description": "Deep dive into FastAPI, SQLite FTS5, and zero-transcoding MKV.",
                "upload_date": "20260310",
                "language": "en",
                "subtitles": {"en": [{"ext": "vtt"}]},
                "automatic_captions": {},
            },
            manual_srt=_make_sample_srt(srt_lines),
        )
        # 每批 2 句（共 2 批），且第 1 批故意漏掉 id=2 以測試單句降級重試
        # 本測試全文較短（< 4,500 tokens），會走軌道 C：Pass 1 全局抽取大意與譯名表 + Pass 2 並發翻譯（含單句重試）
        fake_llm = FakeTranslationLLMProvider(drop_id_once=2)
        svc = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=fake_llm,
            output_dir=tmp_path / "out",
            temp_root=tmp_path / "tmp_yt",
            command_runner=runner,
            batch_size=2,
        )
        res = await svc.process_video("https://www.youtube.com/watch?v=roll1", download_video=True)
        assert res.cue_count == 4
        # 總呼叫應為：Pass 1 全局抽取（1）+ Pass 2 兩批（2）+ 單句重試 id=2（1）= 4 次
        assert len(fake_llm.calls) == 4
        # System Prompt 注入影片標題與簡介，且送入 user 不含時間軸
        assert "Rolling Summary Demo" in fake_llm.calls[0]["system"]
        assert "SQLite FTS5" in fake_llm.calls[0]["system"]
        assert "-->" not in fake_llm.calls[0]["user"]
        # Pass 2 的 system prompt 帶有 Pass 1 抽出的譯名表與大意
        pass2_calls = [c for c in fake_llm.calls if "專有名詞譯名表與語氣設定" in c["system"]]
        assert len(pass2_calls) == 3

        # 驗證最終大意已直接寫入 ExternalKnowledgeStore（knowledge_notes）
        assert res.note_id is not None
        saved_note = await ext_store.get_knowledge_note(res.note_id)
        assert saved_note is not None
        assert saved_note.source_type == "youtube"
        assert "Rolling Summary Demo" in saved_note.topic
        assert "全片結構化大意" in saved_note.summary
        assert "Rolling Summary Demo.mkv" in saved_note.summary
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_tools_instant_return_quota_ws_job_update_and_memory_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 queue_youtube_video 秒回、獨立配額、WS job_update 推送、query_youtube_notes 與記憶隔離。"""
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    # 1. 驗證 GROQ_API_KEY 嚴格 repr=False 不外洩
    settings = Settings(
        db_path=tmp_path / "nyx.db",
        media_dir=tmp_path / "media",
        groq_api_key="gsk_super_secret_do_not_leak",
        youtube_output_dir=tmp_path / "Youtube_DLCC",
        youtube_daily_video_limit=2,
    )
    assert "gsk_super_secret_do_not_leak" not in repr(settings)

    db = Database(tmp_path / "nyx.db")
    await db.connect()
    try:
        ext_store = ExternalKnowledgeStore(db)
        manual_srt = _make_sample_srt(
            [
                "Welcome to the Rust async runtime overview.",
                "Tokio uses a work-stealing scheduler.",
            ]
        )
        # 刻意加上 0.15s 延遲模擬背景耗時，驗證工具本身必須秒回
        _, slow_runner = _build_mock_command_runner(
            video_info={
                "id": "rust1",
                "title": "Rust Tokio Deep Dive",
                "description": "Async runtime internals.",
                "upload_date": "20260401",
                "language": "en",
                "subtitles": {"en": [{"ext": "vtt"}]},
                "automatic_captions": {},
            },
            manual_srt=manual_srt,
            delay_seconds=0.05,
        )
        pipeline = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=FakeTranslationLLMProvider(),
            output_dir=tmp_path / "Youtube_DLCC",
            temp_root=tmp_path / "tmp_yt",
            quota_guard=YouTubeDailyQuotaGuard(daily_limit=1),
            command_runner=slow_runner,
        )
        yt_tools = create_youtube_tools(pipeline=pipeline, external_store=ext_store)
        registry = ToolRegistry(yt_tools)
        q_tool = registry.get("queue_youtube_video")
        n_tool = registry.get("query_youtube_notes")
        assert q_tool is not None and q_tool.risk_level == "async_delegate" and q_tool.ephemeral is False
        assert n_tool is not None and n_tool.risk_level == "read_only" and n_tool.ephemeral is False

        # 2. 訂閱事件流並測試 queue_youtube_video 秒回
        received_statuses: list[str] = []
        async with pipeline.subscribe("kuro") as sub_q:
            t0 = time.perf_counter()
            call_res = await registry.execute(
                ToolCall(
                    id="call_yt_1",
                    name="queue_youtube_video",
                    arguments={"url": "https://www.youtube.com/watch?v=rust1", "download_video": True},
                ),
                ToolContext(character_id="kuro"),
            )
            elapsed = time.perf_counter() - t0
            assert not call_res.is_error
            parsed = json.loads(call_res.output)
            assert parsed["ok"] is True
            assert parsed["status"] == "queued"
            # 必須秒回（遠小於背景全部執行完畢時間）
            assert elapsed < 0.2

            # 獨立每日配額測試（上限 1，第 2 支應被友善拒絕且不拋未處理例外）
            quota_res = await registry.execute(
                ToolCall(
                    id="call_yt_2",
                    name="queue_youtube_video",
                    arguments={"url": "https://www.youtube.com/watch?v=rust2"},
                ),
                ToolContext(character_id="kuro"),
            )
            assert json.loads(quota_res.output)["ok"] is False
            assert "上限" in json.loads(quota_res.output)["error"]

            await pipeline.wait_all()
            while not sub_q.empty():
                ev = sub_q.get_nowait()
                received_statuses.append(ev.status)

        assert "queued" in received_statuses
        assert "done" in received_statuses

        # 3. 驗證 query_youtube_notes 透過 FTS5 查出影片大意
        query_res = await registry.execute(
            ToolCall(
                id="call_yt_q1",
                name="query_youtube_notes",
                arguments={"query": "Rust Tokio"},
            ),
            ToolContext(character_id="kuro"),
        )
        assert not query_res.is_error
        assert "Rust Tokio Deep Dive" in query_res.output
        assert "結構化大意" in query_res.output

        # 4. 驗證透過 ChatService 討論時：保留日常對話記憶（ephemeral=False）且嚴格隔離工具 JSON
        char_registry = load_characters(settings.resolved_characters_dir)
        session_store = SessionStore(db)
        media_store = MediaStore(tmp_path / "media")
        chat_provider = FakeChatToolProvider(
            tool_call=ToolCall(
                id="call_chat_yt",
                name="query_youtube_notes",
                arguments={"query": "Tokio"},
            ),
            final_reply="[EMO:happy] 剛剛查過《Rust Tokio Deep Dive》的大意了，主要是講非同步排程器的運作方式喔！",
        )
        chat_service = ChatService(
            registry=char_registry,
            session_store=session_store,
            media_store=media_store,
            provider=chat_provider,
            summarizer_provider=FakeTranslationLLMProvider(),
            tool_registry=registry,
            external_store=ext_store,
            enable_long_term_memory=False,
        )
        turn = await chat_service.chat("kuro", "跟我聊聊剛剛那支 Tokio 影片在講什麼")
        assert turn.incognito_routed is False
        assert turn.tool_calls_count == 1
        assert turn.session_id is not None
        saved_msgs = await session_store.get_session_messages("kuro", turn.session_id)
        assert len(saved_msgs) == 2
        # 對話正文正常留存，工具原始輸出與 SRT 絕不寫入 chat_messages
        assert "Tokio" in saved_msgs[1].content
        assert "query_youtube_notes" not in saved_msgs[1].content
        assert "-->" not in saved_msgs[1].content
    finally:
        await db.close()


def test_ws_chat_receives_youtube_job_update_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 WS /ws/chat/{character_id} 在日常聊天連線期間能即時推送背景 `job_update` 事件。"""
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    settings = Settings(
        db_path=tmp_path / "nyx_ws.db",
        media_dir=tmp_path / "media_ws",
        youtube_output_dir=tmp_path / "Youtube_DLCC_WS",
        enable_web_tools=False,
        enable_nas_tools=False,
        enable_agent_tools=False,
        enable_youtube_tools=True,
    )
    manual_srt = _make_sample_srt(["Hello WebSocket job update test."])
    _, runner = _build_mock_command_runner(
        video_info={
            "id": "ws1",
            "title": "WS Notification Video",
            "description": "Testing WS job_update.",
            "upload_date": "20260401",
            "language": "en",
            "subtitles": {"en": [{"ext": "vtt"}]},
            "automatic_captions": {},
        },
        manual_srt=manual_srt,
    )
    fake_main = FakeChatToolProvider(
        tool_call=ToolCall(
            id="call_ws_yt",
            name="youtube_task",
            arguments={
                "action": "queue",
                "url": "https://www.youtube.com/watch?v=ws1",
                "download_video": False,
            },
        ),
        final_reply="[EMO:happy] 好喔，我已經幫你排進背景下載跟翻譯了，好了會再通知你！",
    )
    app = create_app(
        settings=settings,
        provider=fake_main,
        summarizer_provider=FakeTranslationLLMProvider(),
        enable_dream_loop=False,
        enable_trend_loop=False,
    )

    with TestClient(app) as client:
        # 替換 app 內的 command_runner 與 temp_root 為離線 Mock
        container = app.state.nyx
        assert container.youtube_pipeline is not None
        container.youtube_pipeline._command_runner = runner
        container.youtube_pipeline._temp_root = tmp_path / "tmp_ws_yt"

        with client.websocket_connect("/ws/chat/kuro") as ws:
            ws.send_json({"text": "幫我翻譯這支影片 https://www.youtube.com/watch?v=ws1"})
            events: list[dict[str, Any]] = []
            saw_done_turn = False
            saw_yt_done = False
            for _ in range(40):
                msg = ws.receive_json()
                events.append(msg)
                if msg.get("type") == "done":
                    saw_done_turn = True
                if msg.get("type") == "job_update" and msg.get("status") == "done":
                    saw_yt_done = True
                if saw_done_turn and saw_yt_done:
                    break

            assert saw_done_turn is True
            assert saw_yt_done is True
            yt_done_events = [
                e for e in events if e.get("type") == "job_update" and e.get("status") == "done"
            ]
            assert len(yt_done_events) == 1
            assert yt_done_events[0]["source"] == "youtube"
            assert yt_done_events[0]["title"] == "WS Notification Video"

        # 模擬 WS 斷線重連或頁面重整：重新連線應立即補推近期已完成的任務快照，絕不漏通知
        with client.websocket_connect("/ws/chat/kuro") as ws_reconnected:
            replayed = ws_reconnected.receive_json()
            assert replayed["type"] == "job_update"
            assert replayed["source"] == "youtube"
            assert replayed["status"] == "done"
            assert replayed["title"] == "WS Notification Video"

    # 驗證前端包含獨立於 #chatMessages 的 #youtubeJobsBanner 與正確的 messageInput 參照
    root = Path(__file__).resolve().parents[1]
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="youtubeJobsBanner"' in html
    assert "function renderYouTubeJobsBanner(" in html
    assert "el.messageInput.value" in html


@pytest.mark.asyncio
async def test_default_groq_transcribe_sends_whisper_v3_and_word_segment_granularities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """透過真實 httpx.AsyncClient + MockTransport 驗證 _default_groq_transcribe 正確送出非同步 multipart 請求。"""
    assert GROQ_WHISPER_MODEL == "whisper-large-v3"

    import httpx
    import nyx.core.youtube_pipeline as yt_mod

    captured_body: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_body["raw"] = request.content.decode("utf-8", errors="replace")
        return httpx.Response(
            200,
            json={
                "duration": 3.0,
                "words": [{"word": "テスト", "start": 0.0, "end": 0.8}],
                "segments": [{"start": 0.0, "end": 0.8, "text": "テスト"}],
            },
        )

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(
        yt_mod,
        "build_ipv4_httpx_async_client",
        lambda **kwargs: httpx.AsyncClient(transport=transport),
    )

    db = Database(tmp_path / "nyx_groq.db")
    await db.connect()
    try:
        audio_file = tmp_path / "sample.m4a"
        audio_file.write_bytes(b"FAKE_AUDIO_BYTES")
        svc = YouTubePipelineService(
            external_store=ExternalKnowledgeStore(db),
            bg_provider=None,
            groq_api_key="gsk_test_key_never_logged",
        )
        res = await svc._default_groq_transcribe(audio_file, language="ja-JP")
        assert res["duration"] == 3.0
        body = captured_body["raw"]
        assert 'name="model"\r\n\r\nwhisper-large-v3' in body
        assert 'name="response_format"\r\n\r\nverbose_json' in body
        assert 'name="temperature"\r\n\r\n0' in body
        assert 'name="timestamp_granularities[]"\r\n\r\nword' in body
        assert 'name="timestamp_granularities[]"\r\n\r\nsegment' in body
        assert 'name="language"\r\n\r\nja' in body
    finally:
        await db.close()


def test_segment_semantic_priority_word_boundary_clamping_and_safe_splits() -> None:
    """驗證 segments 語意優先＋words 頭尾時間校準、安全切點拆分與絕不硬切完整詞彙（如「硬碟」）。"""
    # 1. 一般長度 segment（<= 32 字且 <= 5.5s）：保留語意不亂拆，並以 words 首尾時間消除靜音提早出字
    seg_normal = [
        {"start": 0.0, "end": 4.2, "text": "這台水冷NAS總共裝了十四顆硬碟來做備份"},
    ]
    words_normal = [
        {"word": "這台", "start": 0.65, "end": 1.0},
        {"word": "水冷NAS", "start": 1.02, "end": 1.6},
        {"word": "總共裝了", "start": 1.65, "end": 2.1},
        {"word": "十四顆", "start": 2.15, "end": 2.5},
        {"word": "硬", "start": 2.52, "end": 2.68},
        {"word": "碟", "start": 2.70, "end": 2.88},
        {"word": "來做備份", "start": 2.90, "end": 3.55},
    ]
    cues_normal = regroup_words_to_cues(words_normal, seg_normal)
    assert len(cues_normal) == 1
    assert cues_normal[0].text == "這台水冷NAS總共裝了十四顆硬碟來做備份"
    assert "硬碟" in cues_normal[0].text
    # 頭尾時間精準鉗制在首字 0.65s 與尾字 3.55s（消除原本 0.0s～0.65s 的靜音）
    assert cues_normal[0].start_seconds == pytest.approx(0.65)
    assert cues_normal[0].end_seconds == pytest.approx(3.55)

    # 2. 無標點且無 >= 0.50s 停頓的超長 segment（> 32 字）：嚴禁硬切，必須完整保留「硬碟」等詞彙
    long_no_punct_text = "這台自己組裝的水冷主機裡面總共塞了十四顆大容量硬碟而且全部接上高速陣列卡跑滿頻寬完全不會降速"
    assert len(long_no_punct_text) > 32
    seg_long_no_punct = [{"start": 1.0, "end": 7.2, "text": long_no_punct_text}]
    words_long_no_punct = [
        {"word": ch, "start": 1.2 + i * 0.12, "end": 1.2 + i * 0.12 + 0.10}
        for i, ch in enumerate(long_no_punct_text)
    ]
    cues_no_hard_split = regroup_words_to_cues(words_long_no_punct, seg_long_no_punct)
    assert len(cues_no_hard_split) == 1
    assert cues_no_hard_split[0].text == long_no_punct_text
    assert "硬碟" in cues_no_hard_split[0].text
    assert cues_no_hard_split[0].start_seconds == pytest.approx(1.2)
    assert cues_no_hard_split[0].end_seconds == pytest.approx(words_long_no_punct[-1]["end"])

    # 3. 超長 segment 含句末標點或 >= 0.50s 停頓 -> 於安全切點正確拆分並校準各段頭尾時間
    seg_long_pause = [
        {
            "start": 10.0,
            "end": 18.0,
            "text": "我們先把這十四顆硬碟裝進水冷機殼裡面 接著測試連續讀寫速度與溫度表現",
        }
    ]
    words_long_pause = [
        {"word": "我們先把", "start": 10.4, "end": 11.2},
        {"word": "這十四顆", "start": 11.25, "end": 12.1},
        {"word": "硬碟裝進", "start": 12.12, "end": 12.9},
        {"word": "水冷機殼裡面", "start": 12.95, "end": 13.8},
        # 此處有 0.60s 真實停頓（>= 0.50s 安全切點）
        {"word": "接著測試", "start": 14.4, "end": 15.1},
        {"word": "連續讀寫速度", "start": 15.15, "end": 16.0},
        {"word": "與溫度表現", "start": 16.05, "end": 17.2},
    ]
    cues_pause_split = regroup_words_to_cues(words_long_pause, seg_long_pause)
    assert len(cues_pause_split) == 2
    assert cues_pause_split[0].text == "我們先把這十四顆硬碟裝進水冷機殼裡面"
    assert cues_pause_split[0].start_seconds == pytest.approx(10.4)
    assert cues_pause_split[0].end_seconds == pytest.approx(13.8)
    assert cues_pause_split[1].text == "接著測試連續讀寫速度與溫度表現"
    assert cues_pause_split[1].start_seconds == pytest.approx(14.4)
    assert cues_pause_split[1].end_seconds == pytest.approx(17.2)

    # 4. 超長 segment 含逗號且左右皆 >= 6 字 -> 於逗號處安全拆分；若逗號一側 < 6 字則不在該處切
    seg_long_comma = [
        {
            "start": 20.0,
            "end": 27.0,
            "text": "首先，這台水冷NAS裝了十四顆硬碟，整體散熱表現非常穩定而且幾乎聽不到風扇噪音",
        }
    ]
    words_long_comma = [
        {"word": "首先，", "start": 20.2, "end": 20.6},  # 左側僅 3 字 < 6 -> 不可於此逗號切
        {"word": "這台水冷NAS裝了十四顆硬碟，", "start": 20.65, "end": 23.2},  # 左右皆 >= 6 字 -> 安全切點
        {"word": "整體散熱表現非常穩定而且幾乎聽不到風扇噪音", "start": 23.25, "end": 26.5},
    ]
    cues_comma_split = regroup_words_to_cues(words_long_comma, seg_long_comma)
    assert len(cues_comma_split) == 2
    assert cues_comma_split[0].text == "首先，這台水冷NAS裝了十四顆硬碟，"
    assert cues_comma_split[1].text == "整體散熱表現非常穩定而且幾乎聽不到風扇噪音"

    # 5. words 局部缺漏時，segments 仍完整保留不漏字並正確加上 time_offset
    partial_words = [
        {"word": "後半の", "start": 5.0, "end": 5.4},
        {"word": "まとめです。", "start": 5.45, "end": 6.0},
    ]
    segments_with_missing_opening = [
        {"start": 0.2, "end": 2.4, "text": "皆さんこんにちは、オープニングです。"},
        {"start": 5.0, "end": 6.0, "text": "後半のまとめです。"},
    ]
    cues_recovered = regroup_words_to_cues(
        partial_words,
        segments_with_missing_opening,
        time_offset=10.0,
    )
    assert len(cues_recovered) == 2
    assert cues_recovered[0].text == "皆さんこんにちは、オープニングです。"
    assert cues_recovered[0].start_seconds == pytest.approx(10.2)
    assert cues_recovered[1].text == "後半のまとめです。"
    assert cues_recovered[1].start_seconds == pytest.approx(15.0)

    # 6. 重疊時間軸修剪：prev.end > next.start 時自動修剪為 next.start - 0.05s
    overlapping = [
        SubtitleCue(index=1, start_seconds=1.0, end_seconds=3.5, text="第一句字幕"),
        SubtitleCue(index=2, start_seconds=3.0, end_seconds=5.0, text="第二句字幕"),
        SubtitleCue(index=3, start_seconds=5.2, end_seconds=5.2, text="   "),
    ]
    sanitized = sanitize_and_validate_cues(overlapping)
    assert len(sanitized) == 2
    assert sanitized[0].end_seconds == pytest.approx(2.95)
    assert sanitized[0].start_seconds < sanitized[0].end_seconds < sanitized[1].start_seconds < sanitized[1].end_seconds


def test_post_translation_long_cue_proportional_splitting_and_no_hard_word_break() -> None:
    """驗證翻譯後超過 28 字：有標點時按比例拆分；無標點無空白時嚴禁硬切，完整保留「硬碟」等連續詞。"""
    no_punct_long = "這台自己動手組裝的水冷主機裡面總共安裝了十四顆企業級大容量硬碟來做異地備份與影音串流"
    assert len(no_punct_long) > 28
    long_translated = [
        SubtitleCue(
            index=1,
            start_seconds=10.0,
            end_seconds=16.0,
            text="這張升降桌搭配客製化機械鍵盤與雙螢幕支架，整體走線整理得非常乾淨俐落完全看不到雜亂線材。",
        ),
        SubtitleCue(
            index=2,
            start_seconds=16.5,
            end_seconds=21.5,
            text=no_punct_long,
        ),
        SubtitleCue(
            index=3,
            start_seconds=22.0,
            end_seconds=24.0,
            text="接下來看看收音麥克風。",
        ),
    ]
    split_cues = split_long_translated_cues(long_translated, max_chars=28)
    # 第 1 條有逗號 -> 拆成 2 條；第 2 條無標點無空白 -> 嚴禁硬切保留 1 條；第 3 條短句 -> 1 條；共 4 條
    assert len(split_cues) == 4
    assert split_cues[0].text.endswith("，")
    assert len(split_cues[0].text) <= 28
    assert len(split_cues[1].text) <= 28
    assert split_cues[0].start_seconds == pytest.approx(10.0)
    assert split_cues[1].end_seconds == pytest.approx(16.0)
    # 驗證無標點長句未被劈開，「硬碟」保持完整
    assert split_cues[2].text == no_punct_long
    assert "硬碟" in split_cues[2].text
    assert split_cues[3].text == "接下來看看收音麥克風。"
    for idx, cue in enumerate(split_cues):
        assert cue.start_seconds < cue.end_seconds
        if idx > 0:
            assert split_cues[idx - 1].end_seconds <= cue.start_seconds


def test_parse_pipe_translation_reply_split_once_and_strict_id_filtering() -> None:
    """驗證強制 split('|', 1) 保留譯文內建豎線、嚴格過濾越界 ID，並正確解析 SUMMARY/KEYWORDS/GLOSSARY。"""
    raw = (
        "SUMMARY: 介紹水冷 NAS 與硬碟陣列實測結果。\n"
        "KEYWORDS: 水冷NAS, ZFS, 硬碟\n"
        "10|這段譯文裡面包含 | 豎線符號 | 不應被截斷\n"
        "11|第二句正常譯文\n"
        "99|越界編號應被嚴格忽略\n"
    )
    translations, summary, keywords, _ = parse_pipe_translation_reply(
        raw,
        expected_ids=[10, 11],
    )
    assert set(translations.keys()) == {10, 11}
    assert translations[10] == "這段譯文裡面包含 | 豎線符號 | 不應被截斷"
    assert translations[11] == "第二句正常譯文"
    assert 99 not in translations
    assert "水冷 NAS" in summary
    assert keywords == ["水冷NAS", "ZFS", "硬碟"]


@pytest.mark.asyncio
async def test_three_track_translation_routing_implicit_cache_prefix_anchors_and_bounds(
    tmp_path: Path,
) -> None:
    """驗證三軌分流：軌道 A 短片直出、軌道 B（4,500~15,000 tokens）byte-for-byte 前綴一致與並發錨點、軌道 C 超長上限退路。"""
    assert DEFAULT_TRANSLATION_BATCH_SIZE == 90
    assert IMPLICIT_CACHE_MIN_PREFIX_TOKENS == 4500
    assert IMPLICIT_CACHE_MAX_PREFIX_TOKENS == 15000

    db = Database(tmp_path / "nyx_tracks.db")
    await db.connect()
    try:
        ext_store = ExternalKnowledgeStore(db)

        # --- 1. 軌道 A：短片（<= batch_size）單次直出翻譯＋大意 ---
        short_srt = _make_sample_srt(["Short intro line.", "Short outro line."])
        _, runner_a = _build_mock_command_runner(
            video_info={
                "id": "track_a",
                "title": "Short Clip Track A",
                "description": "Quick clip.",
                "upload_date": "20260401",
                "language": "en",
                "subtitles": {"en": [{"ext": "vtt"}]},
                "automatic_captions": {},
            },
            manual_srt=short_srt,
        )
        llm_a = FakeTranslationLLMProvider()
        svc_a = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=llm_a,
            output_dir=tmp_path / "out_a",
            temp_root=tmp_path / "tmp_a",
            command_runner=runner_a,
            batch_size=90,
        )
        res_a = await svc_a.process_video("https://www.youtube.com/watch?v=track_a", download_video=False)
        assert res_a.cue_count == 2
        assert len(llm_a.calls) == 1
        assert "1|Short intro line." in llm_a.calls[0]["user"]
        assert "全片結構化大意" in res_a.summary

        # --- 2. 軌道 B：標準 10~20 分鐘片（4,500 <= est_tokens <= 15,000）隱式快取兩波並發 ---
        # 建立 360 句日文（約 ~5,500 tokens，每批 90 句共 4 批：Wave 1 預熱 1 批 + Wave 2 並發 3 批）
        jp_lines = [
            f"第{i}番目：今日は十四枚のハードディスクを搭載した水冷サーバーの性能を詳しく検証します。"
            for i in range(1, 361)
        ]
        assert 4500 <= estimate_token_count("\n".join(f"{i}|{t}" for i, t in enumerate(jp_lines, 1))) <= 15000

        _, runner_b = _build_mock_command_runner(
            video_info={
                "id": "track_b",
                "title": "20-Min Implicit Cache Video",
                "description": "Water-cooled NAS build.",
                "upload_date": "20260401",
                "language": "ja",
                "subtitles": {"ja": [{"ext": "vtt"}]},
                "automatic_captions": {},
            },
            manual_srt=_make_sample_srt(jp_lines),
        )
        # 故意於 Wave 2 注入越界 ID 9999（應被嚴格過濾）並漏掉 id=120 驗證重試也共用同前綴
        llm_b = FakeTranslationLLMProvider(
            drop_id_once=120,
            inject_out_of_range_id=9999,
            delay_seconds=0.03,
        )
        svc_b = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=llm_b,
            output_dir=tmp_path / "out_b",
            temp_root=tmp_path / "tmp_b",
            command_runner=runner_b,
            batch_size=90,
            translation_concurrency=4,
        )
        res_b = await svc_b.process_video("https://www.youtube.com/watch?v=track_b", download_video=False)
        assert res_b.cue_count == 360
        # 呼叫次數：Wave 1 (1) + Wave 2 (3) + 單句重試 id=120 (1) = 5 次（0 額外摘要 Pass）
        assert len(llm_b.calls) == 5
        # 驗證 Wave 2 確實有並發執行
        assert llm_b.max_concurrency_seen >= 2

        # 驗證所有呼叫（Wave 1、Wave 2、單句重試）的 system_instruction 與 options 100% byte-for-byte 一致
        base_system = llm_b.calls[0]["system"]
        base_options = llm_b.calls[0]["options"]
        assert "【完整影片逐字稿】" in base_system
        assert "1|第1番目：" in base_system
        assert "360|第360番目：" in base_system
        for call in llm_b.calls[1:]:
            assert call["system"] == base_system
            assert call["options"] == base_options

        # 驗證僅 Wave 1 要求摘要；Wave 2 user prompt 帶首尾 15 字錨點且不要求摘要
        assert "輸出全片 SUMMARY" in llm_b.calls[0]["user"]
        wave2_batch_calls = [c for c in llm_b.calls[1:] if "91～180" in c["user"]]
        assert len(wave2_batch_calls) == 1
        w2_user = wave2_batch_calls[0]["user"]
        assert "不要輸出摘要" in w2_user
        assert "起點錨點 id=91：「第91番目：今日は十四枚のハー」" in w2_user
        assert "終點錨點 id=180：「第180番目：今日は十四枚のハ」" in w2_user

        # --- 3. 軌道 C（超過 15,000 tokens 上限）：自動退回兩階段並發避免 Miss 反虧 ---
        llm_c_over = FakeTranslationLLMProvider()
        svc_c_over = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=llm_c_over,
            output_dir=tmp_path / "out_c",
            temp_root=tmp_path / "tmp_c",
            command_runner=runner_b,
            batch_size=90,
            cache_min_tokens=4500,
            cache_max_tokens=5000,  # 刻意設上限低於 ~5,500 tokens，驗證超限自動走軌道 C
        )
        res_c = await svc_c_over.process_video("https://www.youtube.com/watch?v=track_b", download_video=False)
        assert res_c.cue_count == 360
        # 軌道 C：Pass 1 (1) + Pass 2 四批並發 (4) = 5 次，且 Pass 2 system 不含完整逐字稿
        assert len(llm_c_over.calls) == 5
        assert "請產出 SUMMARY、KEYWORDS 與 GLOSSARY" in llm_c_over.calls[0]["user"]
        for call in llm_c_over.calls[1:]:
            assert "【完整影片逐字稿】" not in call["system"]
            assert "專有名詞譯名表與語氣設定" in call["system"]

        # --- 4. 軌道 C（service_tier="flex" 保護）：Flex 層不支援隱式快取，即使在 4,500~15,000 tokens 內也強制走軌道 C ---
        llm_flex = FakeTranslationLLMProvider(service_tier="flex")
        svc_flex = YouTubePipelineService(
            external_store=ext_store,
            bg_provider=llm_flex,
            output_dir=tmp_path / "out_flex",
            temp_root=tmp_path / "tmp_flex",
            command_runner=runner_b,
            batch_size=90,
        )
        res_flex = await svc_flex.process_video("https://www.youtube.com/watch?v=track_b", download_video=False)
        assert res_flex.cue_count == 360
        assert len(llm_flex.calls) == 5
        assert "請產出 SUMMARY、KEYWORDS 與 GLOSSARY" in llm_flex.calls[0]["user"]
        for call in llm_flex.calls[1:]:
            assert "【完整影片逐字稿】" not in call["system"]
            assert "專有名詞譯名表與語氣設定" in call["system"]
    finally:
        await db.close()
