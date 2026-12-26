"""Integration checks for the native PSV tools and the CPU trainer."""

from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Timer
import unittest
from unittest.mock import patch

import numpy as np
import torch

import benchmark
import compare
import compare_labels
import depth
import feature_stats
import prepare
import relabel
import stats
import scale
import train


BUILD = Path(os.environ.get("SUNFISH_BUILD", "out/build/nnue-half-kp"))
PSV = BUILD / "sunfish_psv"
GEN = BUILD / "sunfish_gensfen"

# PackedSfenValue fixtures checked against cshogi 1.3.4.
POSITIONS = [
    ("lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1", "7g7f",
     "58a451220ceb67227e9653221caf447824c22b119e53221ceb6f223e9651220c55ff3b1e0100ff00"),
    ("lnsgkgsnl/1r5b1/ppppppppp/9/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL w - 2", "3c3d",
     "59a451220ceb67227e9653221caf447824c22b119e53121ceb6f223e9651220c55ff150a0200ff00"),
    ("lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 3", "8h2b+",
     "58a451220ceb67227e9693241caf447824c22b119e53121ceb6f223e9651220c55ff0aa30300ff00"),
    ("lnsgkgsnl/1r5+B1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/7R1/LNSGKGSNL w B 4", "3a2b",
     "59a451220ceb57227e9693241caf447824c22b119e53121ceb6f222ca344181e55ff0a090400ff00"),
    ("lnsgkg1nl/1r5s1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/7R1/LNSGKGSNL b Bb 5", "B*5e",
     "58a451220ceb99889f0549385e89f0488457223ca72438d6df44584689303c9e55ffa8420500ff00"),
]


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data.psv"
        self.data.write_bytes(b"".join(bytes.fromhex(row[2]) for row in POSITIONS))

    def test_psv(self):
        lines = "".join(f"{sfen}\t-171\t{move}\t-1\n" for sfen, move, _ in POSITIONS)
        self.assertEqual(subprocess.check_output([PSV, "pack"], input=lines.encode()), self.data.read_bytes())
        self.assertEqual(subprocess.check_output([PSV, "unpack", self.data], text=True), lines)
        rows, = train.batches(PSV, self.data, 8, "cpu")
        for i, (sfen, _, _) in enumerate(POSITIONS):
            ids, _ = train.MODEL.encode(sfen)
            np.testing.assert_array_equal(np.sort(rows[i, :76].view(2, 38)), np.sort(ids))
            sign = 1 if i % 2 else -1
            self.assertEqual(rows[i, 77:].tolist(), [sign * 171, sign, i + 1])

    def test_invalid(self):
        for move in ("7g7f+", "K*5e", "7g7g", "7g9f", "noneX"):
            result = subprocess.run([PSV, "pack"], input=f"{POSITIONS[0][0]}\t0\t{move}\t0\n",
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
        self.data.write_bytes(self.data.read_bytes()[:-1])
        self.assertNotEqual(subprocess.run([PSV, "unpack", self.data], capture_output=True).returncode, 0)

    def test_generation(self):
        self.data.unlink()
        starts = self.root / "starts.sfen"
        starts.write_text(POSITIONS[1][0] + "\n")
        cmd = [GEN, "--depth", "3", "--nodes", "1", "--max-plies", "5",
               "--random-plies", "0", "--starts", starts, "--output", self.data]
        subprocess.run(cmd + ["--positions", "4"], check=True)
        first = self.data.read_bytes()
        self.assertEqual(first[:32], bytes.fromhex(POSITIONS[1][2])[:32])
        self.assertEqual(len(first), 160)
        self.assertNotEqual(subprocess.run(cmd + ["--positions", "6"], capture_output=True).returncode, 0)
        subprocess.run(cmd + ["--positions", "6", "--resume", "--quiet"], check=True)
        self.assertEqual(self.data.stat().st_size, 240)
        self.assertTrue(self.data.read_bytes().startswith(first))
        subprocess.check_output([PSV, "unpack", self.data])

    def test_probe(self):
        cmd = [GEN, "--probe", self.data, "--depth", "3", "--nodes", "1"]
        rows = list(csv.DictReader(subprocess.check_output(cmd, text=True).splitlines(), delimiter="\t"))
        self.assertEqual([int(r["ply"]) for r in rows], [1, 2, 3, 4, 5])
        if "iterations" in rows[0]:
            for row in rows:
                self.assertEqual(row["iterations"], "1:" + row["move"] + ",")
                self.assertLessEqual(int(row["qnodes"]), int(row["nodes"]))
                self.assertLessEqual(int(row["null_cuts"]), int(row["null_attempts"]))
                self.assertLessEqual(int(row["lmr_researches"]), int(row["lmr_attempts"]))
        self.assertTrue(all(r["depth"] == "1" and r["status"] == "ok" for r in rows))
        self.assertNotEqual(subprocess.run(cmd + ["--max-plies", "5"], capture_output=True).returncode, 0)
        for data in (b"", self.data.read_bytes()[:-1], bytes(40)):
            self.data.write_bytes(data)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)

    @unittest.skipUnless((BUILD / "sunfish_usi").exists(), "build sunfish_usi for USI tests")
    def test_short_time_and_node_limit(self):
        for limit, ms in ((0, 500), (1, 60000)):
            with subprocess.Popen([BUILD / "sunfish_usi"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True) as engine:
                timer = Timer(10, engine.kill)
                timer.start()
                try:
                    def until(command, prefix):
                        print(command, file=engine.stdin, flush=True)
                        for line in engine.stdout:
                            if line.startswith(prefix):
                                return line.split()
                        self.fail(f"missing {prefix}")

                    until("usi", "usiok")
                    until(f"setoption name UseBook value false\nsetoption name MaxNodes value {limit}\nisready",
                          "readyok")
                    reply = until(f"usinewgame\nposition startpos\ngo btime 0 wtime 0 byoyomi {ms}", "bestmove")
                    self.assertNotEqual(reply[1], "resign")
                finally:
                    timer.cancel()
                    if engine.poll() is None:
                        engine.kill()

    def test_probe_updates(self):
        cmd = [GEN, "--probe", self.data, "--depth", "1", "--nodes", "0",
               "--probe-ms", "500", "--check-updates"]
        rows = list(csv.DictReader(subprocess.check_output(cmd, text=True).splitlines(), delimiter="\t"))
        self.assertEqual(len(rows), len(POSITIONS))
        self.assertEqual(int(rows[0]["checked"]), 30)
        self.assertTrue(all(int(row["checked"]) > 0 for row in rows))
        scores = subprocess.check_output([PSV, "evaluate", self.data, train.MODEL.filename], text=True)
        self.assertEqual([row["static_black"] for row in rows], scores.splitlines())
        for option in (["--probe-ms", "5"], ["--check-updates"]):
            generate = [GEN, "--positions", "1", "--output", self.root / "bad.psv"]
            self.assertNotEqual(subprocess.run(generate + option, capture_output=True).returncode, 0)

    def test_depth_comparison(self):
        records = np.fromfile(self.data, dtype=stats.RECORD)
        records["ply"] = [1, 40, 41, 100, 101]
        records.tofile(self.data)
        selected = depth.sample(self.data, 1, 42)
        np.testing.assert_equal(selected, depth.sample(self.data, 1, 42))
        with self.assertRaises(ValueError):
            depth.sample(self.data, 2, 42)
        stream = io.StringIO()
        cmd = ["depth.py", str(self.data), "--depths", "1", "2", "--nodes", "1",
               "--per-stage", "1", "--weights", train.MODEL.filename, "--data-tool", str(GEN)]
        with redirect_stdout(stream), redirect_stderr(io.StringIO()), patch("sys.argv", cmd):
            depth.main()
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(len(rows), 12)
        self.assertEqual([r["stage"] for r in rows[:4]], list(stats.STAGES))
        self.assertEqual((rows[4]["positions"], rows[4]["reached"]), ("3", "0"))
        self.assertEqual((rows[8]["node_limit"], rows[8]["reached"]), ("0", "3"))
        self.assertEqual(float(rows[8]["move_agreement"]), 1.0)
        self.assertEqual(float(rows[8]["score_mae"]), 0.0)

    def test_compare_labels(self):
        first = np.fromfile(self.data, dtype=stats.RECORD)
        first["ply"] = [1, 40, 41, 100, 101]
        first["score"][0] = -32768
        first.tofile(self.data)
        other = self.root / "other.psv"
        changed = first.copy()
        changed["score"][0] = 32767
        changed["move"][3] += 1
        changed.tofile(other)
        rows = list(compare_labels.compare_labels(self.data, other, block=2))
        self.assertEqual([r["positions"] for r in rows], [5, 2, 2, 1])
        self.assertEqual([r["move_changes"] for r in rows], [1, 0, 1, 0])
        self.assertEqual(rows[0]["score_changes"], 1)
        self.assertEqual(rows[1]["mean_absolute_change"], 65535 / 2)
        for field in ("position", "ply", "result", "padding"):
            bad = first.copy()
            bad[field][-1] = bytes(32) if field == "position" else 1
            bad.tofile(other)
            with self.assertRaisesRegex(ValueError, f"{field} mismatch at record 5"):
                list(compare_labels.compare_labels(self.data, other, block=2))
        other.write_bytes(b"x")
        with self.assertRaises(ValueError):
            list(compare_labels.compare_labels(self.data, other))

    def test_relabel(self):
        original = self.data.read_bytes()
        args = Namespace(input=self.data, output=self.root / "new.psv", min_ply=2, max_ply=4,
                         data_tool=GEN, weights=train.MODEL.filename, nodes=1000, depth=2,
                         seed=42, workers=2)
        with redirect_stdout(io.StringIO()):
            counts = relabel.relabel(args)
        self.assertEqual(counts["updated"], 3)
        output = args.output.read_bytes()
        self.assertEqual(self.data.read_bytes(), original)
        self.assertEqual(output[:40], original[:40])
        self.assertEqual(output[160:], original[160:])
        self.assertNotEqual(output, original)
        subset = self.root / "subset"
        subset.write_bytes(original[40:160])
        result = subprocess.check_output([GEN, "--probe", subset, "--nodes", "1000",
                                          "--depth", "2", "--seed", "42"], text=True)
        expected = list(csv.DictReader(result.splitlines(), delimiter="\t"))
        lines = subprocess.check_output([PSV, "unpack", args.output], text=True).splitlines()
        for i, row in enumerate(expected, 1):
            self.assertEqual(lines[i].split("\t"), [POSITIONS[i][0], row["score"], row["move"], "-1"])
        with self.assertRaises(ValueError):
            relabel.relabel(args)
        with patch.object(relabel, "BLOCK", 2), redirect_stdout(io.StringIO()):
            args.output = self.root / "parallel"
            relabel.relabel(args)
            parallel = args.output.read_bytes()
            args.workers = 1
            args.output = self.root / "serial"
            relabel.relabel(args)
            self.assertEqual(parallel, args.output.read_bytes())

    def test_search_budget(self):
        args = Namespace(input=self.data, output=self.root / "out", min_ply=0, max_ply=65535,
                         data_tool=GEN, weights=train.MODEL.filename, nodes=1000, depth=2,
                         seed=42, workers=1, search_seconds=0.003)
        header = "index\tply\tstatus\tdepth\tmove16\tscore\tcpu_ms\n"
        rows = ("0\t1\tok\t2\t1\t99\t1\n"
                "1\t2\tmate\t2\t0\t0\t2\n"
                "2\t3\tok\t2\t2\t55\t1\n")
        with patch.object(subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.stdout = io.StringIO(header + rows)
            process.poll.return_value = None
            counts = relabel.relabel(args)
            process.terminate.assert_called_once()
            self.assertEqual(counts["cpu_ms"], 3)
            self.assertEqual(counts["positions"], 2)
            self.assertEqual(counts["skipped"], 1)
            self.assertEqual(counts["limited"], 1)
            out = np.fromfile(args.output, dtype=stats.RECORD)
            self.assertEqual(len(out), 2)
            self.assertEqual(out[0]["score"], 99)
            self.assertEqual(out[1].tobytes(), self.data.read_bytes()[40:80])
            args.output = self.root / "bad"
            process.wait.return_value = 0
            for bad in ("", header, header + rows.splitlines()[0],
                        header + rows.replace("99\t1", "99\tnan"),
                        header + rows.replace("99\t1", "99\t-1")):
                process.stdout = io.StringIO(bad)
                with self.assertRaises(ValueError):
                    relabel.relabel(args)
                self.assertFalse(args.output.exists())
        args.search_seconds = 60
        counts = relabel.relabel(args)
        self.assertEqual(counts["limited"], 0)
        self.assertEqual(counts["positions"], len(POSITIONS))
        args.search_seconds = None
        args.output = self.root / "full"
        relabel.relabel(args)
        self.assertEqual((self.root / "bad").read_bytes(), args.output.read_bytes())

    def test_relabel_errors(self):
        args = Namespace(input=self.data, output=self.root / "out", min_ply=1, max_ply=40,
                         data_tool=GEN, weights=train.MODEL.filename, nodes=1, depth=1,
                         seed=42, workers=1)
        with patch.object(subprocess, "check_output", return_value="index\tply\tmove16\n"):
            with self.assertRaises(ValueError):
                relabel.relabel(args)
        self.assertFalse(args.output.exists())
        row = self.data.read_bytes()[:40]
        self.data.write_bytes(row)
        status = "index\tply\tstatus\tdepth\tmove16\n0\t1\tmate\t1\t0\n"
        with patch.object(subprocess, "check_output", return_value=status):
            output, counts = relabel.relabel_block(args, self.root, 0, row)
        self.assertEqual(output, row)
        self.assertEqual(counts["skipped"], 1)
        self.data.write_bytes(row[:-1])
        with self.assertRaises(ValueError):
            relabel.relabel(args)
        self.assertFalse(args.output.exists())

    def test_score_scale(self):
        rows = np.fromfile(self.data, dtype=stats.RECORD)[:3]
        # The second position is White to move. Ignore the mate score.
        probe = [dict(index=i, ply=i+1, score=value, depth=3, static_black=0,
                      status="ok" if i < 2 else "mate")
                 for i, value in enumerate([30, 10, 15000])]
        result = list(scale.summarize(rows, probe, np.array([10, -10, 0]),
                                      np.array([20, 0, 0])))
        total, positional = [r for r in result if r["stage"] == "all" and
                             r["x"] == "nnue" and r["y"] == "search"]
        self.assertEqual(total["excluded"], 1)
        self.assertAlmostEqual(total["slope"], 2)
        self.assertAlmostEqual(total["intercept"], -10)
        self.assertEqual(total["sign_agreement"], 0.5)
        self.assertIsNone(positional["slope"])
        self.assertAlmostEqual(positional["rmse"], 10)

    def test_probe_diagnostics(self):
        row = dict(qnodes=60, null_attempts=4, null_cuts=3, lmr_attempts=10, lmr_researches=1,
                   asp_attempts=5, asp_high=2, asp_low=1, iterations="1:7g7f,2:2g2f,3:2g2f,")
        result = benchmark.diagnostics([row], 100)
        self.assertEqual(result["qnode_rate"], 0.6)
        self.assertEqual(result["null_cut_rate"], 0.75)
        self.assertEqual(result["lmr_research_rate"], 0.1)
        self.assertEqual(result["asp_high_rate"], 0.4)
        self.assertEqual(result["asp_low_rate"], 0.2)
        self.assertEqual(result["move_change_rate"], 0.5)
        self.assertEqual(benchmark.transitions([row]), {2: [1, 1], 3: [1, 0]})
        self.assertIsNone(benchmark.ratio(0, 0))

    def test_benchmark(self):
        records = np.fromfile(self.data, dtype=stats.RECORD)
        records["ply"] = [1, 40, 41, 100, 101]
        records.tofile(self.data)
        cmd = ["benchmark.py", str(self.data), "--legacy", str(GEN), "--nnue", str(GEN),
               "--legacy-weights", train.MODEL.filename, "--nnue-weights", train.MODEL.filename,
               "--per-stage", "1", "--nodes", "1000"]
        stream = io.StringIO()
        with patch("sys.argv", cmd), redirect_stdout(stream):
            benchmark.main()
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0]["positions"], "3")
        self.assertEqual(rows[0]["static_sd"], rows[1]["static_sd"])
        self.assertEqual(float(rows[0]["move_agreement"]), 1)
        self.assertGreater(int(rows[0]["checked"]), 0)

    def test_feature_cache(self):
        directory = self.root / "cache"
        self.data.write_bytes(self.data.read_bytes() * 5)
        args = (directory, PSV, self.data, train.fingerprint(self.data), train.fingerprint(PSV))
        path = Path(train.cache_features(*args))
        original = path.read_bytes()
        self.assertEqual(len(original), 32 + 25 * 320)
        with patch.object(subprocess, "run", side_effect=AssertionError):
            self.assertEqual(train.cache_features(*args), str(path))
        streamed = torch.cat(list(train.batches(PSV, self.data, 2, "cpu", 123)))
        cached = torch.cat(list(train.batches(PSV, self.data, 2, "cpu", 123, 10, path)))
        torch.testing.assert_close(cached, streamed[20:])
        for data in (original[:-1], original[:-1] + bytes([original[-1] ^ 1])):
            path.write_bytes(data)
            train.cache_features(*args)
            self.assertEqual(path.read_bytes(), original)

    def test_searched_opening(self):
        cmd = [GEN, "--seed", "11", "--depth", "3", "--nodes", "200", "--positions", "24",
               "--max-plies", "6", "--random-plies", "4", "--opening-candidates", "4",
               "--opening-margin", "100", "--output"]
        first, second = self.root / "first", self.root / "second"
        for path in (first, second):
            subprocess.run(cmd + [path], check=True)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        rows = subprocess.check_output([PSV, "unpack", first], text=True).splitlines()
        self.assertEqual([int(row.split()[3]) for row in rows], list(range(1, 7)) * 4)
        self.assertTrue(all(row.split()[5] != "none" for row in rows))
        self.assertGreater(len({row.split()[0] for row in rows[4::6]}), 1)

    def test_periodic_opening(self):
        cmd = [GEN, "--seed", "11", "--depth", "2", "--nodes", "300", "--positions", "80",
               "--max-plies", "10", "--opening-margin", "10000", "--balance-openings"]

        def generate(name, prefix, *extra):
            path = self.root / name
            subprocess.run(cmd + ["--opening-candidates", "4", "--random-plies", str(prefix),
                                  *extra, "--output", path], check=True)
            return path.read_bytes()

        # An interval of one must include every ply through the inclusive limit.
        self.assertEqual(generate("full", 8),
                         generate("every", 2, "--branch-interval", "1", "--branch-until", "8"))
        sparse = generate("sparse", 2, "--branch-interval", "3", "--branch-until", "8")
        self.assertEqual(sparse, generate("again", 2, "--branch-interval", "3", "--branch-until", "9"))
        prefix = generate("prefix", 2)
        self.assertNotEqual(sparse, prefix)
        # No additional MultiPV search until ply 5 of the first game.
        self.assertEqual(sparse[:4 * 40], prefix[:4 * 40])
        for extra in (["--branch-interval", "2"], ["--branch-until", "8"],
                      ["--branch-interval", "0", "--branch-until", "8"],
                      ["--branch-interval", "3", "--branch-until", "4"],
                      ["--branch-interval", "3", "--branch-until", "11"]):
            bad = subprocess.run(cmd + ["--random-plies", "2", "--opening-candidates", "4",
                                        *extra, "--output", self.root / "invalid"], capture_output=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertFalse((self.root / "invalid").exists())

    def test_balanced_opening(self):
        cmd = [GEN, "--seed", "9", "--depth", "1", "--nodes", "1", "--positions", "8",
               "--max-plies", "2", "--random-plies", "1", "--balance-openings",
               "--opening-margin", "10000", "--opening-candidates"]
        bad = subprocess.run(cmd + ["1", "--output", self.root / "invalid"], capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        paths = [self.root / "a", self.root / "b"]
        for path in paths:
            subprocess.run(cmd + ["4", "--output", path], check=True)
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        report = stats.analyze(paths, by_ply=2)
        self.assertEqual(report["all"]["unique"], 5)
        # With four eligible moves, no position after move one may repeat
        # until all four games have selected different positions.
        first, second = report["by_ply"]
        self.assertEqual((first["unique"], first["most_frequent"]), (1, 8))
        self.assertEqual((second["unique"], second["most_frequent"]), (4, 2))

    def test_separate_games(self):
        training, validation = self.root / "train", self.root / "val"
        games = self.root / "reserved.psv"
        data = self.data.read_bytes()
        self.data.write_bytes(data[:120])
        games.write_bytes(data[80:120] + data[120:] * 2)
        prepare.prepare([self.data], training, validation, 0.1, 42, [games])

        def positions(path):
            blob = path.read_bytes()
            return sorted(blob[i:i+40] for i in range(0, len(blob), 40))

        self.assertEqual(positions(training), positions(self.data))
        self.assertEqual(positions(validation), sorted([data[120:160], data[160:]]))
        with self.assertRaises(ValueError):
            prepare.prepare([games], self.root / "a", self.root / "b", 0.1, 42, [games])

    def test_fixed_exclusions(self):
        data = self.data.read_bytes()
        first, second, out = self.root / "first", self.root / "second", self.root / "out"
        first.write_bytes(data[:32] + bytes(8))
        second.write_bytes(data[40:120])
        prepare.prepare([self.data] * 2, out, None, 0.1, 42, exclude=[first, second])
        self.assertEqual(out.stat().st_size, 80)
        for pos in (data[120:160], data[160:]):
            self.assertIn(pos, out.read_bytes())
        with self.assertRaises(ValueError):
            prepare.prepare([second], self.root / "empty", None, 0.1, 42, exclude=[self.data])

    def test_feature_stats(self):
        training = self.root / "training"
        training.write_bytes(self.data.read_bytes()[:40])
        all_rows, opening = feature_stats.analyze(PSV, training, self.data, 2)
        self.assertEqual(all_rows["training_positions"], 1)
        self.assertEqual(all_rows["test_activations"], 5 * 76)
        self.assertEqual(all_rows["positions_with_unseen"], 4)
        self.assertEqual(all_rows["stage"], "all")
        self.assertEqual(opening["stage"], "1-40")
        self.assertEqual(all_rows["unseen_activations"], opening["unseen_activations"])
        same, _ = feature_stats.analyze(PSV, self.data, self.data, 1)
        self.assertEqual(same["below_threshold_activations"], 0)
        self.assertEqual(same["rows_at_threshold"], same["active_rows"])
        training.write_bytes(b"x")
        with self.assertRaises(ValueError):
            list(feature_stats.analyze(PSV, training, self.data, 2))

    def test_raw_limit(self):
        data = self.data.read_bytes()
        first, second = self.root / "first", self.root / "second"
        first.write_bytes(data[:80])
        second.write_bytes(data[40:120] + b"x")
        reserved, output = self.root / "reserved", self.root / "train"
        reserved.write_bytes(data[:40] + data[120:])
        # The duplicate counts towards the limit, the exclusion files do not.
        prepare.prepare([first, second], output, None, 0.1, 42, exclude=[reserved], limit=3)
        self.assertEqual(output.read_bytes(), data[40:80])
        self.assertEqual(len(list(prepare.records([first, second], b"42", 4))), 4)
        for limit in (0, -1, 3):
            with self.assertRaises(ValueError):
                list(prepare.records([first], b"42", limit))
        with self.assertRaises(ValueError):
            list(prepare.records([first, second], b"42", 5))

    def test_stage_mix(self):
        args = Namespace(mix=0.75, stage_mix=[1.0, 0.9, 0.75], temperature=600, opening_weight=1.0)
        rows = torch.zeros(6, 80, dtype=torch.int32)
        rows[:, 79] = torch.tensor([1, 40, 41, 100, 101, 65535])
        rows[:, 78] = 1
        scores = torch.full((6,), 600.0, requires_grad=True)
        actual = train.losses(scores, rows, args)
        # Teacher score zero gives 0.5, and the observed result is a Black win.
        target = torch.tensor([0.5, 0.5, 0.55, 0.55, 0.625, 0.625])
        torch.testing.assert_close(actual, torch.nn.functional.softplus(scores / 600) - target)
        torch.testing.assert_close(train.losses(scores, rows, args, 0.75), actual[-1].expand(6))
        train.training_loss(scores, rows, args).backward()
        self.assertTrue(torch.isfinite(scores.grad).all())
        base = ["train.py", "--train", "a", "--validation", "b", "--output", "c", "--stage-mix"]
        for invalid in (["1", "0.9"], ["nan", "0", "0"], ["1", "-1", "1"],
                        ["1", "1.1", "1"], ["1", "1", "1", "--mix", "0.9"]):
            with patch("sys.argv", base + invalid), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                train.main()

    def test_opening_weight(self):
        args = Namespace(mix=0.75, temperature=600, opening_weight=2.0)
        rows = torch.zeros(3, 80, dtype=torch.int32)
        rows[:, 79] = torch.tensor([40, 41, 120])
        scores = torch.tensor([600.0, 50.0, -100.0])
        a, b, c = train.losses(scores, rows, args)
        self.assertAlmostEqual(train.training_loss(scores, rows, args).item(), ((2*a + b + c) / 4).item())
        args.opening_weight = 1.0
        self.assertAlmostEqual(train.training_loss(scores, rows, args).item(), ((a + b + c) / 3).item())

    def test_statistics(self):
        report = stats.analyze([self.data, self.data])
        self.assertIsNone(report["101+"])
        self.assertEqual(report["all"]["unique"], 5)
        self.assertEqual(report["all"]["duplicate_rate"], 0.5)
        self.assertEqual(report["1-40"]["black_wins"], 4)
        self.assertEqual(report["1-40"]["white_wins"], 6)
        self.assertEqual(report["all"]["by_turn"]["white"]["mean_black_score"], 171)
        self.assertEqual(report["all"]["by_turn"]["black"]["mean_black_score"], -171)
        rows = np.fromfile(self.data, dtype=stats.RECORD)
        rows["ply"] = [1, 40, 41, 100, 101]
        rows["score"] = [-32768, 0, 70, 100, 123]
        rows.tofile(self.data)
        report = stats.analyze([self.data], duplicates=False)
        self.assertNotIn("unique", report["all"])
        self.assertEqual(report["all"]["abs_score"]["max"], 32768)
        self.assertEqual(report["all"]["abs_score"]["median"], 100)
        self.assertEqual([report[k]["positions"] for k in stats.STAGES], [5, 2, 2, 1])
        rows["result"][0] = -128
        rows.tofile(self.data)
        with self.assertRaises(ValueError):
            stats.analyze([self.data])
        self.data.write_bytes(b"x")
        with self.assertRaises(ValueError):
            stats.analyze([self.data])

    def test_widths(self):
        rows, = train.batches(PSV, self.data, 8, "cpu")
        paths = []
        for width in (32, 64, 128):
            name = "MIRRORED_HALF_KP" + (f"_{width}" if width != 32 else "")
            model = train.HALF_KP_MODELS[name]
            net = train.HalfKP(train.initial_parameters(model, np.random.default_rng(1)), model)
            path = self.root / model.filename
            paths.append(str(path))
            path.write_bytes(net.export())
            self.assertEqual(path.stat().st_size, 8 + 69032 * width)
            restored = train.HalfKP(train.load_parameters(path, model), model)
            with torch.no_grad():
                torch.testing.assert_close(net(rows), restored(rows), rtol=0, atol=0)
            if width != 32:
                with self.assertRaises(ValueError):
                    train.load_parameters(path, train.MODEL)
        output = io.StringIO()
        cmd = ["compare.py", "--test", str(self.data), "--data-tool", str(PSV), *paths]
        with patch("sys.argv", cmd), redirect_stdout(output):
            compare.main()
        self.assertEqual([r["weights"] for r in csv.DictReader(io.StringIO(output.getvalue()))
                          if r["stage"] == "all"], paths)

    def test_wide_checkpoint(self):
        training, validation = self.root / "train", self.root / "val"
        prepare.prepare([self.data], training, validation, 0.2, 42)
        name = "MIRRORED_HALF_KP_64"
        run = self.root / "run"
        cmd = ["train.py", "--train", str(training), "--validation", str(validation),
               "--output", str(run), "--data-tool", str(PSV), "--device", "cpu",
               "--epochs", "1", "--model", name]
        with redirect_stdout(io.StringIO()), patch("sys.argv", cmd):
            train.main()
        weights = run / train.HALF_KP_MODELS[name].filename
        original = weights.read_bytes()
        weights.unlink()
        with redirect_stdout(io.StringIO()), patch("sys.argv", ["train.py", "--resume", str(run / "checkpoint.pt")]):
            train.main()
        self.assertEqual(weights.read_bytes(), original)
        self.assertFalse((run / train.MODEL.filename).exists())

    def test_best_and_patience(self):
        training, validation = self.root / "train", self.root / "val"
        prepare.prepare([self.data], training, validation, 0.2, 42)
        run = self.root / "run"
        cmd = ["train.py", "--train", str(training), "--validation", str(validation),
               "--output", str(run), "--data-tool", str(PSV), "--device", "cpu",
               "--patience", "1", "--epochs", "4", "--mix", "1", "--validation-mix", "0.75"]
        snapshots = []
        scores = iter([0.6, 0.5, 0.55])

        def synthetic(net, args, device):
            snapshots.append(net.export())
            return [dict(stage="all", validation_loss=next(scores))]

        with redirect_stdout(io.StringIO()), patch("sys.argv", cmd), patch.object(train, "validate", synthetic):
            train.main()
        self.assertEqual(len(snapshots), 3)
        self.assertEqual((run / "best" / train.MODEL.filename).read_bytes(), snapshots[1])
        self.assertEqual((run / train.MODEL.filename).read_bytes(), snapshots[2])
        history = (run / "history.csv").read_bytes()
        (run / "history.csv").write_text("incomplete")
        (run / "best" / train.MODEL.filename).unlink()
        with redirect_stdout(io.StringIO()), patch("sys.argv", ["train.py", "--resume", str(run / "checkpoint.pt")]):
            train.main()
        self.assertEqual((run / "history.csv").read_bytes(), history)
        self.assertEqual((run / "best" / train.MODEL.filename).read_bytes(), snapshots[1])

    def test_unchanged_init_warning(self):
        training, validation = self.root / "train", self.root / "val"
        prepare.prepare([self.data], training, validation, 0.2, 42)
        initial = self.root / "init.bin"
        initial.write_bytes(train.HalfKP(train.initial_parameters(
            train.MODEL, np.random.default_rng(42))).export())
        run = self.root / "run"
        cmd = ["train.py", "--init", str(initial), "--train", str(training),
               "--validation", str(validation), "--output", str(run),
               "--epochs", "1", "--lr", "1e-8", "--device", "cpu", "--data-tool", str(PSV)]
        errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(errors), patch("sys.argv", cmd):
            train.main()
        self.assertIn("quantized weights are identical to --init", errors.getvalue())
        self.assertEqual(initial.read_bytes(), (run / train.MODEL.filename).read_bytes())

    def test_split_and_resume(self):
        training, validation = self.root / "train", self.root / "val"
        prepare.prepare([self.data, self.data], training, validation, 0.2, 42)
        self.assertEqual(training.stat().st_size, 4 * 40)
        self.assertEqual(validation.stat().st_size, 40)
        self.assertNotIn(validation.read_bytes()[:32], training.read_bytes())
        training.write_bytes(training.read_bytes() * 3)
        run, resumed = self.root / "run", self.root / "resumed"
        args = Namespace(train=str(training), validation=str(validation), data_tool=str(PSV),
                         output=str(run), seed=1, init=None, epochs=1, checkpoint_every=10,
                         device="cpu", lr=0.001, final_lr=0.00001, mix=0.75, temperature=400, validation_temperature=600, batch_size=1,
                         opening_weight=2.0, stage_mix=[1.0, 0.9, 0.75])
        save = train.save_checkpoint

        def interrupt(*params):
            save(*params)
            if params[-1] == 10:
                raise InterruptedError

        with redirect_stdout(io.StringIO()):
            train.train(args, None)
            args.output = str(resumed)
            with patch.object(train, "save_checkpoint", interrupt), self.assertRaises(InterruptedError):
                train.train(args, None)
            with patch("sys.argv", ["train.py", "--resume", str(resumed / "checkpoint.pt"),
                                    "--feature-cache", str(self.root / "cache")]):
                train.main()
        weights = resumed / train.MODEL.filename
        self.assertEqual(weights.read_bytes(), (run / train.MODEL.filename).read_bytes())
        for output in ("history.csv", Path("best") / train.MODEL.filename):
            self.assertEqual((run / output).read_bytes(), (resumed / output).read_bytes())
        with (resumed / "history.csv").open() as f:
            history = [row for row in csv.DictReader(f) if row["stage"] == "all"]
        self.assertEqual([row["epoch"] for row in history], ["0", "1"])
        self.assertGreater(float(history[1]["train_loss"]), 0)
        self.assertEqual(history[1]["mix"], "1.0/0.9/0.75")
        self.assertEqual(history[1]["validation_mix"], "0.75")
        self.assertEqual(history[1]["temperature"], "400")
        self.assertEqual(history[1]["validation_temperature"], "600")
        stream = io.StringIO()
        with patch("sys.argv", ["compare.py", "--test", str(validation), "--data-tool", str(PSV),
                                str(weights)]), redirect_stdout(stream):
            compare.main()
        summary = next(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(summary["validation_loss"], history[1]["validation_loss"])
        self.assertAlmostEqual(float(summary["validation_loss"]), 0.75 * float(summary["teacher_loss"])
                               + 0.25 * float(summary["outcome_loss"]), places=6)
        native = subprocess.check_output([PSV, "evaluate", self.data, weights], text=True)
        net = train.HalfKP(train.load_parameters(weights, train.MODEL))
        rows, = train.batches(PSV, self.data, 8, "cpu")
        with torch.no_grad():
            self.assertEqual(net(rows).tolist(), list(map(int, native.splitlines())))


if __name__ == "__main__":
    torch.set_num_threads(1)
    unittest.main()
