# Small NNUE

Sunfish4 adds the neural positional score to its existing material score.
The network has 32 clipped ReLU units per perspective and uses shared weights.
Its positional score is the Black output minus the White output, divided by 8.
A move updates both accumulators from the pieces and hand counts that changed.
The search keeps the parent accumulator so undoing a move requires no NNUE arithmetic.

## Reproducing the initial weights

The data generator runs Sunfish4's material-only search at depth 2 after a
seeded random opening and records Black-relative search scores minus static
material scores. The initial weights use only these generated positions.
The engine source and bundled weights are covered by [the MIT License](../../LICENSE.txt).

From the repository root, with CMake, a C++ compiler, Python and NumPy:

```sh
cmake -S src/usi -B out/build/nnue-data -DCMAKE_BUILD_TYPE=Release -DSUNFISH_USE_NNUE=OFF
cmake --build out/build/nnue-data --target sunfish_nnue_data
mkdir -p out/build/nnue
for seed in 4 5 6; do
  out/build/nnue-data/sunfish_nnue_data 80 "$seed" > "out/build/nnue/selfplay-$seed.tsv"
done
python tools/nnue/train.py out/build/nnue/selfplay-{4,5,6}.tsv
```

The trainer holds out entire games and exports the epoch with the lowest
quantized validation error. This measures agreement with the shallow search
scores. Playing strength needs a separate match against the existing engine.

## Weight file

The file starts with the eight ASCII bytes `SF4NNUE1`, followed by 32 signed
input biases, 1,364 rows of 32 signed input weights, and 32 signed output
weights. Each number is one byte. The file is 43,720 bytes.

Board rows are ordered by relative owner (friendly, enemy), raw Sunfish4
piece type, file distance from the center (0–4), and rank relative to the
perspective (1–9). The 14 remaining rows are ordered by relative owner and
raw hand piece type. Each active board row is added once, and each hand row
is multiplied by the count. Each accumulator lane is clipped to 0–127
before the output dot product. Division of the output difference truncates
toward zero.
