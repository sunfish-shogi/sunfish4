Sunfish
=======

[![Test](https://github.com/sunfish-shogi/sunfish4/actions/workflows/test.yaml/badge.svg)](https://github.com/sunfish-shogi/sunfish4/actions/workflows/test.yaml)

[English](README.en.md)

Sunfish は将棋の対局プログラムで、 Sunfish4 はその 4 作目です。

過去のバージョン
----------------

- [Sunfish](https://github.com/sunfish-shogi/sunfish)
  + 2008 ~ 2012
  + [WCSC(World Computer Shogi Championship)2011](http://www2.computer-shogi.org/wcsc21/) 及び [WCSC2012](http://www2.computer-shogi.org/wcsc22/) へ出場しました。
  + WCSC2012 新人賞
- [Sunfish2](https://github.com/sunfish-shogi/sunfish2)
  + 2012 ~ 2013
  + [WCSC2013](http://www2.computer-shogi.org/wcsc23/) へ出場しました。
- [Sunfish3](https://github.com/sunfish-shogi/sunfish3)
  + 2014 ~ 2015
  + [WCSC2015](http://www2.computer-shogi.org/wcsc25/) へ出場しました。

リリース一覧
------------

https://github.com/sunfish-shogi/sunfish4/releases

使い方
------

[Releases](https://github.com/sunfish-shogi/sunfish4/releases) から最新版 (Latest release と書かれたバージョン) の `sunfish4_v～_win64.zip` をダウンロードして下さい。

ファイルを解凍後、 `sunfish_usi.exe` を USI 対応アプリ ([Shogidokoro](http://shogidokoro.starfree.jp/), [Shogi GUI](http://shogigui.siganus.com/), [ShogiBrowserQ](https://www.sbrowser-q.com/) など) に登録してください。

ビルド方法 (開発者向け)
-----------------------

### 必要なもの

- CMake
- C++ Compiler(GCC4.9/Clang/MSVC2013)

### GNU Make の場合

```
# TARGET には "usi", "csa", "test" などを指定する。
make TARGET
```

### Xcode の場合

```
# "test" の部分は "usi", "csa" などに適宜置き換える。
mkdir -p out/xcode_test       # Xcode プロジェクトのディレクトリを作成
cd out/xcode_test
cmake -G Xcode ../../src/test # CMake を実行
```

### Visual Studio の場合

[Visual Studio の CMake プロジェクト](https://docs.microsoft.com/ja-jp/cpp/build/cmake-projects-in-visual-studio) を参考にして CMake をセットアップし、 CMakeSettings.txt があるフォルダを選択してください。
例えば USI のビルドをする場合は `src/usi` を開きます。

Makefile の Build Targets (開発者向け)
--------------------------------------

### CSA クライアント

CSA プロトコルで通信するアプリケーションをビルドします。
["CSA network Protocol"](http://www2.computer-shogi.org/protocol/) を参照。

```
make csa          # ビルド
vi config/csa.ini # 設定ファイルを記述
./sunfish_csa     # 実行
```

### USI エンジン

USI(Universal Shogi Interface) は将棋の思考エンジンと GUI アプリケーションが通信に関する規格です。
["About USI Protocol"](http://www.geocities.jp/shogidokoro/usi.html) を参照。

`src/usi` をビルドします。
例えば make コマンドを使う場合は次のようにします。

```
make usi

# デバッグモードの場合
#make usi-debug
```

`sunfish_usi.exe` または `sunfish_usi` を GUI アプリケーションに登録します。

### NNUE 評価

評価器と重みはビルド時に選びます。既定は、自玉からの相対位置を使う片視点64ユニットの
NNUE 版です。エンジンは選んだモデルの重みを作業ディレクトリから読み込みます。

| ビルド | 重み |
| --- | --- |
| `make usi` | 同梱の64ユニット版 `nnue-king-relative.bin` |
| `make usi SUNFISH_NNUE_MODEL=KING_RELATIVE_128` | 同梱の128ユニット版 `nnue-king-relative-128.bin` |
| `make usi SUNFISH_NNUE_MODEL=MIRRORED_PIECE_SQUARE` | 同梱の駒・升の32ユニット版 `nnue-mirrored-piece-square.bin` |
| `make usi SUNFISH_NNUE_MODEL=MIRRORED_HALF_KP` | 同梱の左右反転 HalfKP・32ユニット版 `nnue-mirrored-half-kp.bin` |
| `make usi SUNFISH_USE_NNUE=OFF` | 別途用意した従来版の `eval.bin` |

CMake を直接使う場合は、同じ設定を `-DSUNFISH_NNUE_MODEL=...` または
`-DSUNFISH_USE_NNUE=OFF` で指定できます。
学習方法とファイル形式は [`tools/nnue/README.md`](tools/nnue/README.md) を参照してください。

### ユニットテスト

```
make test
```

### ShogiHome WebAssembly エンジン

[ShogiHome wasm engine ABI](specs/shogihome/wasm-engine-abi.md) に対応した
WASM 版を Docker 上の `emscripten/emsdk:6.0.6` でビルドします。

```sh
make wasm
```

`sunfish4.js`、`sunfish4.wasm`、`engine.json` と、選択した NNUE の重みは
`out/wasm/sunfish4/` に生成されます。このディレクトリの内容と、別途用意した
`book.bin` を ShogiHome の `public/engines/sunfish4/` に配置してください。
モデルの選択には USI と同じビルド設定が使えます。例えば、左右反転 HalfKP 版は
`make wasm SUNFISH_NNUE_MODEL=MIRRORED_HALF_KP` でビルドできます。
`make wasm SUNFISH_USE_NNUE=OFF` で従来版をビルドした場合は、
`eval.bin` も別途配置してください。
wasm 版は pthread を使用するため、ShogiHome を cross-origin isolated な環境で
実行する必要があります。`Threads` は 1～4 の範囲で指定できます。

### 実験

```
make expt
./sunfish_expt --help
```

### プロファイリング

```
make prof
```

### ベンチマーク

```
make bm
./sunfish_bm
```

### 機械学習

```
make ln
vi config/batch_learn.ini
./sunfish_ln
```

### 開発ツール

```
make dev
./sunfish_dev --help
```

ライセンス
----------

MIT License
