"""Local vision models (ONNX, CPU): SigLIP2 image/text embeddings and YuNet face detection.

Weights are pinned by commit and cached by huggingface_hub, so only the first run needs a network.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import onnxruntime as ort
from PIL import Image
from scipy.cluster.hierarchy import fcluster, linkage

_SIGLIP = ("onnx-community/siglip2-base-patch16-224-ONNX", "dedd1e35000301332db9d8d769b3c0f9d5af72ad")
_YUNET = ("opencv/face_detection_yunet", "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310")
FACE_INPUT = 640

# Each axis is scored as similarity(positive) - similarity(negative), then ranked inside one library.
_AXES: dict[str, tuple[list[str], list[str]]] = {
    "energy": (
        ["a person dancing wildly", "an explosive energetic performance", "people jumping and partying"],
        ["a person sitting still", "a calm quiet moment", "a person resting"],
    ),
    "valence": (
        ["a happy joyful scene", "a funny playful moment", "people laughing"],
        ["a sad lonely scene", "a serious tense moment", "a gloomy dark scene"],
    ),
    "closeness": (
        ["a close-up of a face", "a portrait filling the frame"],
        ["a full body shot from far away", "a wide shot of a room or a stage"],
    ),
    "subject": (
        ["a person", "a clear photo of a person facing the camera", "a full body person dancing"],
        ["a blurry photo", "motion blur, out of focus", "an empty room, a close-up of clothing"],
    ),
}


def _weights(repo: tuple[str, str], filename: str) -> str:
    from huggingface_hub import hf_hub_download

    try:
        return hf_hub_download(repo[0], filename, revision=repo[1])
    except Exception as exc:
        raise RuntimeError(
            f"Could not load the vision model {repo[0]}/{filename}. The first run downloads it once; check the network."
        ) from exc


def _session(path: str) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, (os.cpu_count() or 4) - 1)
    return ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _image_model() -> ort.InferenceSession:
    return _session(_weights(_SIGLIP, "onnx/vision_model_int8.onnx"))


@lru_cache(maxsize=1)
def _text_model() -> tuple[ort.InferenceSession, object]:
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(_weights(_SIGLIP, "tokenizer.json"))
    tok.enable_padding(length=64, pad_id=0)
    tok.enable_truncation(64)
    return _session(_weights(_SIGLIP, "onnx/text_model_int8.onnx")), tok


@lru_cache(maxsize=1)
def _face_model() -> ort.InferenceSession:
    return _session(_weights(_YUNET, "face_detection_yunet_2023mar.onnx"))


def _unit(x: np.ndarray) -> np.ndarray:
    return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-9)


def embed_images(images: list[np.ndarray]) -> np.ndarray:
    """Unit-length embeddings for RGB uint8 images of any size."""
    if not images:
        return np.zeros((0, 768), dtype=np.float32)
    batch = np.stack([np.asarray(Image.fromarray(im).resize((224, 224), Image.Resampling.BILINEAR)) for im in images])
    out = []
    for i in range(0, len(batch), 16):
        x = (batch[i : i + 16].astype(np.float32) / 127.5 - 1.0).transpose(0, 3, 1, 2)
        out.append(_image_model().run(["pooler_output"], {"pixel_values": x})[0])
    return _unit(np.concatenate(out)).astype(np.float32)


def embed_texts(texts: list[str]) -> np.ndarray:
    """Unit-length embeddings in the same space as `embed_images`. Multilingual."""
    session, tok = _text_model()
    ids = np.array([e.ids for e in tok.encode_batch([t.lower() for t in texts])], dtype=np.int64)
    out = [session.run(["pooler_output"], {"input_ids": ids[i : i + 16]})[0] for i in range(0, len(ids), 16)]
    return _unit(np.concatenate(out)).astype(np.float32)


@lru_cache(maxsize=1)
def _axis_vectors() -> dict[str, np.ndarray]:
    vectors = {}
    for name, (pos, neg) in _AXES.items():
        e = embed_texts(pos + neg)
        vectors[name] = e[: len(pos)].mean(0) - e[len(pos) :].mean(0)
    return vectors


def axis_scores(embeddings: np.ndarray) -> dict[str, np.ndarray]:
    return {name: embeddings @ vec for name, vec in _axis_vectors().items()}


@dataclass(frozen=True)
class Face:
    """Face box in pixels of the FACE_INPUT square canvas the frame was placed on."""

    x: float
    y: float
    w: float
    h: float
    score: float


def detect_faces(canvas_rgb: np.ndarray, min_score: float = 0.6) -> list[Face]:
    """All faces, best score first, overlapping detections merged."""
    session = _face_model()
    x = canvas_rgb[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None]
    names = [o.name for o in session.get_outputs()]
    out = dict(zip(names, session.run(None, {session.get_inputs()[0].name: x})))
    found: list[Face] = []
    for stride in (8, 16, 32):
        cols = FACE_INPUT // stride
        score = np.sqrt(np.clip(out[f"cls_{stride}"][0, :, 0], 0, 1) * np.clip(out[f"obj_{stride}"][0, :, 0], 0, 1))
        for i in np.flatnonzero(score >= min_score):
            dx, dy, lw, lh = (float(v) for v in out[f"bbox_{stride}"][0, i])
            w, h = float(np.exp(lw)) * stride, float(np.exp(lh)) * stride
            found.append(Face((i % cols + dx) * stride - w / 2, (i // cols + dy) * stride - h / 2, w, h, float(score[i])))
    kept: list[Face] = []
    for f in sorted(found, key=lambda f: f.score, reverse=True):
        def overlap(k: Face) -> float:
            ix = max(0.0, min(f.x + f.w, k.x + k.w) - max(f.x, k.x))
            iy = max(0.0, min(f.y + f.h, k.y + k.h) - max(f.y, k.y))
            return ix * iy / (f.w * f.h + k.w * k.h - ix * iy)

        if all(overlap(k) < 0.3 for k in kept):
            kept.append(f)
    return kept


def cluster(embeddings: np.ndarray, distance: float) -> np.ndarray:
    """Group embeddings by visual scene; labels are 0-based in order of first appearance."""
    if len(embeddings) < 2:
        return np.zeros(len(embeddings), dtype=int)
    raw = fcluster(linkage(embeddings, "average", metric="cosine"), distance, "distance")
    order: dict[int, int] = {}
    return np.array([order.setdefault(int(r), len(order)) for r in raw])


def rank01(values: np.ndarray | list[float]) -> np.ndarray:
    """Percentile rank in 0..1, so two libraries on different scales can be compared."""
    v = np.asarray(values, dtype=np.float32)
    if v.size < 2 or float(np.ptp(v)) < 1e-6:
        return np.full(v.size, 0.5, dtype=np.float32)
    s = np.sort(v)
    mid = (np.searchsorted(s, v, "left") + np.searchsorted(s, v, "right") - 1) / 2.0
    return (mid / (v.size - 1)).astype(np.float32)


def pack(embedding: np.ndarray) -> str:
    return base64.b64encode(embedding.astype("<f2").tobytes()).decode("ascii")


def unpack(packed: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(packed), dtype="<f2").astype(np.float32)
