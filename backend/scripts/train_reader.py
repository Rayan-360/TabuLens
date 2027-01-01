"""Fine-tune the text reader (TrOCR) on lines cut from financial tables by reader_data.py.

  python -X utf8 scripts/train_reader.py train TRAIN.zip VAL.zip OUT [--epochs 1] [--batch 8] [--limit N]
  python -X utf8 scripts/train_reader.py test LINES.zip [--model OUT/reader]

Runs on this laptop or on Colab. Progress is saved in OUT, and the same command continues a run that stopped.
The finished model is OUT/reader. VAL shows the progress on other companies than TRAIN's. Dev and held-out tables
are never used here.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import random
import re
import time
import zipfile
from pathlib import Path

os.environ.setdefault("USE_TF", "0")  # PyTorch only: loading TensorFlow in every worker takes minutes

import torch
from PIL import Image, ImageEnhance, ImageFilter
from torch.utils.data import DataLoader, Dataset

BASE = "microsoft/trocr-base-printed"
SAME = 8                    # lines per optimiser step = SAME * 4, whatever the batch size


def worn(im: Image.Image, r: random.Random) -> Image.Image:
    """Make half of the clean pictures look scanned: smaller, blurred, pale, tilted or badly compressed."""
    if r.random() < 0.5:
        return im
    w, h = im.size
    if r.random() < 0.6:
        k = max(r.uniform(0.55, 1.0), min(1.0, 8 / h))
        im = im.resize((max(4, round(w * k)), max(4, round(h * k))), Image.Resampling.BILINEAR)
    if r.random() < 0.4:
        im = im.filter(ImageFilter.GaussianBlur(r.uniform(0.2, 0.7)))
    if r.random() < 0.4:
        im = ImageEnhance.Contrast(im).enhance(r.uniform(0.5, 1.3))
    if r.random() < 0.3:
        im = im.rotate(r.uniform(-1.2, 1.2), Image.Resampling.BICUBIC, fillcolor=im.getpixel((0, 0)))
    if r.random() < 0.4:
        data = io.BytesIO()
        im.save(data, "JPEG", quality=r.randint(25, 80))
        im = Image.open(io.BytesIO(data.getvalue())).convert("RGB")
    return im


class Lines(Dataset):
    def __init__(self, path: Path, proc, wear: bool = False, limit: int | None = None):
        self.path, self.proc, self.wear, self.seed, self.zip = path, proc, wear, 0, None
        self.rows = json.loads(zipfile.ZipFile(path).read("labels.json"))
        if limit and limit < len(self.rows):
            self.rows = random.Random(0).sample(self.rows, limit)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        self.zip = self.zip or zipfile.ZipFile(self.path)             # one handle per worker
        name, text = self.rows[i]
        im = Image.open(io.BytesIO(self.zip.read(name))).convert("RGB")
        if self.wear:
            im = worn(im, random.Random(f"{self.seed} {name}"))
        pixels = self.proc.image_processor(images=im, return_tensors="pt", input_data_format="channels_last").pixel_values[0]
        # The decoder starts with </s>, so the answer is the text and </s>, without the tokenizer's <s>.
        return pixels, self.proc.tokenizer(text).input_ids[1:], text


def together(batch):
    pixels, ids, texts = zip(*batch)
    longest = max(map(len, ids))
    return torch.stack(pixels), torch.tensor([x + [-100] * (longest - len(x)) for x in ids]), texts


def load(model: str, device: str):
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel

    net = VisionEncoderDecoderModel.from_pretrained(model).to(device)
    net.config.pad_token_id = net.config.decoder.pad_token_id
    net.config.decoder_start_token_id = net.config.decoder.decoder_start_token_id
    return net, TrOCRProcessor.from_pretrained(BASE)


@torch.no_grad()
def read(net, loader, device: str) -> list[tuple[str, str]]:
    net.eval()
    out = []
    for pixels, _, texts in loader:
        with torch.autocast(device, dtype=torch.float16, enabled=device == "cuda"):
            ids = net.generate(pixels.to(device), max_new_tokens=32)
        out += zip(texts, loader.dataset.proc.batch_decode(ids, skip_special_tokens=True))
    return out


def score(pairs: list[tuple[str, str]]) -> dict:
    """Share of lines read right. Spaces do not count; for text, neither do capitals and punctuation."""
    tight = lambda s: re.sub(r"\s", "", s).replace("—", "-").replace("–", "-")
    plain = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    amounts = [(a, b) for a, b in pairs if re.fullmatch(r"[\s$€£(\[\-–—]*[\d,.]*\d[\d,.]*[\s)%\]]*", a)]
    texts = [(a, b) for a, b in pairs if re.search(r"[A-Za-z]{3}", a)]
    share = lambda xs, f: round(100 * sum(f(a) == f(b) for a, b in xs) / max(1, len(xs)), 2)
    return {"lines": len(pairs), "amounts": len(amounts), "amounts_right": share(amounts, tight),
            "texts": len(texts), "texts_right": share(texts, plain), "texts_exact": share(texts, tight)}


def newest(out: Path) -> dict | None:
    """The latest progress file that can be read."""
    found = []
    for path in out.glob("progress?.pt"):
        try:
            found.append(torch.load(path, map_location="cpu", weights_only=True))
        except Exception as e:                                       # cut off while it was being written
            print(f"{path.name} is damaged, using the other one ({type(e).__name__})", flush=True)
    return max(found, key=lambda s: s["done"], default=None)


def train(args) -> None:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(0)
    args.out.mkdir(parents=True, exist_ok=True)
    net, proc = load(BASE, device)
    if device == "cpu" or torch.cuda.get_device_properties(0).total_memory < 12e9:
        net.gradient_checkpointing_enable()                       # less memory, but slower
    data = Lines(args.train, proc, wear=True, limit=args.limit)
    val = DataLoader(Lines(args.val, proc, limit=1500), 32, collate_fn=together, num_workers=2)
    joined = max(1, SAME * 4 // args.batch)
    steps = args.epochs * (len(data) // args.batch // joined)
    opt = torch.optim.AdamW(net.parameters(), lr=args.lr, weight_decay=0.01)
    scaler = torch.amp.GradScaler(device, enabled=device == "cuda")
    done, log = 0, []
    if saved := newest(args.out):
        net.load_state_dict(saved["net"])
        done, log = saved["done"], saved["log"]
        print(f"continuing after step {done}", flush=True)
    else:
        log.append({"step": 0, **score(read(net, val, device))})
        print(log[0], flush=True)
    print(f"{len(data)} lines, {steps} steps", flush=True)
    # The learning rate rises over the first 100 steps, also after a restart, and then falls to 5% at the end.
    begin = done
    plan = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1, (s + 1) / 100) * (
        0.05 + 0.95 * 0.5 * (1 + math.cos(math.pi * min(1, (begin + s) / max(1, steps))))))

    per_epoch = len(data) // args.batch // joined
    started = time.time()
    while done < steps:
        epoch = done // per_epoch
        data.seed = epoch
        order = torch.randperm(len(data), generator=torch.Generator().manual_seed(epoch)).tolist()
        order = order[(done % per_epoch) * joined * args.batch: per_epoch * joined * args.batch]
        net.train()
        total = 0.0
        for n, (pixels, labels, _) in enumerate(DataLoader(data, args.batch, sampler=order, collate_fn=together, num_workers=4), 1):
            with torch.autocast(device, dtype=torch.float16, enabled=device == "cuda"):
                loss = net(pixel_values=pixels.to(device), labels=labels.to(device)).loss / joined
            scaler.scale(loss).backward()
            total += loss.item()
            if n % joined:
                continue
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            plan.step()
            opt.zero_grad(set_to_none=True)
            done += 1
            if done % 50 == 0:
                each = (time.time() - started) / (done - begin)
                print(f"step {done}/{steps} loss {total / 50:.3f}, {each:.2f} s a step, {(steps - done) * each / 60:.0f} min left", flush=True)
                total = 0.0
            if done % args.every == 0 or done == steps:
                log.append({"step": done, **score(read(net, val, device))})
                print(log[-1], flush=True)
                # Two files in turn: a stop while saving loses one of them, never both. Half precision and no
                # optimiser state keep them small (0.7 GB instead of 4) for Google Drive.
                half = {k: v.half() if v.is_floating_point() else v for k, v in net.state_dict().items()}
                torch.save({"net": half, "done": done, "log": log},
                           args.out / f"progress{len(log) % 2}.pt")
                (args.out / "log.json").write_text(json.dumps(log, indent=1))
                net.train()
    net.half().save_pretrained(args.out / "reader")
    print("finished", flush=True)


def test(args) -> None:
    device = "cuda" if torch.cuda.is_available() else "cpu"
    net, proc = load(args.model, device)
    pairs = read(net, DataLoader(Lines(args.lines, proc), 32, collate_fn=together, num_workers=2), device)
    print(json.dumps(score(pairs)))
    if args.save:
        args.save.write_text(json.dumps(pairs, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(required=True)
    a = sub.add_parser("train")
    a.set_defaults(run=train)
    for name in ("train", "val", "out"):
        a.add_argument(name, type=Path)
    a.add_argument("--epochs", type=int, default=1)
    a.add_argument("--batch", type=int, default=8)
    a.add_argument("--lr", type=float, default=2e-5)
    a.add_argument("--limit", type=int)
    a.add_argument("--every", type=int, default=250, help="steps between checks and saves")
    b = sub.add_parser("test")
    b.set_defaults(run=test)
    b.add_argument("lines", type=Path)
    b.add_argument("--model", default=BASE)
    b.add_argument("--save", type=Path)
    args = ap.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
