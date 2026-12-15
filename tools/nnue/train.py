#!/usr/bin/env python3
"""Train the mirrored HalfKP evaluator on self-play PSV records."""

import argparse
import hashlib
import math
from pathlib import Path
import subprocess

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from network import MODELS, SCORE_SCALE, WEIGHT_SCALE, initial_parameters, load_parameters
from network import quantize, weight_bytes


MODEL = MODELS["MIRRORED_HALF_KP"]
SCORE_LIMIT = 15000 - 256
CHUNK_BATCHES = 8


def quantized(value):
    scaled = (value * WEIGHT_SCALE).clamp(-128, 127)
    return (scaled + (scaled.round() - scaled).detach()) / WEIGHT_SCALE


class HalfKP(nn.Module):
    def __init__(self, parameters):
        super().__init__()
        self.table, self.bias, self.head = [nn.Parameter(torch.from_numpy(p)) for p in parameters]

    def forward(self, rows, qat=True):
        table, bias, head = self.table, self.bias, self.head
        if qat:
            table, bias, head = map(quantized, (table, bias, head))
        indices = rows[:, :76].reshape(-1, 38).contiguous()
        if indices.device.type == "mps":
            # Avoid depending on EmbeddingBag support on Metal.
            sums = F.embedding(indices.long(), table).sum(1)
        else:
            sums = F.embedding_bag(indices, table, mode="sum")
        hidden = (sums + bias).clamp(0, 127 / WEIGHT_SCALE).view(-1, 2, MODEL.hidden)
        score = ((hidden[:, 0] - hidden[:, 1]) * head).sum(1) * SCORE_SCALE
        if qat:
            # Match signed integer division in Nnue::evaluate while retaining gradients.
            score = score + (score.trunc() - score).detach()
        return (rows[:, 76].float() + score).clamp(-SCORE_LIMIT, SCORE_LIMIT)

    def export(self):
        weights = [quantize(p.detach().cpu().numpy()) for p in (self.table, self.bias, self.head)]
        return weight_bytes(MODEL, weights)


def batches(tool, path, batch_size, device, seed=None, skip=0):
    # Restart at the beginning of the interrupted shuffle block.
    chunk = batch_size * CHUNK_BATCHES
    start = skip // CHUNK_BATCHES * chunk
    count = Path(path).stat().st_size // 40
    with subprocess.Popen([tool, "features", path, str(start)], stdout=subprocess.PIPE) as proc:
        for offset in range(start, count, chunk):
            size = min(chunk, count - offset)
            block = proc.stdout.read(size * 80 * 4)
            if len(block) != size * 80 * 4:
                raise ValueError(f"{path}: incomplete feature stream at row {offset}")
            rows = np.frombuffer(block, dtype=np.int32).reshape(size, 80).copy()
            if seed is not None:
                np.random.default_rng([seed, offset]).shuffle(rows)
            for i in range(0, size, batch_size):
                if offset + i >= skip * batch_size:
                    yield torch.from_numpy(rows[i:i + batch_size]).to(device)
        if proc.stdout.read(1) or proc.wait():
            raise ValueError(f"{path}: failed to decode PSV data")


def losses(scores, rows, args):
    teacher = torch.sigmoid(rows[:, 77].float() / args.temperature)
    outcome = (rows[:, 78].float() + 1) * 0.5
    target = args.mix * teacher + (1 - args.mix) * outcome
    return F.binary_cross_entropy_with_logits(scores / args.temperature, target, reduction="none")


def training_loss(scores, rows, args):
    values = losses(scores, rows, args)
    if args.opening_weight == 1:
        return values.mean()
    weights = torch.where(rows[:, 79] <= 40, args.opening_weight, 1.0)
    return (values * weights).sum() / weights.sum()


@torch.no_grad()
def validate(net, args, device):
    if not all(torch.isfinite(p).all() for p in net.parameters()):
        raise ValueError("non-finite model weights")
    # Sufficient statistics for loss, score correlation, and quantization RMSE.
    stats = np.zeros((4, 9), dtype=np.float64)
    for rows in batches(args.data_tool, args.validation, args.batch_size, device):
        scores = net(rows)
        loss = losses(scores, rows, args)
        baseline = losses(rows[:, 76].float(), rows, args)
        delta = (scores - net(rows, qat=False)).cpu().numpy().astype(np.float64)
        x = scores.cpu().numpy().astype(np.float64)
        y = rows[:, 77].cpu().numpy().astype(np.float64)
        ply = rows[:, 79].cpu().numpy()
        values = np.stack((np.ones_like(x), loss.cpu().numpy(), baseline.cpu().numpy(),
                           delta**2, x, y, x*x, y*y, x*y), axis=1)
        stats[0] += values.sum(0)
        for i, mask in enumerate((ply <= 40, (ply > 40) & (ply <= 100), ply > 100), 1):
            stats[i] += values[mask].sum(0)
    for name, (n, loss, baseline, error, x, y, xx, yy, xy) in zip(("all", "1-40", "41-100", "101+"), stats):
        if n:
            denom = math.sqrt(max(0, n*xx - x*x) * max(0, n*yy - y*y))
            corr = (n*xy - x*y) / denom if denom else math.nan
            print(f"  validation {name}: n={int(n):,} loss={loss/n:.6f} "
                  f"material loss={baseline/n:.6f} r={corr:.4f} quantization RMSE={math.sqrt(error/n):.2f}", flush=True)


def save_checkpoint(directory, net, optimizer, args, epoch, batch):
    state = dict(version=1, args=vars(args), model=net.state_dict(),
                 optimizer=optimizer.state_dict(), epoch=epoch, batch=batch,
                 torch_rng=torch.get_rng_state())
    tmp = directory / "checkpoint.pt.tmp"
    torch.save(state, tmp)
    tmp.replace(directory / "checkpoint.pt")


def export(directory, net):
    tmp = directory / (MODEL.filename + ".tmp")
    tmp.write_bytes(net.export())
    tmp.replace(directory / MODEL.filename)


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while data := stream.read(1024 * 1024):
            digest.update(data)
    return digest.hexdigest()


def train(args, state):
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    directory = Path(args.output)
    directory.mkdir(parents=True, exist_ok=True)
    if not state and any((directory / f).exists() for f in ("checkpoint.pt", MODEL.filename)):
        raise ValueError("output already contains training results, use --resume or a new directory")
    for path in (args.train, args.validation):
        size = Path(path).stat().st_size
        if not size or size % 40:
            raise ValueError(f"{path}: expected non-empty 40-byte PSV records")
    if Path(args.train).samefile(args.validation):
        raise ValueError("training and validation must be separate files")

    hashes = [fingerprint(args.train), fingerprint(args.validation)]
    if hashes[0] == hashes[1]:
        raise ValueError("training and validation have identical contents")
    if state and hashes != args.hashes:
        raise ValueError("PSV files have changed since the checkpoint")
    args.hashes = hashes
    torch.manual_seed(args.seed)
    params = (load_parameters(Path(args.init), MODEL) if args.init and not state
              else initial_parameters(MODEL, np.random.default_rng(args.seed)))
    net = HalfKP(params).to(device)
    optimizer = torch.optim.Adam(net.parameters(), lr=args.lr)
    start = skip = 0
    if state:
        net.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        torch.set_rng_state(state["torch_rng"])
        start, skip = state["epoch"], state["batch"]
        if start == args.epochs:
            export(directory, net)
            print("Training already complete")
            return
    else:
        print(f"Initial model on {device}", flush=True)
        validate(net, args, device)
        save_checkpoint(directory, net, optimizer, args, 0, 0)

    for epoch in range(start, args.epochs):
        lr = args.lr * (args.final_lr / args.lr) ** (epoch / max(1, args.epochs - 1))
        for group in optimizer.param_groups:
            group["lr"] = lr
        print(f"Epoch {epoch + 1}/{args.epochs} on {device}, lr={lr:.6g}, skipping {skip} batches", flush=True)
        data = batches(args.data_tool, args.train, args.batch_size, device, args.seed + epoch, skip)
        for step, rows in enumerate(data, skip + 1):
            optimizer.zero_grad(set_to_none=True)
            loss = training_loss(net(rows), rows, args)
            loss.backward()
            optimizer.step()
            if step % args.checkpoint_every == 0:
                if not torch.isfinite(loss):
                    raise ValueError("non-finite training loss")
                save_checkpoint(directory, net, optimizer, args, epoch, step)
                print(f"  checkpoint at batch {step:,}, loss={loss.item():.6f}", flush=True)
        skip = 0
        validate(net, args, device)
        export(directory, net)
        save_checkpoint(directory, net, optimizer, args, epoch + 1, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
    parser.add_argument("--train")
    parser.add_argument("--validation")
    parser.add_argument("--data-tool")
    parser.add_argument("--output")
    parser.add_argument("--init", help="start a new run with existing engine weights")
    parser.add_argument("--resume", help="continue a saved run from checkpoint.pt")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda", "mps"])
    parser.add_argument("--epochs", type=int)
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--checkpoint-every", type=int, help="interval in batches")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--lr", type=float)
    parser.add_argument("--final-lr", type=float)
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--opening-weight", type=float, help="loss multiplier for positions through ply 40")
    parser.add_argument("--mix", type=float, help="teacher fraction, remaining weight goes to game outcome")
    options = vars(parser.parse_args())
    state = None
    if "resume" in options:
        if options.keys() - {"resume", "device"}:
            parser.error("--resume only accepts --device as an override")
        checkpoint = Path(options.pop("resume")).resolve()
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        options["output"] = str(checkpoint.parent)
        if state["version"] != 1:
            parser.error("unsupported checkpoint version")
        args = argparse.Namespace(**{"opening_weight": 1.0, **state["args"], **options})
    else:
        defaults = dict(epochs=10, batch_size=8192, checkpoint_every=1000, seed=42,
                        lr=0.001, final_lr=0.00001, temperature=600.0, mix=0.75, opening_weight=1.0,
                        device="auto", init=None, data_tool="out/build/nnue-half-kp/sunfish_psv")
        args = argparse.Namespace(**{**defaults, **options})
        for key in ("train", "validation", "output", "data_tool"):
            if not getattr(args, key, None):
                parser.error(f"--{key} is required for a new run")
            setattr(args, key, str(Path(getattr(args, key)).resolve()))
        if min(args.epochs, args.batch_size, args.checkpoint_every) <= 0 or args.seed < 0:
            parser.error("counts must be positive and seed nonnegative")
        if not math.isfinite(args.opening_weight) or args.opening_weight <= 0:
            parser.error("--opening-weight must be positive and finite")
        if not 0 <= args.mix <= 1 or not all(math.isfinite(x) and x > 0 for x in
                                             (args.lr, args.final_lr, args.temperature)):
            parser.error("mix must be in [0, 1], learning rates and temperature must be positive")
    try:
        train(args, state)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
