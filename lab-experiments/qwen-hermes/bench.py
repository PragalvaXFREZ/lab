"""Benchmark a single local llama-server slot. Run inside Hermes."""
import json
import time
import urllib.request


def post(path, **options):
    body = json.dumps(options).encode()
    req = urllib.request.Request("http://127.0.0.1:8080/" + path, body,
                                 {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=180)


def trial(tokens, length, output):
    start = time.perf_counter()
    first = None
    with post("completion", prompt=tokens[:length], n_predict=output,
              temperature=0, seed=42, cache_prompt=False, ignore_eos=True,
              stream=True) as response:
        for line in response:
            if not line.startswith(b"data: ") or line.startswith(b"data: [DONE]"):
                continue
            event = json.loads(line[6:])
            if first is None and event.get("content"):
                first = time.perf_counter() - start
            if event.get("stop"):
                timings = event["timings"]
                if timings["prompt_n"] != length or timings["predicted_n"] != output:
                    raise ValueError(timings)
                return dict(prompt=length, output=output, ttft_s=first,
                            total_s=time.perf_counter() - start,
                            prefill_tps=timings["prompt_per_second"],
                            decode_tps=timings["predicted_per_second"])
    raise RuntimeError("Missing final timing event")


def main():
    text = "".join(f"Record {i}: worker {i % 7} completed {i * 5} jobs.\n"
                   for i in range(500))
    with post("tokenize", content=text, add_special=False) as response:
        tokens = json.load(response)["tokens"]
    trial(tokens, 64, 16)
    for run in range(1, 4):
        for length in (128, 512, 2048, 3840):
            print(json.dumps(dict(run=run, **trial(tokens, length, 128))), flush=True)


if __name__ == "__main__":
    main()
