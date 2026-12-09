import asyncio
import base64
import gc
import io
import math
import os
import re
import struct
import subprocess
import tempfile
import threading
import wave
from typing import Any, Dict, List, Optional, Tuple

import httpx
from app.core.config import settings


_SAPI_LOCK = threading.Lock()
_CACHED_SAPI_VOICES: Optional[List[Dict[str, str]]] = None

EDGE_NEURAL_VOICES: Dict[str, Tuple[str, str, str]] = {
    # lang_code: (voice_id, locale, display_label)
    "en": ("en-IN-NeerjaNeural", "en-IN", "Neerja (Indian English, en-IN)"),
    "hi": ("hi-IN-SwaraNeural", "hi-IN", "Swara (Hindi, hi-IN)"),
    "mr": ("mr-IN-AarohiNeural", "mr-IN", "Aarohi (Marathi, mr-IN)"),
}

STT_LOCALES: Dict[str, str] = {
    "en": "en-IN",
    "hi": "hi-IN",
    "mr": "mr-IN",
}


class SpeechVoiceUnavailableError(RuntimeError):
    """Raised when no authentic voice for the requested language is available."""


def _generate_fallback_wav(duration_s: float = 0.8) -> bytes:
    """Pure-Python 16kHz mono PCM WAV fallback for tests/headless English cues."""
    sample_rate = 16000
    num_samples = max(1600, int(sample_rate * duration_s))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for idx in range(num_samples):
            t = idx / sample_rate
            freq = 523.25 if idx < num_samples // 2 else 659.25
            env = math.sin(math.pi * (idx / num_samples))
            val = int(6000 * env * math.sin(2 * math.pi * freq * t))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def get_installed_sapi_voices() -> List[Dict[str, str]]:
    """Inspects locally installed Windows SAPI voices via thread-safe registry lookup."""
    global _CACHED_SAPI_VOICES
    if _CACHED_SAPI_VOICES is not None:
        return _CACHED_SAPI_VOICES
    voices_out: List[Dict[str, str]] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech\Voices\Tokens") as root_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root_key, idx)
                    with winreg.OpenKey(root_key, sub_name) as tok_key:
                        try:
                            desc, _ = winreg.QueryValueEx(tok_key, "")
                        except Exception:
                            desc = sub_name
                        lang_hex = ""
                        try:
                            with winreg.OpenKey(tok_key, "Attributes") as attr_key:
                                lang_val, _ = winreg.QueryValueEx(attr_key, "Language")
                                lang_hex = str(lang_val or "").strip()
                        except Exception:
                            pass
                        voices_out.append({"description": str(desc).strip(), "language_hex": lang_hex})
                    idx += 1
                except OSError:
                    break
    except Exception:
        voices_out = []
    _CACHED_SAPI_VOICES = voices_out
    return voices_out


def _find_sapi_voice_for_language(language: str) -> Optional[str]:
    """
    Strictly matches only voices native to the requested language.
    Never returns an en-US voice for Marathi or Hindi.
    """
    voices = get_installed_sapi_voices()
    if language == "hi":
        for v in voices:
            if "hindi" in v["description"].lower() or v["language_hex"].lower() == "439":
                return v["description"]
        return None
    if language == "mr":
        for v in voices:
            if "marathi" in v["description"].lower() or v["language_hex"].lower() == "44e":
                return v["description"]
        return None
    for v in voices:
        if "en-in" in v["description"].lower() or v["language_hex"].lower() == "4009":
            return v["description"]
    for v in voices:
        if "zira" in v["description"].lower() or "david" in v["description"].lower() or "english" in v["description"].lower():
            return v["description"]
    return None


def _synthesize_edge_neural_mp3(text: str, language: str) -> Optional[bytes]:
    """
    Synthesizes conversational Indian-accented MP3 audio using free Microsoft Edge Neural TTS:
      - mr -> mr-IN-AarohiNeural
      - hi -> hi-IN-SwaraNeural
      - en -> en-IN-NeerjaNeural
    Executed inside a dedicated worker thread so asyncio.run never collides with FastAPI's loop.
    """
    voice_cfg = EDGE_NEURAL_VOICES.get(language, EDGE_NEURAL_VOICES["en"])
    voice_id = voice_cfg[0]
    result: Dict[str, Any] = {"data": None}

    async def _run():
        import edge_tts

        comm = edge_tts.Communicate(text, voice=voice_id, rate="-6%")
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk["data"])
        if len(buf) > 128:
            result["data"] = bytes(buf)

    def _worker():
        try:
            asyncio.run(_run())
        except Exception:
            result["data"] = None

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    t.join(timeout=12.0)
    return result["data"]


def _synthesize_windows_sapi_wav(text: str, language: str = "en") -> Optional[bytes]:
    """
    Synthesizes spoken WAV audio locally via Windows SAPI COM ONLY when a matching
    language voice is genuinely installed. Never reads Hindi or Marathi via en-US.
    """
    matched_desc = _find_sapi_voice_for_language(language)
    if not matched_desc:
        return None

    clean = re.sub(r"\[.*?\]|[*_#]", "", text or "").strip()
    if not clean:
        return None

    with _SAPI_LOCK:
        tmp_path = None
        co_init = False
        voice = stream = voices = selected = v = None
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            co_init = True
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Rate = 0

            voices = voice.GetVoices()
            for v in voices:
                if (v.GetDescription() or "").strip() == matched_desc:
                    selected = v
                    break
            if selected is not None:
                voice.Voice = selected

            stream = win32com.client.Dispatch("SAPI.SpFileStream")
            fd, tmp_path = tempfile.mkstemp(suffix=".wav", prefix="care_tts_")
            os.close(fd)
            stream.Open(tmp_path, 3)  # SSFMCreateForWrite
            voice.AudioOutputStream = stream
            voice.Speak(clean)
            stream.Close()

            if os.path.exists(tmp_path):
                with open(tmp_path, "rb") as f:
                    wav_bytes = f.read()
                if len(wav_bytes) > 128:
                    return wav_bytes
        except Exception:
            return None
        finally:
            v = None
            selected = None
            voices = None
            if voice is not None:
                try:
                    voice.AudioOutputStream = None
                except Exception:
                    pass
            voice = None
            stream = None
            gc.collect()
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            if co_init:
                try:
                    import pythoncom
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
    return None


def _is_edge_tts_installed() -> bool:
    try:
        import edge_tts  # noqa: F401
        return True
    except Exception:
        return False


def _is_speech_recognition_installed() -> bool:
    try:
        import speech_recognition  # noqa: F401
        return True
    except Exception:
        return False


class SpeechService:
    """
    Multilingual Speech Service (Recordable Indian TTS + Audio-Capture STT).
    Supports Sarvam AI (when configured), Microsoft Edge Neural Indian voices
    (`mr-IN-AarohiNeural`, `hi-IN-SwaraNeural`, `en-IN-NeerjaNeural`), and
    language-strict SAPI fallback. Never reads Marathi or Hindi through en-US voices.
    """

    def __init__(self):
        self.provider = settings.SPEECH_PROVIDER
        self.sarvam_key = settings.SARVAM_API_KEY
        self.elevenlabs_key = settings.ELEVENLABS_API_KEY

    def _has_real_sarvam_key(self) -> bool:
        return (
            self.provider == "sarvam"
            and bool(self.sarvam_key)
            and not self.sarvam_key.startswith("demo_")
            and not self.sarvam_key.startswith("your-")
        )

    def get_language_capabilities(self) -> Dict[str, Dict[str, Any]]:
        """Reports accurate per-language TTS voice and STT recognition locale capabilities."""
        sarvam_ready = self._has_real_sarvam_key()
        edge_ready = _is_edge_tts_installed()
        stt_backend_ready = _is_speech_recognition_installed()

        def _entry(lang_code: str, label: str) -> Dict[str, Any]:
            stt_locale = STT_LOCALES.get(lang_code, "en-IN")
            sapi_match = _find_sapi_voice_for_language(lang_code)
            edge_voice_id, edge_locale, edge_label = EDGE_NEURAL_VOICES.get(
                lang_code, EDGE_NEURAL_VOICES["en"]
            )
            if sarvam_ready:
                return {
                    "language": lang_code,
                    "label": label,
                    "stt_locale": stt_locale,
                    "stt_backend_available": stt_backend_ready,
                    "tts_recordable": True,
                    "native_voice_available": True,
                    "provider": "sarvam",
                    "voice_name": f"Sarvam ({stt_locale})",
                    "limitation": None,
                }
            if edge_ready:
                return {
                    "language": lang_code,
                    "label": label,
                    "stt_locale": stt_locale,
                    "stt_backend_available": stt_backend_ready,
                    "tts_recordable": True,
                    "native_voice_available": True,
                    "provider": "edge_neural_tts",
                    "voice_name": edge_label,
                    "voice_id": edge_voice_id,
                    "locale": edge_locale,
                    "limitation": None,
                }
            if sapi_match:
                return {
                    "language": lang_code,
                    "label": label,
                    "stt_locale": stt_locale,
                    "stt_backend_available": stt_backend_ready,
                    "tts_recordable": True,
                    "native_voice_available": True,
                    "provider": "windows_sapi",
                    "voice_name": sapi_match,
                    "limitation": None,
                }
            return {
                "language": lang_code,
                "label": label,
                "stt_locale": stt_locale,
                "stt_backend_available": stt_backend_ready,
                "tts_recordable": False,
                "native_voice_available": False,
                "provider": "unavailable",
                "voice_name": "Unavailable",
                "limitation": (
                    f"No native {label} ({stt_locale}) voice is currently available on this host. "
                    "English SAPI voices will NOT be substituted for Hindi/Marathi prompts; "
                    "readable question text and speech/text input remain active."
                ),
            }

        return {
            "en": _entry("en", "Indian English"),
            "hi": _entry("hi", "Hindi"),
            "mr": _entry("mr", "Marathi"),
        }

    async def text_to_speech(self, text: str, language: str = "en") -> Dict[str, Any]:
        return {
            "text": text,
            "language": language,
            "provider": self.provider,
            "audio_url": f"/api/v1/conversation/tts?lang={language}&text={base64.urlsafe_b64encode(text[:120].encode()).decode()}",
            "format": "audio/mpeg",
            "duration_est_seconds": max(2, len(text.split()) // 2),
        }

    def synthesize_audio_with_meta(self, text: str, language: str = "en") -> Tuple[bytes, str, Dict[str, Any]]:
        """
        Synthesizes real playable recordable audio bytes in the intended Indian language.
        Never reads Marathi or Hindi through an en-US voice.
        """
        caps = self.get_language_capabilities()
        lang_cap = caps.get(language, caps["en"])
        clean = re.sub(r"\[.*?\]|[*_#]", "", text or "").strip()
        if not clean:
            return _generate_fallback_wav(0.5), "audio/wav", lang_cap

        # 1. Optional Sarvam AI TTS when real key is configured
        if self._has_real_sarvam_key():
            try:
                lang_code = STT_LOCALES.get(language, "en-IN")
                resp = httpx.post(
                    "https://api.sarvam.ai/text-to-speech",
                    headers={"api-subscription-key": self.sarvam_key},
                    json={"inputs": [clean[:500]], "target_language_code": lang_code},
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    audios = resp.json().get("audios") or []
                    if audios:
                        return base64.b64decode(audios[0]), "audio/wav", lang_cap
            except Exception:
                pass

        # 2. Free Microsoft Edge Neural Indian voices (mr-IN-AarohiNeural, hi-IN-SwaraNeural, en-IN-NeerjaNeural)
        if _is_edge_tts_installed():
            mp3_bytes = _synthesize_edge_neural_mp3(clean, language=language)
            if mp3_bytes:
                edge_voice_id, edge_locale, edge_label = EDGE_NEURAL_VOICES.get(
                    language, EDGE_NEURAL_VOICES["en"]
                )
                return (
                    mp3_bytes,
                    "audio/mpeg",
                    {
                        **lang_cap,
                        "native_voice_available": True,
                        "tts_recordable": True,
                        "provider": "edge_neural_tts",
                        "voice_name": edge_label,
                        "voice_id": edge_voice_id,
                        "locale": edge_locale,
                        "limitation": None,
                    },
                )

        # 3. Language-strict local Windows SAPI fallback (NEVER uses en-US for hi/mr)
        sapi_wav = _synthesize_windows_sapi_wav(clean, language=language)
        if sapi_wav:
            return sapi_wav, "audio/wav", lang_cap

        # 4. Headless English cue vs truthful limitation for Marathi/Hindi
        if language in ("hi", "mr"):
            raise SpeechVoiceUnavailableError(
                f"No native {lang_cap['label']} ({lang_cap['stt_locale']}) prompt voice could be synthesized right now. "
                "Prompts are kept readable on screen without falling back to an en-US voice."
            )

        est_dur = min(2.5, max(0.6, len(clean.split()) * 0.15))
        return _generate_fallback_wav(est_dur), "audio/wav", {**lang_cap, "native_voice_available": False}

    def synthesize_audio_bytes(self, text: str, language: str = "en") -> Tuple[bytes, str]:
        audio_bytes, media_type, _meta = self.synthesize_audio_with_meta(text, language=language)
        return audio_bytes, media_type

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/wav",
        language: str = "en",
    ) -> Dict[str, Any]:
        """
        Transcribes captured patient microphone audio using the exact requested Indian locale
        (en-IN, hi-IN, or mr-IN). Raises ValueError for unintelligible/silent audio and
        RuntimeError if the STT engine is unreachable.
        """
        if not audio_bytes or len(audio_bytes) < 256:
            raise ValueError("Captured microphone clip is too short or empty. Please speak your answer again or type below.")

        lang_code = language if language in STT_LOCALES else "en"
        locale = STT_LOCALES[lang_code]

        try:
            import speech_recognition as sr
        except ImportError as exc:
            raise RuntimeError("Backend SpeechRecognition library is not installed.") from exc

        wav_path = None
        src_path = None
        try:
            # Ensure 16kHz mono 16-bit PCM WAV for SpeechRecognition
            if "wav" in (mime_type or "").lower() and audio_bytes[:4] == b"RIFF":
                fd, wav_path = tempfile.mkstemp(suffix=".wav", prefix="care_stt_")
                os.close(fd)
                with open(wav_path, "wb") as f:
                    f.write(audio_bytes)
            else:
                import imageio_ffmpeg

                ext = ".webm" if "webm" in (mime_type or "").lower() else ".ogg"
                fd_s, src_path = tempfile.mkstemp(suffix=ext, prefix="care_stt_src_")
                os.close(fd_s)
                with open(src_path, "wb") as f:
                    f.write(audio_bytes)
                fd_w, wav_path = tempfile.mkstemp(suffix=".wav", prefix="care_stt_")
                os.close(fd_w)
                ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
                subprocess.run(
                    [ffmpeg_exe, "-y", "-i", src_path, "-ac", "1", "-ar", "16000", wav_path],
                    capture_output=True,
                    check=True,
                    timeout=20,
                )

            # Check PCM energy so complete silence produces a clear, honest error before calling cloud STT
            with wave.open(wav_path, "rb") as wf:
                frames = wf.readframes(wf.getnframes())
                if len(frames) >= 2:
                    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
                    peak = max((abs(s) for s in samples), default=0)
                    if peak < 120:
                        raise ValueError(
                            "No audible speech detected in the captured microphone clip. Please check your microphone and try speaking again or type your answer."
                        )

            recog = sr.Recognizer()
            with sr.AudioFile(wav_path) as source:
                recorded = recog.record(source)

            try:
                transcript = recog.recognize_google(recorded, language=locale)
            except sr.UnknownValueError as uve:
                raise ValueError(
                    f"Could not clearly recognize your spoken reply in {locale}. You can listen to your captured clip, retry recognition, or type your answer."
                ) from uve
            except sr.RequestError as re_err:
                raise RuntimeError(
                    f"Speech recognition service unreachable for {locale}. Your captured audio is preserved; retry or type your answer."
                ) from re_err

            cleaned = (transcript or "").strip()
            if not cleaned:
                raise ValueError(f"Empty transcription returned for {locale}. Please retry or type your answer.")

            return {
                "transcript": cleaned,
                "language": lang_code,
                "locale": locale,
                "provider": "google_web_speech_backend",
            }
        finally:
            for p in (src_path, wav_path):
                if p and os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass

    async def speech_to_text(self, audio_data: bytes, language: Optional[str] = None) -> Dict[str, Any]:
        return self.transcribe_audio_bytes(audio_data, mime_type="audio/wav", language=language or "en")


speech_service = SpeechService()
