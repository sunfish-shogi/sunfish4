# Small NNUE

Sunfish4 adds the neural positional score to its existing material score.
Both models share weights between perspectives. Each accumulator lane is
clipped to 0–127 before the output dot product. The positional score is the
Black output minus the White output, divided by 8 with truncation toward zero.
The search keeps the parent accumulator when making a move.

| Build setting | File | Format | Hidden units | Input rows | Bytes |
| --- | --- | --- | ---: | ---: | ---: |
| `KING_RELATIVE` (default) | `nnue-king-relative.bin` | `SF4NNUE2` | 64 | 9,858 | 631,048 |
| `V1` | `nnue.bin` | `SF4NNUE1` | 32 | 1,364 | 43,720 |

Set `SUNFISH_NNUE_MODEL` in Make or CMake to choose the model. The file starts
with the eight ASCII format bytes, followed by the hidden bias, the input
rows in order, and the output weights. Every value is a signed byte.

## King-relative features

Each perspective uses its own color as friendly. White's perspective rotates
the board and the king square by 180 degrees.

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

## Reproducing the bundled weights

The generator runs Sunfish4's material-only search at depth 2 after seeded
random openings. It records Black-relative search scores minus static
material scores. Both sets of weights use only positions from this generator
and are covered by [the MIT License](../../LICENSE.txt).

From the repository root, with CMake, a C++ compiler, Python and NumPy:

```sh
cmake -S src/usi -B out/build/nnue-data -DCMAKE_BUILD_TYPE=Release -DSUNFISH_USE_NNUE=OFF
cmake --build out/build/nnue-data --target sunfish_nnue_data
mkdir -p out/build/nnue
for seed in 4 5 6 7 8 9; do
  out/build/nnue-data/sunfish_nnue_data 80 "$seed" > "out/build/nnue/selfplay-$seed.tsv"
done
python tools/nnue/train.py --epochs 12 out/build/nnue/selfplay-{4,5,6,7,8,9}.tsv
python tools/nnue/train.py --model V1 out/build/nnue/selfplay-{4,5,6}.tsv
```

The trainer holds out entire games and exports the epoch with the lowest
quantized validation error. This measures agreement with the shallow search
scores. Playing strength needs a separate match.
