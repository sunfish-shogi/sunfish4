#!/usr/bin/env python3
"""Train the mirrored HalfKP evaluator on self-play PSV records."""

import argparse
from contextlib import contextmanager
import csv
import hashlib
import math
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from network import MODELS, SCORE_SCALE, WEIGHT_SCALE, initial_parameters, load_parameters
from network import quantize, weight_bytes


DEFAULT_MODEL = "MIRRORED_HALF_KP"
HALF_KP_MODELS = {name: model for name, model in MODELS.items() if name.startswith(DEFAULT_MODEL)}
MODEL = HALF_KP_MODELS[DEFAULT_MODEL]
SCORE_LIMIT = 15000 - 256
CHUNK_BATCHES = 8
FEATURE_BYTES = 80 * 4
DIGEST_BYTES = hashlib.sha256().digest_size
STAGES = ("1-40", "41-100", "101+")


def quantized(value):
    scaled = (value * WEIGHT_SCALE).clamp(-128, 127)
    return (scaled + (scaled.round() - scaled).detach()) / WEIGHT_SCALE


class HalfKP(nn.Module):
    def __init__(self, parameters, model=MODEL):
        super().__init__()
        self.model = model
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
        hidden = (sums + bias).clamp(0, 127 / WEIGHT_SCALE).view(-1, 2, self.model.hidden)
        score = ((hidden[:, 0] - hidden[:, 1]) * head).sum(1) * SCORE_SCALE
        if qat:
            # Match signed integer division in Nnue::evaluate while retaining gradients.
            score = score + (score.trunc() - score).detach()
        return (rows[:, 76].float() + score).clamp(-SCORE_LIMIT, SCORE_LIMIT)

    def export(self):
        weights = [quantize(p.detach().cpu().numpy()) for p in (self.table, self.bias, self.head)]
        return weight_bytes(self.model, weights)


def digest_stream(stream, prefix=b""):
    digest = hashlib.sha256(prefix)
    while data := stream.read(1024 * 1024):
        digest.update(data)
    return digest.digest()


def cache_features(directory, tool, path, source_hash, tool_hash):
    # The converter writes native int32 rows. Invalidate on converter or input changes.
    key = hashlib.sha256(f"v1:{sys.byteorder}:{tool_hash}:{source_hash}".encode()).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    cache = directory / f"features-{key}.bin"
    expected = DIGEST_BYTES + Path(path).stat().st_size // 40 * FEATURE_BYTES
    if cache.exists() and cache.stat().st_size == expected:
        with cache.open("rb") as stream:
            if stream.read(DIGEST_BYTES) == digest_stream(stream, key.encode()):
                return str(cache)
    print(f"Caching features for {path}", flush=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        output = Path(tmp) / "features.bin"
        with output.open("w+b") as stream:
            stream.write(bytes(DIGEST_BYTES))
            stream.flush()
            if subprocess.run([tool, "features", path, "0"], stdout=stream).returncode:
                raise ValueError(f"{path}: failed to decode PSV data")
            if output.stat().st_size != expected:
                raise ValueError(f"{path}: incorrect feature stream length")
            stream.seek(DIGEST_BYTES)
            digest = digest_stream(stream, key.encode())
            stream.seek(0)
            stream.write(digest)
        output.replace(cache)
    return str(cache)


@contextmanager
def feature_stream(tool, path, start, cache):
    if cache:
        with open(cache, "rb") as stream:
            stream.seek(DIGEST_BYTES + start * FEATURE_BYTES)
            yield stream
    else:
        with subprocess.Popen([tool, "features", path, str(start)], stdout=subprocess.PIPE) as proc:
            yield proc.stdout
            if proc.wait():
                raise ValueError(f"{path}: failed to decode PSV data")


def batches(tool, path, batch_size, device, seed=None, skip=0, cache=None):
    # Restart at the beginning of the interrupted shuffle block.
    chunk = batch_size * CHUNK_BATCHES
    start = skip // CHUNK_BATCHES * chunk
    count = Path(path).stat().st_size // 40
    with feature_stream(tool, path, start, cache) as stream:
        for offset in range(start, count, chunk):
            size = min(chunk, count - offset)
            block = stream.read(size * FEATURE_BYTES)
            if len(block) != size * FEATURE_BYTES:
                raise ValueError(f"{path}: incomplete feature stream at row {offset}")
            rows = np.frombuffer(block, dtype=np.int32).reshape(size, 80).copy()
            if seed is not None:
                np.random.default_rng([seed, offset]).shuffle(rows)
            for i in range(0, size, batch_size):
                if offset + i >= skip * batch_size:
                    yield torch.from_numpy(rows[i:i + batch_size]).to(device)
        if stream.read(1):
            raise ValueError(f"{path}: failed to decode PSV data")


def losses(scores, rows, args, mix=None):
    if mix is None:
        if getattr(args, "stage_mix", None) is not None:
            opening, middle, end = args.stage_mix
            ply = rows[:, 79]
            mix = torch.where(ply <= 40, opening, torch.where(ply <= 100, middle, end))
        else:
            mix = args.mix
    teacher = torch.sigmoid(rows[:, 77].float() / args.temperature)
    outcome = (rows[:, 78].float() + 1) * 0.5
    target = mix * teacher + (1 - mix) * outcome
    return F.binary_cross_entropy_with_logits(scores / args.temperature, target, reduction="none")


def training_loss(scores, rows, args):
    values = losses(scores, rows, args)
    if args.opening_weight == 1:
        return values.mean()
    weights = torch.where(rows[:, 79] <= 40, args.opening_weight, 1.0)
    return (values * weights).sum() / weights.sum()


@torch.no_grad()
def validate(net, args, device, verbose=True):
    if not all(torch.isfinite(p).all() for p in net.parameters()):
        raise ValueError("non-finite model weights")
    # Use one fixed validation target across runs, even when the training mix changes.
    stats = np.zeros((4, 12), dtype=np.float64)
    for rows in batches(args.data_tool, args.validation, args.batch_size, device,
                        cache=getattr(args, "validation_features", None)):
        scores = net(rows)
        loss = losses(scores, rows, args, args.validation_mix)
        baseline = losses(rows[:, 76].float(), rows, args, args.validation_mix)
        teacher = losses(scores, rows, args, 1.0)
        outcome = losses(scores, rows, args, 0.0)
        delta = scores - net(rows, qat=False)
        metrics = torch.stack((loss, baseline, teacher, outcome, delta, scores,
                               rows[:, 77].float(), rows[:, 79].float()))
        loss, base, teacher, outcome, delta, x, y, ply = metrics.cpu().numpy().astype(np.float64)
        values = np.stack((np.ones_like(x), loss, base, teacher, outcome, delta**2,
                           (x-y)**2, x, y, x*x, y*y, x*y), axis=1)
        stats[0] += values.sum(0)
        for i, mask in enumerate((ply <= 40, (ply > 40) & (ply <= 100), ply > 100), 1):
            stats[i] += values[mask].sum(0)
    results = []
    for stage, totals in zip(("all", *STAGES), stats):
        n, loss, base, teacher, outcome, error, squared, x, y, xx, yy, xy = totals.tolist()
        if not n:
            continue
        denom = math.sqrt(max(0, n*xx - x*x) * max(0, n*yy - y*y))
        corr = (n*xy - x*y) / denom if denom else math.nan
        results.append(dict(stage=stage, positions=int(n), validation_loss=loss/n,
                            material_loss=base/n, teacher_loss=teacher/n, outcome_loss=outcome/n,
                            teacher_rmse=math.sqrt(squared/n), correlation=corr,
                            quantization_rmse=math.sqrt(error/n)))
        if verbose:
            print(f"  validation {stage}: n={int(n):,} loss={loss/n:.6f} material loss={base/n:.6f} "
                  f"teacher={teacher/n:.6f} outcome={outcome/n:.6f} r={corr:.4f} "
                  f"teacher RMSE={math.sqrt(squared/n):.2f} quantization RMSE={math.sqrt(error/n):.2f}",
                  flush=True)
    return results


def record_validation(progress, net, args, device, epoch, lr=None, train_loss=None):
    validation = argparse.Namespace(**vars(args))
    validation.temperature = args.validation_temperature
    metrics = validate(net, validation, device)
    loss = metrics[0]["validation_loss"]
    if not math.isfinite(loss):
        raise ValueError("non-finite validation loss")
    if loss < progress["best_loss"]:
        progress.update(best_loss=loss, best_epoch=epoch,
                        best_weights=torch.frombuffer(bytearray(net.export()), dtype=torch.uint8))
    mixes = {}
    if getattr(args, "stage_mix", None) is not None:
        mixes = dict(zip(STAGES, args.stage_mix))
        mixes["all"] = "/".join(map(str, args.stage_mix))
    for row in metrics:
        progress["history"].append(dict(epoch=epoch, lr=lr, mix=mixes.get(row["stage"], args.mix),
                                        validation_mix=args.validation_mix,
                                        train_loss=train_loss if row["stage"] == "all" else None,
                                        best_epoch=progress["best_epoch"], **row,
                                        temperature=args.temperature,
                                        validation_temperature=args.validation_temperature))
    print(f"  best epoch={progress['best_epoch']} loss={progress['best_loss']:.6f}", flush=True)


def save_checkpoint(directory, net, optimizer, args, progress, epoch, batch):
    # Older trainers must not silently resume a staged run with a constant mix.
    version = 3 if getattr(args, "stage_mix", None) is not None else 2
    if args.validation_temperature != args.temperature:
        version = 4  # Older trainers would switch validation targets mid-run.
    if net.model != MODEL:
        version = 5  # Older trainers only support 32 units.
    settings = {k: v for k, v in vars(args).items() if k not in ("train_features", "validation_features")}
    state = dict(version=version, args=settings, model=net.state_dict(), progress=progress,
                 optimizer=optimizer.state_dict(), epoch=epoch, batch=batch,
                 torch_rng=torch.get_rng_state())
    tmp = directory / "checkpoint.pt.tmp"
    torch.save(state, tmp)
    tmp.replace(directory / "checkpoint.pt")


def write_weights(directory, data, model):
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / (model.filename + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(directory / model.filename)


def publish(directory, progress, model):
    # The checkpoint is authoritative. Rebuild both outputs on resume so a
    # crash between renames cannot leave duplicate epochs or stale best weights.
    if not progress["history"]:
        return
    write_weights(directory / "best", progress["best_weights"].numpy().tobytes(), model)
    tmp = directory / "history.csv.tmp"
    with tmp.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=progress["history"][0].keys())
        writer.writeheader()
        writer.writerows(progress["history"])
    tmp.replace(directory / "history.csv")


def stopped(progress, epoch, patience):
    return patience > 0 and epoch - progress["best_epoch"] >= patience


def fingerprint(path):
    with Path(path).open("rb") as stream:
        return digest_stream(stream).hex()


def train(args, state):
    args.model = getattr(args, "model", DEFAULT_MODEL)
    model = HALF_KP_MODELS[args.model]
    if getattr(args, "validation_mix", None) is None:
        args.validation_mix = args.mix
    args.validation_temperature = getattr(args, "validation_temperature", args.temperature)
    args.patience = getattr(args, "patience", 0)
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    directory = Path(args.output)
    directory.mkdir(parents=True, exist_ok=True)
    outputs = ("checkpoint.pt", model.filename, "history.csv", Path("best") / model.filename)
    if not state and any((directory / f).exists() for f in outputs):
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
    args.train_features = args.validation_features = None
    if getattr(args, "feature_cache", None):
        tool_hash = fingerprint(args.data_tool)
        args.train_features, args.validation_features = (
            cache_features(Path(args.feature_cache), args.data_tool, path, sha, tool_hash)
            for path, sha in zip((args.train, args.validation), hashes)
        )
    torch.manual_seed(args.seed)
    params = (load_parameters(Path(args.init), model) if args.init and not state
              else initial_parameters(model, np.random.default_rng(args.seed)))
    net = HalfKP(params, model).to(device)
    optimizer = torch.optim.Adam(net.parameters(), lr=args.lr)
    start = skip = 0
    progress = dict(best_loss=math.inf, best_epoch=0, history=[], train_sum=0.0, seen=0)
    if state:
        net.load_state_dict(state["model"])
        optimizer.load_state_dict(state["optimizer"])
        torch.set_rng_state(state["torch_rng"])
        start, skip = state["epoch"], state["batch"]
        if state["version"] >= 2:
            progress = state["progress"]
            for row in progress["history"]:
                row.setdefault("temperature", args.temperature)
                row.setdefault("validation_temperature", args.validation_temperature)
        else:
            # Old checkpoints have no validation history or partial training loss.
            progress["best_epoch"] = start
            if skip:
                progress["train_sum"] = None
            else:
                record_validation(progress, net, args, device, start)
        publish(directory, progress, model)
        if not skip and start:
            write_weights(directory, net.export(), model)
        if start == args.epochs or stopped(progress, start, args.patience):
            print("Training already complete")
            return
    else:
        print(f"Initial model on {device}", flush=True)
        record_validation(progress, net, args, device, 0)
        if args.init:
            # Keep the comparison valid on resume even if the init file is gone.
            progress["init_sha256"] = hashlib.sha256(progress["best_weights"].numpy()).hexdigest()
        save_checkpoint(directory, net, optimizer, args, progress, 0, 0)
        publish(directory, progress, model)

    for epoch in range(start, args.epochs):
        lr = args.lr * (args.final_lr / args.lr) ** (epoch / max(1, args.epochs - 1))
        for group in optimizer.param_groups:
            group["lr"] = lr
        print(f"Epoch {epoch + 1}/{args.epochs} on {device}, lr={lr:.6g}, skipping {skip} batches", flush=True)
        data = batches(args.data_tool, args.train, args.batch_size, device, args.seed + epoch, skip,
                       cache=args.train_features)
        running = torch.tensor(progress["train_sum"] or 0.0, device=device)
        for step, rows in enumerate(data, skip + 1):
            optimizer.zero_grad(set_to_none=True)
            loss = training_loss(net(rows), rows, args)
            loss.backward()
            optimizer.step()
            running += loss.detach() * len(rows)
            progress["seen"] += len(rows)
            if step % args.checkpoint_every == 0:
                if not torch.isfinite(loss):
                    raise ValueError("non-finite training loss")
                if progress["train_sum"] is not None:
                    progress["train_sum"] = running.item()
                save_checkpoint(directory, net, optimizer, args, progress, epoch, step)
                print(f"  checkpoint at batch {step:,}, loss={loss.item():.6f}", flush=True)
        skip = 0
        mean = running.item() / progress["seen"] if progress["train_sum"] is not None else None
        progress.update(train_sum=0.0, seen=0)
        record_validation(progress, net, args, device, epoch + 1, lr, mean)
        save_checkpoint(directory, net, optimizer, args, progress, epoch + 1, 0)
        exported = net.export()
        if "init_sha256" in progress and hashlib.sha256(exported).hexdigest() == progress["init_sha256"]:
            print(f"Warning: epoch {epoch + 1} quantized weights are identical to --init. "
                  "Check the learning rate and number of updates.", file=sys.stderr)
        write_weights(directory, exported, model)
        publish(directory, progress, model)
        if stopped(progress, epoch + 1, args.patience):
            print(f"Early stopping after {args.patience} epochs without improvement")
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
    parser.add_argument("--model", choices=HALF_KP_MODELS, help="mirrored HalfKP width (default: 32)")
    parser.add_argument("--train")
    parser.add_argument("--validation")
    parser.add_argument("--data-tool")
    parser.add_argument("--output")
    parser.add_argument("--feature-cache", metavar="DIR", help="reuse decoded rows (320 bytes per position)")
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
    parser.add_argument("--validation-temperature", type=float,
                        help="fixed validation temperature (default: training temperature)")
    parser.add_argument("--opening-weight", type=float, help="loss multiplier for positions through ply 40")
    parser.add_argument("--patience", type=int, help="stop after N unimproved epochs (0 disables)")
    parser.add_argument("--validation-mix", type=float,
                        help="fixed validation teacher fraction (default: --mix or 0.75 with --stage-mix)")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--mix", type=float, help="teacher fraction, remaining weight goes to game outcome")
    target.add_argument("--stage-mix", type=float, nargs=3, metavar=("OPENING", "MIDDLE", "END"),
                        help="training teacher fractions for plies 1-40, 41-100 and 101+")
    options = vars(parser.parse_args())
    if "feature_cache" in options:
        options["feature_cache"] = str(Path(options["feature_cache"]).resolve())
    state = None
    if "resume" in options:
        if options.keys() - {"resume", "device", "feature_cache"}:
            parser.error("--resume only accepts --device and --feature-cache as overrides")
        checkpoint = Path(options.pop("resume")).resolve()
        state = torch.load(checkpoint, map_location="cpu", weights_only=True)
        options["output"] = str(checkpoint.parent)
        if state["version"] not in (1, 2, 3, 4, 5):
            parser.error("unsupported checkpoint version")
        args = argparse.Namespace(**{"opening_weight": 1.0, **state["args"], **options})
    else:
        defaults = dict(epochs=10, patience=0, batch_size=8192, checkpoint_every=1000, seed=42,
                        lr=0.001, final_lr=0.00001, temperature=600.0, mix=0.75, opening_weight=1.0,
                        device="auto", init=None, data_tool="out/build/nnue-half-kp/sunfish_psv")
        args = argparse.Namespace(**{**defaults, **options})
        for key in ("train", "validation", "output", "data_tool"):
            if not getattr(args, key, None):
                parser.error(f"--{key} is required for a new run")
            setattr(args, key, str(Path(getattr(args, key)).resolve()))
        if min(args.epochs, args.batch_size, args.checkpoint_every) <= 0 or args.seed < 0:
            parser.error("counts must be positive and seed nonnegative")
        if args.patience < 0 or not 0 <= getattr(args, "validation_mix", args.mix) <= 1:
            parser.error("patience must be nonnegative and validation mix must be in [0, 1]")
        if not math.isfinite(args.opening_weight) or args.opening_weight <= 0:
            parser.error("--opening-weight must be positive and finite")
        if any(not 0 <= value <= 1 for value in getattr(args, "stage_mix", ())):
            parser.error("--stage-mix requires three fractions in [0, 1]")
        if not 0 <= args.mix <= 1 or not all(math.isfinite(x) and x > 0 for x in
                                             (args.lr, args.final_lr, args.temperature,
                                              getattr(args, "validation_temperature", args.temperature))):
            parser.error("mix must be in [0, 1], learning rates and temperature must be positive")
    try:
        train(args, state)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
