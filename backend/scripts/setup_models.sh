#!/bin/sh
# Downloads the Whisper models from Hugging Face and converts them to
# OpenVINO IR (fp16) under /models. Already-converted models are skipped.
#
# Run via Docker Compose (no local Python needed):
#   docker compose run --rm model-setup
set -e

# "<Hugging Face model id> <output folder>"
MODELS="
ivrit-ai/whisper-large-v3-turbo whisper-ivrit-turbo-ov
openai/whisper-large-v3-turbo whisper-large-v3-turbo-ov
"

is_ready() {
    [ -f "/models/$1/openvino_encoder_model.xml" ] &&
    [ -f "/models/$1/openvino_decoder_model.xml" ] &&
    [ -f "/models/$1/openvino_tokenizer.xml" ] &&
    [ -f "/models/$1/openvino_detokenizer.xml" ]
}

missing=0
echo "$MODELS" | while read -r repo dir; do
    [ -z "$repo" ] && continue
    is_ready "$dir" || exit 1
done || missing=1

if [ "$missing" -eq 0 ]; then
    echo "All models are already converted in ./backend/models - nothing to do."
    exit 0
fi

echo "Installing conversion tools (one-time, a few minutes)..."
pip install -q --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
# Must match the openvino-genai version in backend/requirements.txt.
pip install -q --no-cache-dir \
    "optimum-intel[openvino]" \
    "openvino==2026.4.1" \
    "openvino-tokenizers~=2026.4.1"
# torchvision gets pulled in with a version that doesn't match the CPU
# torch build and breaks the export; Whisper doesn't need it.
pip uninstall -y -q torchvision || true

echo "$MODELS" | while read -r repo dir; do
    [ -z "$repo" ] && continue
    if is_ready "$dir"; then
        echo "[skip] $dir already exists"
        continue
    fi
    echo "[convert] $repo -> backend/models/$dir (download ~1.6 GB)"
    rm -rf "/models/$dir"
    optimum-cli export openvino --model "$repo" --weight-format fp16 "/models/$dir"
    is_ready "$dir" || { echo "Conversion of $repo failed"; exit 1; }
done

echo "Done. Models are in ./backend/models"
