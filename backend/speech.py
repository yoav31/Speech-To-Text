# speech.py

import gc
import logging
import os
import re
import subprocess
import threading
import zlib
from string import punctuation
import nltk
import numpy as np
from nltk.corpus import stopwords
from nltk.tokenize import sent_tokenize, word_tokenize

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

NLTK_DATA_DIR = "/usr/local/share/nltk_data"

# Hebrew uses the ivrit-ai fine-tune; every other language uses the
# multilingual turbo model. Only one model is kept in memory at a time.
HEBREW_MODEL_DIR = os.getenv(
    "OPENVINO_WHISPER_DIR_HE",
    "/app/models/whisper-ivrit-turbo-ov",
)
DEFAULT_MODEL_DIR = os.getenv(
    "OPENVINO_WHISPER_DIR",
    "/app/models/whisper-large-v3-turbo-ov",
)
# Compiled GPU kernels are cached here so later loads skip recompilation.
OPENVINO_CACHE_DIR = os.getenv(
    "OPENVINO_CACHE_DIR",
    "/root/.cache/openvino",
)

_whisper_engine = None
_whisper_device = None
_whisper_model_dir = None
# Serializes model switching and inference across Flask request threads.
_whisper_lock = threading.Lock()


def ensure_nltk_data() -> None:
    if NLTK_DATA_DIR not in nltk.data.path:
        nltk.data.path.insert(0, NLTK_DATA_DIR)

    resources = [
        ("tokenizers/punkt", "punkt"),
        ("tokenizers/punkt_tab", "punkt_tab"),
        ("corpora/stopwords", "stopwords"),
    ]

    for resource_path, package_name in resources:
        try:
            nltk.data.find(resource_path)
        except (LookupError, OSError):
            logger.info("Downloading NLTK resource: %s", package_name)
            nltk.download(
                package_name,
                download_dir=NLTK_DATA_DIR,
                quiet=True,
            )


def model_dir_for_language(language: str) -> str:
    return HEBREW_MODEL_DIR if language == "he" else DEFAULT_MODEL_DIR


def init_whisper_engine(model_dir: str = DEFAULT_MODEL_DIR):
    """Load model_dir, replacing whatever model is currently loaded.

    Callers other than module import must hold _whisper_lock.
    """
    global _whisper_engine, _whisper_device, _whisper_model_dir

    import openvino_genai

    if not os.path.isdir(model_dir):
        raise FileNotFoundError(
            f"OpenVINO model directory not found: {model_dir}. "
            "Create the models first with: docker compose run --rm model-setup"
        )

    # Free the previous model before loading the next one, so only one
    # model occupies (shared) GPU memory at a time.
    if _whisper_engine is not None:
        logger.info("Unloading Whisper model %s", _whisper_model_dir)
        _whisper_engine = None
        _whisper_model_dir = None
        gc.collect()

    os.makedirs(OPENVINO_CACHE_DIR, exist_ok=True)

    for device in ("GPU", "CPU"):
        try:
            logger.info(
                "Initializing OpenVINO Whisper %s on %s",
                model_dir,
                device,
            )

            engine = openvino_genai.WhisperPipeline(
                model_dir,
                device,
                CACHE_DIR=OPENVINO_CACHE_DIR,
            )

            _whisper_engine = engine
            _whisper_device = device
            _whisper_model_dir = model_dir

            logger.info(
                "OpenVINO Whisper initialized successfully on %s",
                device,
            )
            return engine

        except Exception as exc:
            logger.warning(
                "OpenVINO initialization failed on %s: %s",
                device,
                exc,
            )

    raise RuntimeError("Failed to initialize OpenVINO Whisper on GPU or CPU")


def load_audio_16k(audio_path: str):
    """Decode any audio/video file to mono 16 kHz float32 (numpy array)."""
    cmd = [
        "ffmpeg",
        "-v", "error",
        "-i", audio_path,
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-f", "f32le",
        "-acodec", "pcm_f32le",
        "pipe:1",
    ]

    proc = subprocess.run(
        cmd,
        capture_output=True,
        check=False,
    )

    if proc.returncode != 0:
        raise RuntimeError(
            proc.stderr.decode(errors="replace")
            or "FFmpeg audio conversion failed"
        )

    audio = np.frombuffer(
        proc.stdout,
        dtype=np.float32,
    )

    if audio.size == 0:
        raise ValueError("Audio file contains no audio samples")

    return audio


# --- Long-audio handling -------------------------------------------------
# Whisper decodes long audio in 30 s windows on its own, cutting blindly.
# On recordings with long silences or noise this can trigger repetition
# loops ("אהההה…", "לא, לא, לא, …") that swallow a whole window. We instead
# cut the audio ourselves at the quietest points, skip silent chunks, and
# retry any chunk whose output looks like a loop.

SAMPLE_RATE = 16000
FRAME = SAMPLE_RATE // 10          # 100 ms energy frames
CHUNK_MAX_S = 28                   # stay below Whisper's 30 s window
CHUNK_MIN_S = 12                   # don't cut chunks shorter than this
SILENT_CHUNK_RATIO = 0.08          # chunk peak energy vs. file speech level
LOOP_RETRY_REPETITION_PENALTY = 1.15

_CHAR_RUN = re.compile(r"(\S)\1{7,}")          # same character 8+ times
_WORD = re.compile(r"[^\s.,!?;:\"()\-–]+")


def split_on_silence(audio):
    """Return [(start, end)] sample ranges cut at the quietest moments."""
    n_frames = len(audio) // FRAME
    if n_frames <= CHUNK_MAX_S * 10:
        return [(0, len(audio))]

    frames = audio[: n_frames * FRAME].reshape(n_frames, FRAME)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    # Smooth over 0.5 s so a cut lands in a real pause, not between syllables.
    smooth = np.convolve(rms, np.ones(5) / 5, mode="same")

    chunks = []
    start = 0
    while n_frames - start > CHUNK_MAX_S * 10:
        lo = start + CHUNK_MIN_S * 10
        hi = start + CHUNK_MAX_S * 10
        cut = lo + int(np.argmin(smooth[lo:hi]))
        chunks.append((start * FRAME, cut * FRAME))
        start = cut
    chunks.append((start * FRAME, len(audio)))

    # Drop chunks that are essentially silence: Whisper hallucinates text
    # ("תודה רבה", "Thank you.") on silent input.
    speech_level = np.percentile(rms, 90)
    voiced = []
    for s, e in chunks:
        peak = np.percentile(rms[s // FRAME: max(e // FRAME, s // FRAME + 1)], 95)
        if peak >= SILENT_CHUNK_RATIO * speech_level:
            voiced.append((s, e))
    return voiced


def looks_like_loop(text: str) -> bool:
    if _CHAR_RUN.search(text):
        return True
    words = _WORD.findall(text)
    # The same 1-4 word phrase repeated back-to-back many times.
    for n in range(1, 5):
        needed = 6 if n == 1 else 4
        repeats = 1
        for i in range(n, len(words) - n + 1, n):
            if words[i:i + n] == words[i - n:i]:
                repeats += 1
                if repeats >= needed:
                    return True
            else:
                repeats = 1
    # Whisper's own heuristic: looped text compresses unusually well.
    data = text.encode("utf-8")
    return len(data) > 200 and len(data) / len(zlib.compress(data)) > 2.6


def collapse_repetitions(text: str) -> str:
    """Last resort for a chunk that still loops: keep one copy of a repeat."""
    text = _CHAR_RUN.sub(lambda m: m.group(1) * 2, text)
    for n in range(8, 0, -1):
        phrase = r"([^\s.,!?]+(?:[\s,]+[^\s.,!?]+){%d})" % (n - 1)
        text = re.sub(phrase + r"(?:[\s,.!?]+\1\b){2,}", r"\1", text)
    return text


def _generate_text(audio_chunk, language: str, **config) -> str:
    result = _whisper_engine.generate(
        audio_chunk.tolist(),
        language=f"<|{language}|>",
        task="transcribe",
        **config,
    )
    texts = getattr(result, "texts", None)
    if texts is None:
        return str(result).strip()
    return " ".join(p.strip() for p in texts if p and p.strip()).strip()


def _transcribe_chunks(audio, language: str) -> str:
    """Must be called while holding _whisper_lock."""
    parts = []
    chunks = split_on_silence(audio)
    for idx, (s, e) in enumerate(chunks):
        chunk = audio[s:e]
        text = _generate_text(chunk, language)
        if looks_like_loop(text):
            logger.warning(
                "Repetition loop in chunk %d/%d (%.0f-%.0fs), retrying",
                idx + 1, len(chunks), s / SAMPLE_RATE, e / SAMPLE_RATE,
            )
            text = _generate_text(
                chunk,
                language,
                repetition_penalty=LOOP_RETRY_REPETITION_PENALTY,
            )
            if looks_like_loop(text):
                logger.warning("Chunk %d still loops, collapsing repeats", idx + 1)
                text = collapse_repetitions(text)
        # Near-silent chunks come back as just "..." — keep only real words.
        if re.search(r"\w", text):
            parts.append(text)
    return " ".join(parts).strip()


ensure_nltk_data()
# Preload the Hebrew model (the most common case) so startup fails fast
# if the GPU/model setup is broken.
init_whisper_engine(HEBREW_MODEL_DIR)


def transcribe_audio(audio_path: str, user_language: str = None):
    audio = load_audio_16k(audio_path)

    language = user_language or "en"
    model_dir = model_dir_for_language(language)

    with _whisper_lock:
        if _whisper_model_dir != model_dir:
            init_whisper_engine(model_dir)

        logger.info(
            "Transcribing audio using OpenVINO %s on %s, language=%s",
            _whisper_model_dir,
            _whisper_device,
            language,
        )

        text = _transcribe_chunks(audio, language)

    return text, language


def summarize_nltk_freq(text: str, num_sentences: int = 3) -> str:
    sentences = sent_tokenize(text)

    if len(sentences) <= num_sentences:
        return text.strip()

    words = word_tokenize(text.lower())
    stop_words = set(stopwords.words("english") + list(punctuation))

    freq: dict[str, float] = {}

    for word in words:
        if word not in stop_words:
            freq[word] = freq.get(word, 0) + 1

    max_freq = max(freq.values(), default=1)

    for word in freq:
        freq[word] /= max_freq

    scores: dict[int, float] = {}

    for idx, sentence in enumerate(sentences):
        for word in word_tokenize(sentence.lower()):
            if word in freq:
                scores[idx] = scores.get(idx, 0.0) + freq[word]

    top_indices = sorted(
        sorted(scores, key=scores.get, reverse=True)[:num_sentences]
    )

    return " ".join(
        sentences[i].strip()
        for i in top_indices
        if sentences[i].strip()
    )


def chunk_sentences(text: str, max_chars: int = 1000) -> list[str]:
    sentences = sent_tokenize(text)
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        potential = (
            f"{current} {sentence}".strip()
            if current
            else sentence
        )

        if len(potential) > max_chars:
            if current:
                chunks.append(current)
            current = sentence
        else:
            current = potential

    if current:
        chunks.append(current)

    return chunks


def translate_google(text: str, src: str, dest: str) -> str:
    from deep_translator import GoogleTranslator

    chunks = chunk_sentences(text, max_chars=1000)
    translated: list[str] = []

    lang_map = {
        "en": "english",
        "he": "hebrew",
        "ru": "russian",
    }

    source_lang = lang_map.get(src, src)
    target_lang = lang_map.get(dest, dest)

    for chunk in chunks:
        try:
            translator = GoogleTranslator(
                source=source_lang,
                target=target_lang,
            )
            result = translator.translate(chunk)
            translated.append(result if result else chunk)

        except Exception as exc:
            logger.error(
                "[translate_google] Error translating chunk: %s",
                exc,
            )
            translated.append(chunk)

    return " ".join(translated)


def translate(transcribe: str, source_lang: str, target_lang: str):
    text = transcribe

    if source_lang != target_lang:
        text = translate_google(
            text,
            src=source_lang,
            dest=target_lang,
        )

    return text


def summarize_audio(
    transcribe: str,
    source_lang: str,
    target_lang: str,
) -> str:
    summary = summarize_nltk_freq(
        transcribe,
        num_sentences=5,
    )

    if source_lang != target_lang:
        summary = translate_google(
            summary,
            src=source_lang,
            dest=target_lang,
        )

    return summary
