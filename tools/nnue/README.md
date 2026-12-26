# Small NNUE

Sunfish4 adds the neural positional score to its existing material score.
All models share weights between perspectives. Each accumulator lane is
clipped to 0–127 before the output dot product. The positional score is the
Black output minus the White output, divided by 8 with truncation toward zero.
The search keeps the parent accumulator when making a move.

| Build setting | File | Format | Hidden units | Input rows | Bytes |
| --- | --- | --- | ---: | ---: | ---: |
| `MIRRORED_HALF_KP` (default) | `nnue-mirrored-half-kp.bin` | `SF4NNUE4` | 32 | 69,030 | 2,209,032 |
| `MIRRORED_HALF_KP_64` | `nnue-mirrored-half-kp-64.bin` | `SF4NNUE5` | 64 | 69,030 | 4,418,056 |
| `MIRRORED_HALF_KP_128` | `nnue-mirrored-half-kp-128.bin` | `SF4NNUE6` | 128 | 69,030 | 8,836,104 |
| `KING_RELATIVE` | `nnue-king-relative.bin` | `SF4NNUE2` | 64 | 9,858 | 631,048 |
| `KING_RELATIVE_128` | `nnue-king-relative-128.bin` | `SF4NNUE3` | 128 | 9,858 | 1,262,088 |
| `MIRRORED_PIECE_SQUARE` | `nnue-mirrored-piece-square.bin` | `SF4NNUE1` | 32 | 1,364 | 43,720 |

Set `SUNFISH_NNUE_MODEL` in Make or CMake to choose the model. The file starts
with the eight ASCII format bytes, followed by the hidden bias, the input
rows in order, and the output weights. Every value is a signed byte.

## King-relative features

Both king-relative models use the same input features. Each perspective
uses its own color as friendly. White's perspective rotates the board and
the king square by 180 degrees.

- **Board**. Relative owner, compact piece type including kings, and oriented
  square. The square index is `(9 - file) * 9 + rank - 1` in shogi coordinates.
- **King-relative**. Relative owner, compact piece type excluding kings, and
  the piece square's offset from its perspective king. Both offsets range
  from −8 to 8. File offsets increase toward file 1 in the oriented board,
  and rank offsets increase toward rank 9. File offset is the outer dimension.
- **Hand**. Relative owner, hand piece type, and count threshold. Holding two
  pawns activates the rows for at least one pawn and at least two pawns.
  The threshold capacities are `18, 4, 4, 4, 4, 2, 2` in Sunfish4 hand order.

The compact piece types follow Sunfish4's raw order with the unused slot
removed. Each feature group starts with friendly rows. A move updates the
changed rows in both perspectives. When a king moves, its own perspective is
rebuilt because the offsets changed. The opponent's perspective is updated
incrementally.

## Mirrored piece-square features

Board rows use relative owner, raw Sunfish4 piece type, file distance from
the center (0–4), and rank relative to the perspective (1–9). The 14 hand
rows follow relative owner and raw hand piece type. Each active board row is
added once, and each hand row is multiplied by the count.

## Mirrored HalfKP features

Each view orients the board with its own home rank at rank 9. If its king
is on files 1–4, the view reflects the entire board horizontally. This
places the king on one of the 45 squares on files 5–9. On file 5, the view
uses the original file order.

A feature pairs that king square with one of 1,534 piece entries. The first
76 entries cover hand count thresholds for each side in the same order as
the king-relative model. The next 1,458 cover relative owner, piece type and
oriented board square. In order, the board piece types are Pawn, Lance,
Knight, Silver, Gold, Bishop, Rook, Horse and Dragon. Promoted minor pieces
use the Gold entry. Kings serve as anchors and have no piece entries.

The 45 king squares share the same entry layout. Weights are stored
separately for each king square. A king move rebuilds its own view. Ordinary
moves, captures and drops update only the affected entries.

## Learning from self-play

See the [self-play guide (Japanese)](SELFPLAY.md) for a complete example.
Build `sunfish_gensfen` with the desired teacher evaluator and `sunfish_psv`
with the default mirrored HalfKP build. Generate 40-byte PackedSfenValue
records, split and shuffle with `prepare.py`, then train with `train.py`
using NumPy and PyTorch. The trainer combines search scores with game
outcomes. Select the output width with `train.py --model` using one of the
three mirrored HalfKP build settings above. The default is 32 units.
These builds share feature indices, so the same feature converter and
cache can be used for training all widths. Use matching builds to load
weights into the engine or run `sunfish_psv evaluate`. The Python tool
`compare.py` reads the width from each file's header.
Use `stats.py` to inspect label distributions and duplicate counts. Each run
writes `history.csv` and the best validation weights under `best/`.
Use `--resume PATH/checkpoint.pt` to restore the optimizer and history.
For a [mix comparison](MIX_EXPERIMENT.md), fix `--validation-mix` across
runs and evaluate their exported weights with `compare.py` on a separate set.
See the [stage experiment](STAGE_EXPERIMENT.md) for training with
`--stage-mix 1.0 0.9 0.75` and spreading opening choices across less frequently
visited positions with `--balance-openings`. Both features are opt-in.
To sample alternatives periodically after the opening, combine
`--branch-interval 5 --branch-until 40` with at least two opening candidates.
See the [self-play diversity experiment](DIVERSITY_EXPERIMENT.md).
See [score scale and search diagnostics](SEARCH_9420183.md) for `scale.py`, depth-by-depth move changes, and compile-time NNUE scaling.
Use `depth.py` to compare search limits on the same positions. To grow a
training set while keeping the evaluation sets fixed, run `prepare.py` with
`--exclude` for each reserved file. The trainer can reuse decoded rows with
`--feature-cache DIR` and fix the validation temperature across runs with
`--validation-temperature 600`. See the [search and training experiments](SCALE_EXPERIMENT.md)
for the commands and results on one million self-play records.

Use `relabel.py` to re-search a range of plies in an existing PSV dataset.
It writes new search scores and best moves while retaining game outcomes.
Use `compare_labels.py first.psv second.psv` to verify alignment and measure changes by stage.
See the [teacher search experiment](TEACHER_EXPERIMENT.md) for a paired comparison.
The [from-scratch experiment](FRESH_TEACHER_EXPERIMENT.md) compares both teachers across three paired seeds.
Use [a fixed search CPU budget](BUDGET_EXPERIMENT.md) to compare different numbers of positions with `relabel.py --search-seconds`.
See the [relabeling instructions](SELFPLAY.md#既存の-psv-の一部を再探索する).

The [training volume experiment](VOLUME_EXPERIMENT.md) includes weights from
three dataset sizes and paired matches. Use `prepare.py --limit` to take a
fixed number of raw records and `feature_stats.py` to measure coverage.
The [combined training experiment](COMBINED_EXPERIMENT.md) adds ten million self-play records with periodic opening choices.
The [width experiment](WIDTH_EXPERIMENT.md) compares 32, 64 and 128 units on the same training positions.

## Learning from recorded moves

The NNUE and legacy batch learners share the search that compares the recorded
move with the other legal moves. Both search the principal variation after each
move, select alternatives in the same 256-point window, and use the same
bounded sigmoid loss on the score difference between the two PV leaves.
The comparison uses the original player's perspective and includes each
leaf's material score. Fail-low alternatives are discarded. Fail-highs
contribute a fixed loss of 1 and produce no gradient.
The NNUE updates use Adam and quantized forward passes.

Each round searches again with the latest NNUE weights before training on
the new comparisons. By default, each round uses all moves and one training
epoch. Use `--max-plies 24` to train on the first 24 half-moves of each game.
Use `--init` to fine-tune weights for the same architecture, or omit it to
start from seeded random weights.

With a fresh build directory, these commands use the default architecture to
reproduce the bundled HalfKP initial weights from the small `training10.dat` sample.

```sh
cmake -S src/usi -B out/build/nnue-half-kp -DCMAKE_BUILD_TYPE=Release
cmake --build out/build/nnue-half-kp --target sunfish_nnue_learn_data

python tools/nnue/learn.py \
  --data-tool out/build/nnue-half-kp/sunfish_nnue_learn_data \
  --rounds 3 --depth 1 \
  --output out/build/nnue-half-kp/nnue-mirrored-half-kp.bin \
  kifu/learn/training10.dat
```

CSA records can be supplied in place of the `.dat` file. To train another
model, use its build setting from the table for both the CMake option and
the trainer's `--model`. Place trained weights under the selected model's
filename in the engine's working directory.

Temporary comparison data is stored next to the output and read in batches.
When a held-out game has comparable pairs, the trainer reports validation
loss before and after the round on those same PV leaves. The alternatives
are searched again for the next round, so each report describes the
comparisons from that round. The engine and bundled weights are covered by
[the MIT License](../../LICENSE.txt).
