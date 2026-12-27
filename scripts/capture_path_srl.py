"""Local, offline, predicate-conditioned English PropBank capture for path auditing."""

import argparse
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path

MODEL = "cu-kairos/propbank_srl_seq2seq_t5_small"
REVISION = "432cd746c0c3882ee5de38e0ff384e5b36f54856"
FILES = {
    "config.json": "3ce4b7810c9c8dc3a2ea33c6e5dee80432b673e34286e5f9930a9fd0782517a2",
    "generation_config.json": "a248d3a0acda86205d67319d283b61a3de48ba873be032069e0df83aba6a92d8",
    "model.safetensors": "aa4a726b6bdd69e768628cf56edba87fdb3595bb78fd6c387539dfb8712f0fd3",
    "tokenizer.json": "d8e176c25e17d19d7c80b1d30271797ba78803cd251c007727a2ee2a97460f5c",
    "tokenizer_config.json": "df5a19f7ba151c97e16273eb17cab3f8e316e5916c0ced38f6eb92b9dd5c22ee",
    "special_tokens_map.json": "7a1985a994c41886db38c719d2a3d2f40606663cc19d7c5d6a85d349320e06d2",
    "spiece.model": "d60acb128cf7b7f2536e8f38a5b18a05535c9e14c7a355904270e15b0945ea86",
}


def prompts(materials, syntax):
    """Each verb is queried without question, answers, link candidates or labels."""
    requests = []
    for key, text in sorted(materials.items()):
        tokens = syntax[text]
        for token in tokens:
            if token["pos"] != "VERB" and not (
                token["pos"] == "AUX" and token["dep"] in {"ROOT", "conj"}
            ):
                continue
            predicate = text[token["start"] : token["end"]]
            words = [
                text[w["start"] : w["end"]] if w != token else f"[{predicate}]"
                for w in tokens
                if w["sent"] == token["sent"]
            ]
            requests.append(
                {
                    "id": key,
                    "line": 1 + token["sent"],
                    "predicate": [token["start"], token["end"]],
                    "prompt": f"SRL for [{predicate}]: " + " ".join(words),
                }
            )
    return requests


def capture(inputs, weights, output):
    if output.exists():
        raise FileExistsError(output)
    for name, digest in FILES.items():
        if sha256((weights / name).read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected SRL asset " + name)
    import torch
    from transformers import AutoTokenizer, T5ForConditionalGeneration

    raw = inputs.read_bytes()
    requests = json.loads(raw)
    torch.set_num_threads(3)
    tokenizer = AutoTokenizer.from_pretrained(
        weights, local_files_only=True, trust_remote_code=False
    )
    model = T5ForConditionalGeneration.from_pretrained(
        weights, local_files_only=True, use_safetensors=True
    ).eval()
    rows = []
    with torch.inference_mode():
        for i in range(0, len(requests), 8):
            batch = requests[i : i + 8]
            data = tokenizer(
                [r["prompt"] for r in batch], padding=True, return_tensors="pt"
            )
            result = model.generate(
                **data, do_sample=False, num_beams=2, max_new_tokens=128
            )
            rows.extend(tokenizer.batch_decode(result, skip_special_tokens=True))
    record = dict(
        version="propbank-paths-v1",
        model=MODEL,
        revision=REVISION,
        files=FILES,
        packages={
            p: version(p)
            for p in ("torch", "transformers", "tokenizers", "safetensors")
        },
        input_sha256=sha256(raw).hexdigest(),
        outputs=rows,
    )
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(record, f, sort_keys=True, ensure_ascii=False)
    print(len(rows), sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("inputs", "weights", "output"):
        parser.add_argument(arg, type=Path)
    capture(**vars(parser.parse_args()))
