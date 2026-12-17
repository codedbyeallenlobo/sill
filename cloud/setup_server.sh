#!/usr/bin/env bash
# Sets up Qwen4-35B-A3B (QUASAR-QAT Q4_K_M GGUF, with vision) on a Vultr GPU server
# (Ubuntu 22.04/24.04, NVIDIA driver installed).
# 48 GB GPU (L40S/A40): default Q4_K_M.  32 GB (2x A16): QUANT=IQ3_XXS bash setup_server.sh
#
# The model server listens on 127.0.0.1 only: it is NOT reachable from the internet.
# Your PC reaches it through an SSH tunnel (see connect.ps1).
#
# Run as root on the server:   bash setup_server.sh
# Safe to run again: finished steps are skipped.
set -euo pipefail

REPO="QUASAR-QAT/Qwen4-35B-A3B-GGUF"
QUANT="${QUANT:-Q4_K_M}"
MMPROJ="mmproj-Qwen4-35B-A3B-Q8_0.gguf"
MODEL_DIR=/opt/models/qwen4
LLAMA_DIR=/opt/llama.cpp
PORT=8080
CTX="${CTX:-32768}"

say() { echo -e "\n=== $* ==="; }

say "1/5 Checking the GPU"
if ! command -v nvidia-smi >/dev/null || ! nvidia-smi >/dev/null 2>&1; then
  echo "No working NVIDIA driver. Redeploy with a Vultr GPU image that includes NVIDIA drivers." >&2
  exit 1
fi
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

say "2/5 Installing build tools and the CUDA toolkit"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q build-essential cmake git curl wget python3-venv libcurl4-openssl-dev
if ! command -v nvcc >/dev/null && [ ! -x /usr/local/cuda/bin/nvcc ]; then
  . /etc/os-release
  REPO_ID="ubuntu${VERSION_ID//./}"  # e.g. ubuntu2204
  wget -q "https://developer.download.nvidia.com/compute/cuda/repos/${REPO_ID}/x86_64/cuda-keyring_1.1-1_all.deb" -O /tmp/cuda-keyring.deb
  dpkg -i /tmp/cuda-keyring.deb
  apt-get update -q
  apt-get install -y -q cuda-toolkit
fi
export PATH=/usr/local/cuda/bin:$PATH

say "3/5 Building the latest llama.cpp with GPU support (takes ~10 min)"
if [ -d "$LLAMA_DIR/.git" ]; then git -C "$LLAMA_DIR" pull --ff-only; else git clone --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_DIR"; fi
cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build" -DGGML_CUDA=ON -DCMAKE_BUILD_TYPE=Release
cmake --build "$LLAMA_DIR/build" -j"$(nproc)" --target llama-server

say "4/5 Downloading the model ($QUANT + n-gram table + vision file)"
python3 -m venv /opt/hf
/opt/hf/bin/pip install -q -U "huggingface_hub[cli]"
mkdir -p "$MODEL_DIR"
/opt/hf/bin/hf download "$REPO" --include "*${QUANT}*.gguf" --include "$MMPROJ" --local-dir "$MODEL_DIR"
FIRST=$(ls "$MODEL_DIR"/*"${QUANT}"*-00001-of-*.gguf 2>/dev/null | head -n1 || true)
[ -z "$FIRST" ] && FIRST=$(ls "$MODEL_DIR"/*"${QUANT}"*.gguf | head -n1)
echo "model: $FIRST"
ls -lh "$MODEL_DIR"

say "5/5 Starting the model server (localhost only)"
cat > /etc/systemd/system/qwen4.service <<EOF
[Unit]
Description=Qwen4 llama.cpp server for Sill
After=network.target

[Service]
ExecStart=$LLAMA_DIR/build/bin/llama-server -m $FIRST --mmproj $MODEL_DIR/$MMPROJ --host 127.0.0.1 --port $PORT -ngl 99 -c $CTX -np 1 --jinja --no-webui
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now qwen4
systemctl restart qwen4

echo "Waiting for the model to load..."
for i in $(seq 1 90); do
  if curl -sf "http://127.0.0.1:$PORT/health" >/dev/null; then
    echo -e "\nREADY: Qwen4 is serving on 127.0.0.1:$PORT. Now run connect.ps1 on your PC."
    exit 0
  fi
  if ! systemctl is-active --quiet qwen4; then break; fi
  sleep 5
done
echo -e "\nThe server didn't come up. Last log lines:" >&2
journalctl -u qwen4 -n 40 --no-pager >&2
exit 1
