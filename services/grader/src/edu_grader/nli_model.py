"""Fixed local NLI snapshots, shared by the experiment and opt-in teacher review."""

import hashlib
from pathlib import Path

from .english_dependencies import EnglishDependencyError

# Use only the indicated local snapshots. No executable model code or pickle files.
SNAPSHOTS = {
    "mini": (
        "cross-encoder/nli-MiniLM2-L6-H768",
        "b95119ce93d3e065de6214e38cd4a97b0f2f2c6d",
        "ec9c5b6a08b60d7a01b465c7ed44b496244dfd1bed3274c95875a74cea89ab35",
    ),
    "deberta": (
        "cross-encoder/nli-deberta-v3-small",
        "fa2804872c3b4bd748f38c0185cc85775361e735",
        "ebc79588dd73ccfb6a3f6078519cfbf512c5305384c5ea1845bc71cd32216e86",
    ),
}


_DEBERTA_FILES = {
    "added_tokens.json": "a4b6bfe668f2b3cf6f0cd535e98a0663d2d0d4a4a15f13075ad3597d33985a23",
    "config.json": "885d0dceae8fa5c136da9209121ec9eb11160488e840de3bc1f29353674e5712",
    "special_tokens_map.json": "ed7c099c988dbb414b18a6980d20cb57b91b7cd119f6f6941eb364b0e892e712",
    "spm.model": "c679fbf93643d19aab7ee10c0b99e460bdbc02fedf34b92b05af343b4af586fd",
    "tokenizer.json": "5124ef2ead1a10a717703bc436de7f353da76d6340e4587719b42b1693707964",
    "tokenizer_config.json": "f3eecd07c370ef0bf7dd3780d3cd68cf9c8b00c267e21a208ddcd8f82bfec1a6",
}


class LocalClassifier:
    def __init__(self, path: Path, key: str) -> None:
        with (path / "model.safetensors").open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SNAPSHOTS[key][2]:
                raise ValueError("Unexpected NLI checkpoint")
        if key == "deberta":
            for name, expected in _DEBERTA_FILES.items():
                with (path / name).open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                        raise ValueError("Unexpected NLI configuration")
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(
            path, local_files_only=True, trust_remote_code=False
        )
        self.model = AutoModelForSequenceClassification.from_pretrained(
            path, local_files_only=True, trust_remote_code=False, use_safetensors=True
        ).eval()
        labels = self.model.config.label2id
        if set(labels) != {"contradiction", "entailment", "neutral"}:
            raise ValueError("Unsupported label mapping")
        self.index = labels["entailment"]

    def scores(self, premise: str, hypotheses: list[str]) -> list[float]:
        import torch

        tokens = self.tokenizer(
            [premise] * len(hypotheses),
            hypotheses,
            padding=True,
            truncation=False,
            return_tensors="pt",
        )
        if tokens["input_ids"].shape[1] > 512:
            raise EnglishDependencyError("Input would require truncation")
        with torch.inference_mode():
            return self.model(**tokens).logits.softmax(-1)[:, self.index].tolist()
