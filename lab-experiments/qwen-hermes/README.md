# Qwen3.5-4B on Hermes Workshop

The GTX 1650 in [VM 101](../../proxmox/frez-pve/README.md) runs the
[text model](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/blob/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf)
with llama.cpp build 13681 (1d113fe07), CUDA 12.8 and driver 580.196.07.
The GGUF SHA-256 is `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4`.

The API listens on the guest's loopback interface. The transient systemd
unit runs as the regular guest user until stopped or the VM reboots.
Inside Hermes, check it with `curl -s http://127.0.0.1:8080/health`.
To stop it, use `sudo systemctl stop qwen-hermes`. To start it again
with the installed files, run the following in Hermes.

```sh
cd ~/qwen
sudo systemd-run --collect --unit=qwen-hermes --uid="$(id -un)" \
  --working-directory="$PWD" --setenv=HOME="$HOME" "$PWD/serve.sh"
```

From the repository root, run the benchmark over SSH. Leave the slot idle
during the test. The client executes in Hermes, so SSH latency is excluded.

```sh
ssh -J probook hermes-workshop python3 - < lab-experiments/qwen-hermes/bench.py
```

The script warms the model once and submits three passes of four uncached
token sequences to the native completion endpoint. Each request forces
128 generated tokens even if the model would normally stop earlier.
Server timings measure prompt processing and decoding. The client times
the first nonempty streamed content and the full request. This measures
throughput and latency, not answer quality.

## Server settings

```sh
./app/llama-server -m model.gguf -a qwen3.5-4b --host 127.0.0.1 --port 8080 \
  -ngl 99 -c 4096 -np 1 -b 512 -ub 256 -fa on --fit off --cache-ram 0 \
  --reasoning off --no-ui --cors-origins localhost -lv 4
```

llama.cpp reported 33/33 layers offloaded, a 2,603.50 MiB CUDA model
buffer, a 128 MiB KV cache and a 50.25 MiB recurrent state buffer.
The first server launch took 55.4 seconds. After a restart, the server
listened in 2.2 seconds. Its first chat request took 68.71 seconds for
54 input tokens and 1.01 seconds for 43 output tokens while the CUDA
cache grew. This startup cost is excluded from the warm measurements.

The chat check asked for average throughput across 240 requests in
12 seconds followed by 120 in 18 seconds. Qwen returned the correct
12 requests per second. See [chat.json](chat.json) for the response.

## 2026-12-25 results

Medians of three runs per input size from [results.jsonl](results.jsonl).

| Input tokens | First token (s) | Prompt tokens/s | Output tokens/s | Total (s) |
| ---: | ---: | ---: | ---: | ---: |
| 128 | 0.87 | 147.70 | 41.71 | 3.92 |
| 512 | 3.24 | 158.21 | 41.24 | 6.31 |
| 2048 | 13.03 | 157.18 | 40.08 | 16.20 |
| 3840 | 25.18 | 152.50 | 38.67 | 28.49 |

Across 327 [GPU samples](gpu.csv) taken about 500 ms apart, peak reported
memory was 2,896 MiB of 4,096 MiB, and peak temperature was 73 °C.
The same chat check after the benchmark took 0.532 seconds for input
and 1.010 seconds for output with zero cached prompt tokens.

The research journal lives in the private vault under `learn/telemetry/qwen/journal.md`.
