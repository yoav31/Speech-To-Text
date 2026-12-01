<h1 align="center">🎙️ Speech to text Conversion for oral histories & interviews</h1>

<p align="center">
  <em>Preserving the legacy of World War II veterans through AI-powered transcription, translation, and summarization.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Frontend-React.js-blue" alt="React">
  <img src="https://img.shields.io/badge/Backend-Python_Flask-green" alt="Flask">
  <img src="https://img.shields.io/badge/Database-PostgreSQL-336791" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/AI-Whisper_on_OpenVINO-lightgrey" alt="Whisper">
  <img src="https://img.shields.io/badge/Container-Docker-2496ED" alt="Docker">
</p>

---

## 📖 Overview

**Motivation:**
Personal testimonies of soldiers from World War II are an invaluable historical source. However, many are in old formats, spoken in various languages, and remain inaccessible to the general public. In the digital age, preserving this heritage and making it accessible to diverse audiences is of immense importance.

**Goal:**
Develop an end-to-end containerized system for the **Jewish World War II Museum** to transcribe, translate, and summarize historical testimonies into multiple languages, facilitating deeper understanding and historical research.

## ✨ Features

- **Audio & Video Uploads:** Upload audio and video testimony files with automatic conversion/extraction (`FFmpeg`, `moviepy`, `pydub`).
- **AI Transcription with Hardware Acceleration:** Whisper models running on `OpenVINO GenAI` — on an Intel GPU when available, otherwise on the CPU. Hebrew uses [`ivrit-ai/whisper-large-v3-turbo`](https://huggingface.co/ivrit-ai/whisper-large-v3-turbo) (fine-tuned for Hebrew); English and Russian use [`openai/whisper-large-v3-turbo`](https://huggingface.co/openai/whisper-large-v3-turbo). Long recordings are split at silences, and repetition loops are detected and retried.
- **Smart Summarization:** Generates extractive summaries of testimonies using `NLTK`.
- **Multilingual Support:** Transcripts and summaries are accessible in **Hebrew, English, and Russian** via Google Translator (`deep-translator`).
- **Keyword Search:** Search across video names, transcripts, and summaries in PostgreSQL to locate relevant testimonies.
- **Docker-First Deployment:** Full multi-container setup (`db`, `backend`, `frontend`) managed via Docker Compose and environment variables.

## 🛠️ Tech Stack

### Frontend
- **React.js & Nginx:** Built into static assets and served via Nginx inside Docker.

### Backend
- **Python Flask:** RESTful API server (`/upload`, `/transcribe`, `/summarize`, `/search`, `/videos`, `/delete`) with structured `logging`.
- **Media & AI / NLP:**
  - `openvino-genai` (Whisper inference on Intel GPU / CPU)
  - `NLTK` (`punkt_tab`, `stopwords`)
  - `deep-translator`
  - `FFmpeg`, `moviepy`, `pydub`

### Database & Infrastructure
- **PostgreSQL:** Relational database (`psycopg2-binary`) with persistent Docker volume storage.
- **Docker & Docker Compose:** Containerized orchestration for database, backend API, and frontend web app.

## ⚙️ System Architecture

The platform runs as containerized services orchestrated with Docker Compose:

1. **Frontend (`my-app` / Nginx):** Web interface for uploading media files, viewing/translating/summarizing transcripts, and searching testimonies.
2. **Backend (`Flask`):** Handles file ingestion, audio extraction/conversion, Whisper transcription, translation, summarization, and API routes.
3. **Database (`PostgreSQL`):** Stores testimony metadata, source language, transcripts, and summaries per language.
4. **Volumes:** Persistent storage for PostgreSQL data (`pgdata`), uploaded files (`uploads/`), and model cache/OpenVINO models.

## 🚀 Running with Docker

**Requirements:** [Docker](https://docs.docker.com/get-docker/) with Docker Compose, ~8 GB of free disk space, and 8 GB+ RAM (16 GB recommended). No local Python or Node.js is needed.

### 1. Configure

Copy the example environment file and set a database password:

```bash
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
```

Then edit `.env` and change `POSTGRES_PASSWORD`.

### 2. Download the Whisper models (one time)

The models (~3.2 GB) are not stored in Git. This command downloads them from Hugging Face and converts them to OpenVINO format into `backend/models/`:

```bash
docker compose run --rm model-setup
```

It takes roughly 10–20 minutes, depending on your connection. Running it again skips models that already exist.

### 3. Start the app

```bash
docker compose up -d --build
```

| Service  | URL                     |
|----------|-------------------------|
| Web app  | http://localhost:3000   |
| API      | http://localhost:5000   |

The backend loads the model on startup (first start ≈ 30–60 s). Follow it with `docker compose logs -f backend` until you see `OpenVINO Whisper initialized successfully`.

### Optional: Intel GPU acceleration (Windows + WSL2)

By default transcription runs on the **CPU**, which works on any machine. On Windows with an Intel GPU (Iris Xe / Arc), you can run it on the GPU instead — roughly 1.5–2× faster.

**Requirements** (no changes inside WSL are needed — the Intel GPU runtime is already included in the backend image):

- Windows 11, or an up-to-date Windows 10
- Docker Desktop using the **WSL 2** backend (the default; *Settings → General → Use the WSL 2 based engine*)
- A recent Intel graphics driver installed on Windows (from Windows Update or [Intel](https://www.intel.com/content/www/us/en/download-center/home.html))

**Run:**

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

To make this the default, uncomment `COMPOSE_FILE` in `.env`.

**Check that it works:**

```bash
docker compose logs backend
```

Look for the line `OpenVINO Whisper initialized successfully ...`:

- `... on GPU` — the GPU is in use.
- `... on CPU` — the GPU couldn't be initialized and the backend fell back to the CPU (it still works, just slower). The line before it shows the reason. The usual fix is updating the Intel graphics driver on Windows.

**Troubleshooting:**

| Symptom | Cause | Fix |
|---|---|---|
| Backend falls back to `on CPU` | Old Intel driver, or no supported Intel GPU | Update the Intel graphics driver, then `docker compose restart backend` |
| Container fails to start: `/dev/dxg: no such file or directory` | Not running Docker Desktop on WSL 2 (e.g. Hyper-V backend, Linux, macOS) | Switch Docker Desktop to the WSL 2 engine, or start without `docker-compose.gpu.yml` to run on the CPU |
| Task Manager shows no GPU usage for any process | Windows doesn't attribute GPU work inside WSL to a process | Open *Performance → GPU* and switch one graph to **Compute** |

This GPU setup is for Windows (WSL 2) only. Native Linux and macOS run on the CPU.

### Notes

- Uploading a file whose name was already transcribed returns the stored transcript without running the model again. Delete the video in the app to re-transcribe it.
- Translation uses Google Translate via `deep-translator`, so transcripts are sent to Google when translating.
- To reset the database (deletes all transcripts): `docker compose down -v`. The models in `backend/models/` are kept.

## 👥 Team & Acknowledgments

This project was developed and presented at **SCE Tech Fest 25** (Innovation Sustainability Community, SCE - Shamoon College of Engineering).

- **Developers:** Yoav Haviv Vaknin & Dimitri Shpak
- **Academic Advisors:** Mr. Idan Tubis, Prof. Shlomo Grinberg

---
<p align="center"><i>Ensuring valuable historical records remain accessible for future generations.</i></p>  
