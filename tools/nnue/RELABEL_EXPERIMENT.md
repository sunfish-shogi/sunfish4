# 序盤の教師だけを深く再探索する実験

[前回の学習](SCALE_EXPERIMENT.md) で使用した 593,628 局面のうち、1〜40 手目の
103,537 局面を従来版の `eval.bin` で再探索しました。学習済みモデルは次の 2 つです。

- [前回版](models/selfplay-593628/nnue-mirrored-half-kp.bin) は自己対局中の深さ 3、1,500 ノードの教師で学習しました。
- [再探索版](models/relabel-593628/nnue-mirrored-half-kp.bin) は序盤の教師を深さ 7、10,000 ノードで更新して学習しました。
  SHA-256 は `45376f3a4855e334a488d421eb1485aece9c142ac188b184e07943af4d1bc764` です。

両方とも左右反転 HalfKP 32 ユニット、シード 42、バッチサイズ 2,048、6 エポック、
学習率 0.001 → 0.00001、温度 600、探索値比率 1.00 / 0.90 / 0.75 です。
それぞれ同じ初期値から学習し、元の検証用 9,367 局面で損失が最小だった第 3 エポックを採用しました。
検証損失は前回版が 0.535881、再探索版が 0.535771 でした。

## 教師データの変化

| 対象 | 序盤の局面数 | 深さ 7 到達 | 更新数 | 最善手の変更数 | 評価値の平均絶対変化 |
|---|---:|---:|---:|---:|---:|
| 学習 | 103,537 | 85,963 | 103,531 | 41,823 | 79.40 |
| テスト | 3,331 | 2,798 | 3,331 | 1,368 | 77.53 |

指定した深さに届かなかった局面でも、最後に完了した反復の結果を使いました。
通常の探索値を返さなかった 6 局面はそのまま残しました。すべての局面、手数、勝敗、並び順と
41 手目以降の全バイトの一致を確認しました。最善手は記録用です。学習では探索値と勝敗を使います。

元の自己対局では序盤 12 手が MultiPV で、過去の探索や棋譜履歴を利用しています。
再探索は履歴なしの単一 PV です。差には探索の深さ以外の条件も影響しています。
2 CPU の環境で、学習用の再探索は約 25 分 38 秒、学習は約 4 分 28 秒かかりました。

## 同じ 21,025 局面でのテスト

従来のテストと、序盤の教師を更新したテストの両方で比較しました。
評価には探索値比率 0.75、温度 600 の交差エントロピーを使用しました。
教師を変えると目標自体が変わるため、同じ行で両モデルを比較してください。

| テストの教師 | 範囲 | 前回版の損失 | 再探索版の損失 | 損失差の 95% 区間 | 前回版 RMSE | 再探索版 RMSE |
|---|---|---:|---:|---:|---:|---:|
| 元の教師 | 全体 | 0.520413 | 0.520350 | −0.000285〜+0.000153 | 635.4 | 634.6 |
| 元の教師 | 1〜40 手 | 0.673507 | 0.673982 | −0.000167〜+0.001168 | 228.1 | 229.6 |
| 序盤を再探索 | 全体 | 0.520192 | 0.520088 | −0.000324〜+0.000111 | 637.2 | 636.3 |
| 序盤を再探索 | 1〜40 手 | 0.672118 | 0.672330 | −0.000389〜+0.000851 | 258.1 | 257.1 |

損失差は再探索版から前回版を引いた値です。前回と同じ 281 局を単位に対応のある
ブートストラップで 10,000 回再抽出しました。いずれの区間も 0 を含んでいます。
再探索した教師に対する序盤 RMSE はわずかに下がりましたが、序盤の損失改善は確認できませんでした。

## 直接対局

[探索比較](SEARCH_EXPERIMENT.md) と同じ 20 開始局面から先後を入れ替え、
各手 10,000 ノード、1 スレッド、定跡・先読みなし、256 手上限で対局しました。
CSA 棋譜で各開始局面を両方の手番で使用したことを確認しました。

| 相手 | 再探索版の勝ち | 負け | 引き分け |
|---|---:|---:|---:|
| 前回版 NNUE | 18 | 18 | 4 |
| 従来版 eval.bin | 0 | 40 | 0 |

前回版との直接対局では優劣がつきませんでした。従来版との対局も大差が残りました。
前回版が従来版に 1 勝したこととの差は 1 局で、弱くなったと判断するには不十分です。
開始局面は従来版の自己対局に由来し、学習シードは 1 つです。
この結果だけで他の戦型や長い持ち時間での棋力は判断できません。

今回は実験用の重みを別途保存し、既定の重みと教師生成条件は変更していません。
次の比較では、序盤以外を含めた学習局面数を増やし、同じ評価条件で学習曲線と対局結果を確認します。

## 再現手順

[ビルド手順](SELFPLAY.md#小規模な動作確認) に従い、教師生成ツールを再ビルドしてください。
[100 万局面の実験](SCALE_EXPERIMENT.md#再現手順) で用意したデータを使用します。
自己対局を作り直す場合、並列生成によって同じシードでもデータは変わることがあります。

```sh
d=out/nnue/relabel
mkdir -p "$d"
python tools/nnue/relabel.py out/nnue/scale/train.psv --workers 2 --output "$d/train.psv"
python tools/nnue/relabel.py out/nnue/stage/newtest.psv --workers 2 --output "$d/deeptest.psv"
export OMP_NUM_THREADS=2
python tools/nnue/train.py --train "$d/train.psv" --validation out/nnue/mix/validation.psv \
  --stage-mix 1 .9 .75 --validation-mix .75 --validation-temperature 600 \
  --epochs 6 --batch-size 2048 --seed 42 --device cpu --feature-cache "$d/cache" --output "$d/model"
b=nnue-mirrored-half-kp.bin
for test in out/nnue/stage/newtest.psv "$d/deeptest.psv"; do
  python tools/nnue/compare.py --test "$test" tools/nnue/models/selfplay-593628/"$b" \
    "$d/model/best/$b" > "$d/$(basename "$test").csv"
done
```

[前回の探索比較](SEARCH_EXPERIMENT.md#再現方法) と同じ USI 実行ファイルと cshogi 1.3.4 を使います。

```sh
mkdir -p "$d/new" "$d/prior" "$d/legacy"
cp out/build/nnue-half-kp/sunfish_usi "$d/model/best/$b" "$d/new/"
cp out/build/nnue-half-kp/sunfish_usi tools/nnue/models/selfplay-593628/"$b" "$d/prior/"
cp out/build/teacher/sunfish_usi eval.bin "$d/legacy/"
opts='UseBook:false,Threads:1,Snappy:false,MaxNodes:10000'
for opp in prior legacy; do
  python -m cshogi.cli "$PWD/$d/$opp/sunfish_usi" "$PWD/$d/new/sunfish_usi" \
    --options1 "$opts" --options2 "$opts" --name1 "$opp" --name2 Relabeled \
    --games 40 --byoyomi 60000 --opening tools/nnue/openings-20.sfen --opening-seed 42 \
    --draw 256 --keep-process -c 2 --csa "$d/games-$opp"
done
```
