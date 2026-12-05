"""
OWLv2 — the accurate open-vocabulary engine.

YOLO-World is fast but was trained mostly on ground-level photos with a small
text tower, so outside that comfort zone (aerial views, products, medical,
industrial parts) it either misses objects or scores them near zero. OWLv2
reads the image at 960 px with a ViT-B/16 and was self-trained on billions of
web image/text pairs, so it holds up far better on unusual objects and views.

It also does something YOLO-World cannot: query by *example*. Every image
patch carries a class embedding; the embedding of the patch whose predicted box
matches a box you drew is a query for "more of this", no words needed. That is
what makes one hand-drawn example enough for objects nobody has a word for.

The image pass is the expensive part, and it is independent of the query, so
it is cached: changing the words or the examples re-scores in milliseconds.

Needs: torch, transformers, and the weights folder
`owlv2-base-patch16-ensemble` (see models/README.txt).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import config

try:
    import numpy as np
except ImportError:                                   # pragma: no cover
    np = None

MEAN = (0.48145466, 0.4578275, 0.40821073)
STD = (0.26862954, 0.26130258, 0.27577711)

TEMPLATES = ["a photo of a {}.", "a photo of the {}.", "a photo of a small {}.",
             "a photo of a large {}.", "an aerial photo of a {}.",
             "a close-up photo of a {}.", "a cropped photo of a {}."]

_LOCK = threading.Lock()
_ENGINE = None


def model_dir() -> Path | None:
    for base in config.model_dirs():
        candidate = base / config.DETECT["owl_dir"]
        has_weights = any(candidate.glob("*.safetensors")) or \
            (candidate / "pytorch_model.bin").exists()
        if (candidate / "config.json").exists() and has_weights:
            return candidate
    return None


def available() -> bool:
    if np is None or model_dir() is None:
        return False
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except Exception:                                  # noqa: BLE001
        return False


def engine() -> "Owl":
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = Owl(model_dir())
        return _ENGINE


class Owl:
    def __init__(self, path: Path):
        import torch
        from transformers import Owlv2ForObjectDetection, AutoTokenizer
        torch.set_num_threads(max(1, (__import__("os").cpu_count() or 2)))
        self.torch = torch
        self.model = Owlv2ForObjectDetection.from_pretrained(str(path)).eval()
        self.tok = AutoTokenizer.from_pretrained(str(path))
        self.size = int(self.model.config.vision_config.image_size)     # 960
        self._cache: OrderedDict = OrderedDict()
        self._text: dict = {}

    # ─────────────────────────────────────────────────────────── image side ──

    def _tensor(self, bgr):
        import cv2
        h, w = bgr.shape[:2]
        side = max(h, w)
        # OWLv2 pads to a square at the bottom/right with grey, then resizes
        canvas = np.full((side, side, 3), 127, np.uint8)
        canvas[:h, :w] = bgr
        img = cv2.resize(canvas, (self.size, self.size), interpolation=cv2.INTER_AREA
                         if side > self.size else cv2.INTER_LINEAR)
        img = img[..., ::-1].astype(np.float32) / 255.0
        img = (img - np.array(MEAN, np.float32)) / np.array(STD, np.float32)
        return self.torch.from_numpy(img.transpose(2, 0, 1).copy())[None], side

    def embed(self, bgr, key=None) -> dict:
        """Everything query-independent about one image. Cached by `key`."""
        if key is not None and key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        torch = self.torch
        pixel, side = self._tensor(bgr)
        with torch.no_grad():
            fmap, _ = self.model.image_embedder(pixel_values=pixel)
            b, gh, gw, d = fmap.shape
            feats = fmap.reshape(b, gh * gw, d)
            boxes = self.model.box_predictor(feats, fmap)[0]               # cxcywh 0..1
            objectness = self.model.objectness_predictor(feats)[0].sigmoid()
            _, class_embeds = self.model.class_predictor(feats)
        cx, cy, bw, bh = boxes.unbind(-1)
        xyxy = torch.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], -1) * side
        out = {"feats": feats, "boxes": xyxy.numpy(), "objectness": objectness.numpy(),
               "class_embeds": class_embeds[0], "hw": bgr.shape[:2]}
        if key is not None:
            self._cache[key] = out
            while len(self._cache) > 24:
                self._cache.popitem(last=False)
        return out

    # ──────────────────────────────────────────────────────────── query side ──

    def text_queries(self, words: list[str], templates=TEMPLATES):
        torch = self.torch
        rows = []
        for w in words:
            k = (w, tuple(templates))
            if k not in self._text:
                prompts = [t.format(w) for t in templates]
                enc = self.tok(prompts, padding="max_length", max_length=16,
                               truncation=True, return_tensors="pt")
                with torch.no_grad():
                    e = self.model.owlv2.get_text_features(
                        input_ids=enc["input_ids"], attention_mask=enc["attention_mask"])
                    if not torch.is_tensor(e):
                        po = getattr(e, "pooler_output", None)
                        e = po if po is not None else e[0]
                e = e / e.norm(dim=-1, keepdim=True)
                m = e.mean(0)
                self._text[k] = m / m.norm()
            rows.append(self._text[k])
        return torch.stack(rows)

    def example_query(self, emb: dict, box) -> "object":
        """Class embedding of the patch that best explains a box you drew."""
        b = np.asarray(emb["boxes"])
        x1, y1, x2, y2 = box
        ix = np.clip(np.minimum(b[:, 2], x2) - np.maximum(b[:, 0], x1), 0, None)
        iy = np.clip(np.minimum(b[:, 3], y2) - np.maximum(b[:, 1], y1), 0, None)
        inter = ix * iy
        union = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]) + (x2 - x1) * (y2 - y1) - inter
        iou = inter / np.maximum(union, 1e-6)
        best = float(iou.max())
        # among near-best matches prefer the most object-like patch
        cand = np.where(iou >= best * 0.85)[0]
        pick = cand[int(np.argmax(emb["objectness"][cand]))]
        e = emb["class_embeds"][int(pick)]
        return e / e.norm(), best

    def logits(self, emb: dict, queries):
        """[N patches, Q] raw logits for each query."""
        torch = self.torch
        with torch.no_grad():
            q = queries[None]
            mask = torch.ones(q.shape[:2], dtype=torch.bool)
            lg, _ = self.model.class_predictor(emb["feats"], q, mask)
        return lg[0].numpy()

    # ──────────────────────────────────────────────────────────── detection ──

    def detect(self, emb: dict, queries, labels: list[str], conf=0.1, nms_iou=0.3,
               max_det=300, kinds=None, example_weight=0.5, example_offset=0.0):
        """One score per label. `kinds` marks each query "text" or "example".
        Example queries come from a patch of a real image, so their logits run
        several units hotter than text logits; they are shifted by
        `example_offset` and blended with the label's text logit (weight
        `example_weight`) rather than competing with it."""
        lg = self.logits(emb, queries)
        if kinds is not None:
            lg, labels = combine_logits(lg, labels, kinds, example_weight, example_offset)
        return self.detect_logits(emb, lg, labels, conf, nms_iou, max_det)

    def detect_logits(self, emb: dict, lg, labels: list[str], conf=0.1, nms_iou=0.3,
                      max_det=300):
        scores = 1 / (1 + np.exp(-lg))
        cls = scores.argmax(1)
        best = scores.max(1)
        keep = np.where(best >= conf)[0]
        h, w = emb["hw"]
        out = []
        boxes = emb["boxes"]
        for c in np.unique(cls[keep]):
            idx = keep[cls[keep] == c]
            idx = idx[np.argsort(-best[idx])]
            chosen = []
            for i in idx:
                bx = boxes[i]
                if all(_iou(bx, boxes[j]) < nms_iou for j in chosen):
                    chosen.append(i)
                if len(chosen) >= max_det:
                    break
            for i in chosen:
                x1, y1, x2, y2 = boxes[i]
                out.append({"label": labels[int(c)], "score": float(best[i]),
                            "box": [max(0.0, float(x1)), max(0.0, float(y1)),
                                    min(float(w), float(x2)), min(float(h), float(y2))]})
        out.sort(key=lambda d: -d["score"])
        return out[:max_det]


def combine_logits(lg, labels, kinds, example_weight=0.5, example_offset=0.0):
    """[N, Q] logits over (label, kind) queries -> [N, L] one column per label."""
    names = list(dict.fromkeys(labels))
    out = np.empty((lg.shape[0], len(names)), np.float32)
    for j, name in enumerate(names):
        t = [i for i, (l, k) in enumerate(zip(labels, kinds)) if l == name and k == "text"]
        e = [i for i, (l, k) in enumerate(zip(labels, kinds)) if l == name and k != "text"]
        tl = lg[:, t].max(1) if t else None
        el = lg[:, e].max(1) - example_offset if e else None
        if tl is None:
            out[:, j] = el
        elif el is None:
            out[:, j] = tl
        else:
            out[:, j] = (1 - example_weight) * tl + example_weight * el
    return out, names


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0
