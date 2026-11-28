# Small NNUE

Sunfish4 adds the neural positional score to its existing material score.
All models share weights between perspectives. Each accumulator lane is
clipped to 0–127 before the output dot product. The positional score is the
Black output minus the White output, divided by 8 with truncation toward zero.
The search keeps the parent accumulator when making a move.

| Build setting | File | Format | Hidden units | Input rows | Bytes |
| --- | --- | --- | ---: | ---: | ---: |
| `KING_RELATIVE` (default) | `nnue-king-relative.bin` | `SF4NNUE2` | 64 | 9,858 | 631,048 |
| `KING_RELATIVE_128` | `nnue-king-relative-128.bin` | `SF4NNUE3` | 128 | 9,858 | 1,262,088 |
| `V1` | `nnue.bin` | `SF4NNUE1` | 32 | 1,364 | 43,720 |

Set `SUNFISH_NNUE_MODEL` in Make or CMake to choose the model. The file starts
with the eight ASCII format bytes, followed by the hidden bias, the input
rows in order, and the output weights. Every value is a signed byte.

## King-relative features

The 128- and 64-unit models use the same input features. Each perspective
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

## V1 features

Board rows use relative owner, raw Sunfish4 piece type, file distance from
the center (0–4), and rank relative to the perspective (1–9). The 14 hand
rows follow relative owner and raw hand piece type. Each active board row is
added once, and each hand row is multiplied by the count.

## Distilling the legacy evaluator

The teacher is Sunfish4's legacy evaluator with a compatible optimized
`eval.bin`, such as the one in the [v0.1.3 release](https://github.com/sunfish-shogi/sunfish4/releases/tag/v0.1.3).
The data tool accepts Sunfish4 batch-learning `.dat` files and individual
CSA game records. It replays each record and labels the starting position
and each subsequent position with the teacher's static positional score
from Black's perspective. The score excludes material because the engine
adds its material score at runtime.

From the repository root, with CMake, a C++ compiler, Python and NumPy:

```sh
cmake -S src/usi -B out/build/nnue-distill -DCMAKE_BUILD_TYPE=Release -DSUNFISH_USE_NNUE=OFF
cmake --build out/build/nnue-distill --target sunfish_nnue_data

out/build/nnue-distill/sunfish_nnue_data /path/to/eval.bin kifu/learn/training10.dat \
  > out/build/nnue-distill/teacher.tsv &&
python tools/nnue/train.py --output out/build/nnue-distill/nnue-king-relative.bin \
  out/build/nnue-distill/teacher.tsv
```

For CSA input, pass the records directly, for example `kifu/learn/pro10/*.csa`.
Use either original CSA records or their converted `.dat` file for a given
corpus to avoid duplicating games. The small bundled sample is suitable for
checking the training pipeline.

The TSV starts with `# Sunfish4 NNUE distillation v1`. Each following row
contains a game ID, SFEN, and an integer score. The trainer preserves the
teacher scores, holds out entire games, and exports the epoch with the
lowest quantized validation RMSE. It trains 64 units by default. Use
`--model KING_RELATIVE_128` for 128 units or `--model V1` for the initial layout.
To try trained weights, place the file under the selected model's filename
in the engine's working directory.

The bundled 128-unit weights were distilled from the v0.1.3 teacher on
`training10.dat` with `--model KING_RELATIVE_128`. They are an initial model
trained on 1,180 positions. The bundled 64-unit and V1 weights predate distillation.
See [the MIT License](../../LICENSE.txt) for the engine and bundled weights.

## Learning from recorded moves with the Bonanza method

The NNUE and legacy batch learners share the search that compares the recorded
move with the other legal moves. Both search the principal variation after each
move, select alternatives in the same 256-point window, and use the same
bounded sigmoid loss on the score difference between the two PV leaves.
The comparison uses the original player's perspective and includes each
leaf's material score. Fail-low alternatives are discarded. Fail-highs
contribute a fixed loss of 1 and produce no gradient, as in legacy learning.
The NNUE updates use Adam and quantized forward passes.

Each round searches again with the latest NNUE weights before training on
the new comparisons. By default, each round uses all moves and one training
epoch. Use `--max-plies 24` to train on the first 24 half-moves of each game.
Use `--init` to fine-tune a model such as the output from distillation, or
omit it to start from seeded random weights. Build the data tool and choose
`--model` for the same architecture as the initial and output weights.

```sh
cmake -S src/usi -B out/build/nnue-bonanza -DCMAKE_BUILD_TYPE=Release
cmake --build out/build/nnue-bonanza --target sunfish_nnue_bonanza_data

python tools/nnue/bonanza.py \
  --data-tool out/build/nnue-bonanza/sunfish_nnue_bonanza_data \
  --init out/build/nnue-distill/nnue-king-relative.bin \
  --rounds 3 --depth 1 --max-plies 24 \
  --output out/build/nnue-bonanza/nnue-king-relative.bin \
  kifu/learn/training10.dat
```

CSA records can be supplied in place of the `.dat` file. For other models,
set `-DSUNFISH_NNUE_MODEL=KING_RELATIVE_128` or `V1` when configuring the tool
and pass the corresponding value with `--model` to the trainer. The output
uses the same file format and runtime loading rules as the distilled models.

Temporary comparison data is stored next to the output and read in batches.
When a held-out game has comparable pairs, the trainer reports validation
loss before and after the round on those same PV leaves. The alternatives
are searched again for the next round, so each report describes the
comparisons from that round.
