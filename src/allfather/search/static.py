"""Static embeddings (Model2Vec): a sentence vector is the weighted mean of token vectors.

No neural network runs at encode time, so a whole repository embeds in about a second, in
Python or in a browser. The website's ranker uses these for semantic search over every
function; web/src/engine/static.ts is the same computation, and the tests hold them equal.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

DEFAULT_STATIC = "minishlab/potion-code-16M"


class StaticEncoder:
    def __init__(
        self,
        repo: str = DEFAULT_STATIC,
        max_tokens: int = 512,
        quantize: bool = False,
        revision: str | None = None,
    ) -> None:
        from huggingface_hub import hf_hub_download
        from safetensors.numpy import load_file
        from tokenizers import Tokenizer

        self.name = repo
        self.max_tokens = max_tokens
        self.tokenizer = Tokenizer.from_file(
            hf_hub_download(repo, "tokenizer.json", revision=revision)
        )
        # Truncation counts [UNK]s, which are dropped afterwards (web/src/engine/static.ts too).
        self.tokenizer.enable_truncation(max_tokens)
        # The tokenizer file enables padding: batch encoding would pad every text to the longest
        # in its batch, and the [PAD] vectors would join the mean. Each text stands alone.
        self.tokenizer.no_padding()
        t = load_file(hf_hub_download(repo, "model.safetensors", revision=revision))
        emb = t["embeddings"].astype(np.float32)
        if "mapping" in t:  # quantized vocabulary: token -> shared row, times a per-token weight
            emb = emb[t["mapping"]] * t["weights"].astype(np.float32)[:, None]
        if quantize:
            # What the website ships: int8 rows with one scale each (a quarter of the size).
            # Training on these exact vectors keeps the browser's features identical.
            self.scales = np.abs(emb).max(axis=1) / 127.0
            self.scales[self.scales == 0] = 1.0
            self.q = np.round(emb / self.scales[:, None]).astype(np.int8)
            emb = self.q.astype(np.float32) * self.scales[:, None]
        self.quantized = quantize
        self.table = emb
        self.dim = emb.shape[1]
        unk = self.tokenizer.token_to_id("[UNK]")
        self.unk = unk if unk is not None else -1

    def token_ids(self, text: str) -> list[int]:
        return [
            i for i in self.tokenizer.encode(text, add_special_tokens=False).ids if i != self.unk
        ]

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), np.float32)
        for i, enc in enumerate(self.tokenizer.encode_batch(list(texts), add_special_tokens=False)):
            ids = [t for t in enc.ids if t != self.unk]
            if ids:
                v = self.table[ids].mean(axis=0)
                n = float(np.linalg.norm(v))
                out[i] = v / n if n > 0 else v
        return out


def export_browser_model(enc: StaticEncoder, path) -> int:
    """The format web/src/engine/static.ts reads: uint32 header length, JSON header (dim,
    maxTokens, unk, vocab), padding to 4 bytes, float32 row scales, int8 rows."""
    import json
    import struct
    from pathlib import Path

    assert enc.quantized, "export a quantize=True encoder, so the site matches training"
    vocab = enc.tokenizer.get_vocab()
    tokens = [""] * len(vocab)
    for t, i in vocab.items():
        tokens[i] = t
    header = json.dumps(
        {"dim": enc.dim, "maxTokens": enc.max_tokens, "unk": enc.unk, "pad": enc.tokenizer.token_to_id("[PAD]"), "vocab": tokens},
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")  # fmt: skip
    pad = (4 - (4 + len(header)) % 4) % 4
    blob = struct.pack("<I", len(header)) + header + b"\0" * pad
    blob += enc.scales.astype("<f4").tobytes() + enc.q.tobytes()
    Path(path).write_bytes(blob)
    return len(blob)


class LocalStaticModel:
    """Offline loader for `static-model.bin` (identical math to `web/src/engine/static.ts`).

    Requires no Hugging Face download or PyTorch, so local CLI, MCP and Action runs can compute
    exact browser-parity static embeddings on CPU in milliseconds.
    """

    def __init__(self, path) -> None:
        import json
        import struct
        from pathlib import Path

        from tokenizers import Tokenizer
        from tokenizers.models import WordPiece
        from tokenizers.normalizers import BertNormalizer
        from tokenizers.pre_tokenizers import BertPreTokenizer

        raw = Path(path).read_bytes()
        header_len = struct.unpack_from("<I", raw, 0)[0]
        header = json.loads(raw[4 : 4 + header_len].decode("utf-8"))
        at = 4 + header_len
        at += (4 - (at % 4)) % 4

        vocab_list: list[str] = header["vocab"]
        n = len(vocab_list)
        self.dim = int(header["dim"])
        self.max_tokens = int(header["maxTokens"])
        self.unk = int(header["unk"])
        self.pad = int(header.get("pad", -1))

        scales = np.frombuffer(raw, dtype="<f4", count=n, offset=at)
        q = np.frombuffer(raw, dtype=np.int8, count=n * self.dim, offset=at + 4 * n).reshape(
            n, self.dim
        )
        self.table = q.astype(np.float32) * scales[:, None]

        vocab = {tok: idx for idx, tok in enumerate(vocab_list)}
        tok = Tokenizer(WordPiece(vocab, unk_token="[UNK]"))
        tok.normalizer = BertNormalizer(
            clean_text=True, handle_chinese_chars=True, strip_accents=True, lowercase=True
        )
        tok.pre_tokenizer = BertPreTokenizer()
        tok.enable_truncation(self.max_tokens)
        tok.no_padding()
        self.tokenizer = tok

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), np.float32)
        out = np.zeros((len(texts), self.dim), np.float32)
        unk = self.unk
        table = self.table
        encoded = self.tokenizer.encode_batch(list(texts), add_special_tokens=False)
        flat_ids: list[int] = []
        offsets: list[int] = []
        counts: list[int] = []
        nonempty_rows: list[int] = []
        for i, enc in enumerate(encoded):
            ids = [t for t in enc.ids if t != unk]
            if ids:
                offsets.append(len(flat_ids))
                counts.append(len(ids))
                nonempty_rows.append(i)
                flat_ids.extend(ids)
        if not nonempty_rows:
            return out
        idx = np.asarray(flat_ids, dtype=np.int32)
        gathered = table[idx]
        sums = np.add.reduceat(gathered, np.asarray(offsets, dtype=np.int64), axis=0)
        means = sums / np.asarray(counts, dtype=np.float32)[:, None]
        norms = np.linalg.norm(means, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        out[np.asarray(nonempty_rows, dtype=np.int64)] = means / norms
        return out
