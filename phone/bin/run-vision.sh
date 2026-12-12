#!/data/data/com.termux/files/usr/bin/bash
# On-phone last-resort vision model (SmolVLM-500M) as an OpenAI-compatible
# server. Thread- and context-capped so it cannot starve the 9-service stack.
exec /data/data/com.termux/files/home/llama.cpp/build/bin/llama-server \
  -m /data/data/com.termux/files/home/models/SmolVLM-500M-Instruct-Q8_0.gguf \
  --mmproj /data/data/com.termux/files/home/models/mmproj-SmolVLM-500M-Instruct-f16.gguf \
  --host 127.0.0.1 --port 8099 -t 2 -c 2048 --no-webui
