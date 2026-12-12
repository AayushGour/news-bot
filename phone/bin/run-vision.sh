#!/data/data/com.termux/files/usr/bin/bash
# On-phone last-resort vision model (SmolVLM-500M) as an OpenAI-compatible
# server. -t 4 = the four big A53 cores (@2.0GHz; cpu4-7 are the little @1.5GHz
# cluster, and adding them drags the fast threads down on this heterogeneous
# CPU). 4 keeps the OCR burst fast while leaving headroom for the 9-service
# stack; -t 8 would starve it and gain little. -c 2048 context cap stays.
exec /data/data/com.termux/files/home/llama.cpp/build/bin/llama-server \
  -m /data/data/com.termux/files/home/models/SmolVLM-500M-Instruct-Q8_0.gguf \
  --mmproj /data/data/com.termux/files/home/models/mmproj-SmolVLM-500M-Instruct-f16.gguf \
  --host 127.0.0.1 --port 8099 -t 4 -c 2048 --no-webui
