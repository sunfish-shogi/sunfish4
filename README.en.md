Sunfish
=======

[![Test](https://github.com/sunfish-shogi/sunfish4/actions/workflows/test.yaml/badge.svg)](https://github.com/sunfish-shogi/sunfish4/actions/workflows/test.yaml)

Sunfish is computer Shogi(Jpanese Chess) program. This is 4th version of Sunfish.

Older Versions
--------------

- [Sunfish](https://github.com/sunfish-shogi/sunfish)
  + 2008 ~ 2012
  + Participated in [WCSC(World Computer Shogi Championship)2011](http://www2.computer-shogi.org/wcsc21/) and [WCSC2012](http://www2.computer-shogi.org/wcsc22/).
  + Rookie Award in WCSC2012
- [Sunfish2](https://github.com/sunfish-shogi/sunfish2)
  + 2012 ~ 2013
  + Participated in [WCSC2013](http://www2.computer-shogi.org/wcsc23/)
- [Sunfish3](https://github.com/sunfish-shogi/sunfish3)
  + 2014 ~ 2015
  + Participated in [WCSC2015](http://www2.computer-shogi.org/wcsc25/)

Releases
--------

https://github.com/sunfish-shogi/sunfish4/releases

Usage
-----

Download latest version from [Releases](https://github.com/sunfish-shogi/sunfish4/releases).

And register `sunfish_usi.exe` to GUI Shogi application (e.g. [Shogidokoro](http://shogidokoro.starfree.jp/), [Shogi GUI](http://shogigui.siganus.com/), [ShogiBrowserQ](https://www.sbrowser-q.com/)).

Build
-----

### Requirements

- CMake
- C++ Compiler(GCC4.9/Clang/MSVC2013)

### GNU Make

```
make TARGET
```

### Xcode

```
mkdir -p out/xcode_test
cd out/xcode_test
cmake -G Xcode ../../src/test
```

### Visual Studio

See [CMake projects in Visual Studio](https://docs.microsoft.com/en-us/cpp/build/cmake-projects-in-visual-studio?view=msvc-170) and setup CMake into Visual Studio, and open a folder containing CMakeSettings.txt.
For example, if you want to build USI, open `src/usi` .

Build Targets
-------------

### CSA Client

This is a client program of CSA network protocol.
See ["CSA network Protocol"](http://www2.computer-shogi.org/protocol/).

```
make csa
vi config/csa.ini
./sunfish_csa
```

### USI Engine

USI(Universal Shogi Interface) is a protocol used for communication between Shogi engine and GUI application.
See ["About USI Protocol"](http://www.geocities.jp/shogidokoro/usi.html).

Build `src/usi`.
If you use `make`, execute with `usi` target as follows:

```
make usi

# debugging mode
#make usi-debug
```

Register `sunfish_usi.exe` or `sunfish_usi` into the GUI application.

### NNUE Evaluation

Select the evaluator and its weights at build time. The default is the
64-unit king-relative NNUE. The engine loads the selected weights from its
working directory.

| Build | Weights |
| --- | --- |
| `make usi` | Bundled 64-unit `nnue-king-relative.bin` |
| `make usi SUNFISH_NNUE_MODEL=KING_RELATIVE_128` | Bundled 128-unit `nnue-king-relative-128.bin` |
| `make usi SUNFISH_NNUE_MODEL=MIRRORED_PIECE_SQUARE` | Bundled 32-unit piece-square `nnue-mirrored-piece-square.bin` |
| `make usi SUNFISH_NNUE_MODEL=MIRRORED_HALF_KP` | Bundled 32-unit mirrored HalfKP `nnue-mirrored-half-kp.bin` |
| `make usi SUNFISH_USE_NNUE=OFF` | Separately supplied legacy `eval.bin` |

Use the same selection with `-DSUNFISH_NNUE_MODEL=...` or
`-DSUNFISH_USE_NNUE=OFF` for direct CMake builds. See [`tools/nnue/README.md`](tools/nnue/README.md)
for training instructions and weight formats.

### Unit Tests

```
make test
```

### ShogiHome WebAssembly Engine

Build the [ShogiHome wasm engine ABI](specs/shogihome/wasm-engine-abi.md)
target in Docker with `emscripten/emsdk:6.0.6`.

```sh
make wasm
```

The package in `out/wasm/sunfish4/` includes `sunfish4.js`, `sunfish4.wasm`,
`engine.json`, and the selected NNUE weights. Place its contents together with
a separately supplied `book.bin` in ShogiHome's `public/engines/sunfish4/`.
WASM builds use the same settings as USI. To package mirrored HalfKP, run
`make wasm SUNFISH_NNUE_MODEL=MIRRORED_HALF_KP`.
For a legacy build created with `make wasm SUNFISH_USE_NNUE=OFF`, also supply
`eval.bin`. The wasm build requires a cross-origin-isolated ShogiHome environment and
supports the `Threads` option from 1 through 4.

### Experiments

```
make expt
./sunfish_expt --help
```

### Profiling

```
make prof
```

### Benchmark Tests

```
make bm
./sunfish_bm
```

### Machine Learning

```
make ln
vi config/batch_learn.ini
./sunfish_ln
```

### Development Tool

```
make dev
./sunfish_dev --help
```

License
-------

MIT License
