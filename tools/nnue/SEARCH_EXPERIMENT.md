# 同じ探索量での従来版と NNUE 版の比較

[942 万局面版の評価値・探索効率・倍率比較](SEARCH_9420183.md) も参照してください。
従来版は Sunfish4 v0.1.3 の `eval.bin`、NNUE 版は [593,628 局面で学習した重み](models/selfplay-593628/nnue-mirrored-half-kp.bin)
を使いました。どちらも Linux x86-64、Release、探索 1 スレッドです。

## 先後入れ替え対局

1 手 10,000 ノードを上限とし、定跡・先読みなしで 40 局を行いました。
[開始局面](openings-20.sfen) は [自己対局データ](STAGE_EXPERIMENT.md#再現手順) の
`fresh.psv` に現れた最初の異なる 20 個の 13 手目の局面です。
各局面を先後入れ替えで使ったことを CSA 棋譜で確認しました。

| NNUE 版の手番 | 勝ち | 負け | 引き分け |
|---|---:|---:|---:|
| 先手 | 0 | 20 | 0 |
| 後手 | 1 | 19 | 0 |

この探索量では速度差の影響を抑えても大差が残りました。開始局面は従来版の自己対局由来で、
局面数も少なく、長い持ち時間や別の戦型での勝率は未確認です。500 ms 対局とは探索量も
開始条件も異なるので、勝率差から速度の寄与を Elo に換算することはできません。

## 同じ局面での探索

前回のテスト用 `newtest.psv` から 1〜40 手、41〜100 手、101 手以降を同数ずつ抽出しました。
各局面で置換表と履歴を消去し、単一 PV、深さ上限 63、置換表 8 MB で順番に実行しています。
時間上限は探索本体に適用し、USI の通信マージンはありません。詰みや時間管理で早く止まる場合があります。
NPS は総ノード数を合計経過秒数で割りました。深さは完了した反復の平均です。

| 上限 | 局面数 | 評価関数 | NPS | 平均ノード数 | 平均 ms | 平均深さ |
|---|---:|---|---:|---:|---:|---:|
| 500 ms | 60 | 従来版 | 291,503 | 135,939 | 466.3 | 9.97 |
| 500 ms | 60 | NNUE | 419,287 | 192,615 | 459.4 | 9.82 |
| 10,000 ノード | 384 | 従来版 | 293,046 | 9,940 | 33.9 | 5.98 |
| 10,000 ノード | 384 | NNUE | 447,315 | 9,890 | 22.1 | 5.35 |

500 ms 上限で NNUE の NPS は約 1.44 倍でした。ノード上限をそろえると NNUE の方が浅く、
序盤では 7.86 手に対して 6.86 手でした。最善手一致率は両者が通常の評価値を返した局面で
500 ms が 47.4%（57 局面）、10,000 ノードが 40.2%（376 局面）です。一致率は正解率を表しません。

384 局面の静的評価値（先手視点、エンジン内部単位）の標準偏差は従来版が 1,385、
NNUE が 1,170 でした。序盤ではそれぞれ 511、388 でした。分布の違いだけでは
適切な補正倍率は決められません。各局面から生成して着手できた計 33,668 手で、
駒割りと NNUE の両視点の累積値について、差分更新と全再計算の不一致は 0 件でした。
探索木の全経路を検査したものではありません。

次は同じ序盤局面の教師を深く再探索し、同じ学習条件で重みを作り直して対局で比較します。

## 再現方法

[ビルド手順](SELFPLAY.md#小規模な動作確認) に従い、従来版の USI もビルドします。
対局には外部ツールの cshogi 1.3.4 を使用しました。CPU 負荷による変動を抑えるため、
探索計測は対局終了後に実行してください。

```sh
cmake --build out/build/teacher --target sunfish_usi -j 2
d=out/nnue/diagnostics
mkdir -p "$d/legacy" "$d/nnue"
weights=tools/nnue/models/selfplay-593628/nnue-mirrored-half-kp.bin
cp out/build/teacher/sunfish_usi eval.bin "$d/legacy/"
cp out/build/nnue-half-kp/sunfish_usi "$weights" "$d/nnue/"
opts='UseBook:false,Threads:1,Snappy:false,MaxNodes:10000'
python -m cshogi.cli "$PWD/$d/legacy/sunfish_usi" "$PWD/$d/nnue/sunfish_usi" \
  --name1 Legacy --name2 NNUE --options1 "$opts" --options2 "$opts" \
  --games 40 --byoyomi 60000 --draw 256 --opening tools/nnue/openings-20.sfen \
  --opening-seed 42 --keep-process -c 2 --csa "$d/games"

python tools/nnue/benchmark.py out/nnue/stage/newtest.psv --nnue-weights "$weights" \
  --ms 500 --per-stage 20 > "$d/time.csv"
python tools/nnue/benchmark.py out/nnue/stage/newtest.psv --nnue-weights "$weights" \
  --nodes 10000 --per-stage 128 > "$d/nodes.csv"
```

USI の `MaxNodes` は既定の 0 で無制限、正の値で通常探索を 1 スレッドに固定します。
最初の反復を完了するため、指定ノード数を超える場合があります。時間制限も有効なので、
上の例では秒読みを十分長くしています。通常の時間制対局に戻すときは 0 に戻してください。
先読みと無限探索には適用しません。

修正前の両版で、残り時間 0、秒読み 500 ms、既定の `MarginMs=500` のときに
時間上限が 0 となり初手投了を再現しました。さらに短い秒読みでは符号なし減算が
オーバーフローしていました。現在は差し引くマージンを利用可能時間の半分以下に制限しています。
秒読み 500 ms で既定値を使うと上限 250 ms です。実際の対局では通信遅延に応じて
`MarginMs` を設定し、時間管理による早期終了を減らす場合は `Snappy=false` を指定してください。

個別の TSV は `sunfish_gensfen --probe FILE --depth 63 --nodes 0 --probe-ms 500 --check-updates`
で取得できます。`--nodes` 省略時は 10,000 ノードの上限も適用されます。
`static_black` は先手視点の静的評価値、`score` は手番視点の探索値です。
`checked` は探索前に差分検査した手の数で、検査を省略した場合は 0 です。
