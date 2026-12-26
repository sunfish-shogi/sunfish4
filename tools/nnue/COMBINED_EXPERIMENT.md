# 5 手間隔の分岐で 1,000 万局面を追加した結果

[前回の 3,914,849 局面版](VOLUME_EXPERIMENT.md) を基準に、
[5 手間隔の分岐](DIVERSITY_EXPERIMENT.md) を使った自己対局から 1,000 万局面を追加しました。
収録数は前回分と合わせて 2,000 万局面です。

## 生成と統合

教師は従来版の `eval.bin` です。深さ 3、1,500 ノードを上限に、最初の 12 手と
17・22・27・32・37 手目で上位 4 候補から評価値差 80 以内の手を選びました。
到達回数の少ない局面を優先し、同数なら一様に選びます。その他の手は最善手を指します。
収録する指し手と評価値は常に探索上の最善手のものです。生成は 2 ワーカー、シード 365 で、
約 3 時間、平均毎秒 928 局面でした。並行実行のため同じシードでも結果に差が出ます。

既存の学習ファイルを先に読み、同じ局面では最初のラベルを残しました。
検証 9,367 局面、旧テスト 10,535 局面、テスト 21,025 局面を学習対象から除外しました。

追加の 1,000 万局面には初期局面が 88,474 回出現しました。最後の対局は収録上限で途中までに
なる可能性があります。異なる局面は 5,742,480 件で、既存の学習用と重なる 230,143 件、
評価用と重なる 7,003 件を除いた 5,505,334 件が新たに学習に使えました。
32 バイトの局面表現を使って集合を別途作成し、統合結果に欠落・重複・評価用局面の混入が
ないことを確認しました。追加分では対局内の手数の連続性と手番ごとの勝敗の反転も検査しました。

| 学習データ | 全体 | 1〜40 手 | 41〜100 手 | 101 手以降 |
|---|---:|---:|---:|---:|
| 前回 | 3,914,849 | 368,372 | 2,092,600 | 1,453,877 |
| 新規分 | 5,505,334 | 617,779 | 3,219,882 | 1,667,673 |
| 統合後 | 9,420,183 | 986,151 | 5,312,482 | 3,121,550 |

全体は 2.41 倍、序盤は 2.68 倍になりました。今回は学習量と自己対局の分岐方法が
同時に変わっているので、個々の効果をこの比較だけで切り分けることはできません。

## 学習と評価

左右反転 HalfKP 32 ユニットをシード 42 で初期化し、既存の重みを読み込まずに学習しました。
前回と同じく 6 エポック、バッチサイズ 2,048、Adam、学習率 0.001 → 0.00001、温度 600、
探索値の比率は 1〜40 手で 1.00、41〜100 手で 0.90、101 手以降で 0.75 です。
検証 loss が最小のエポックを選びました。検証・テストの loss は教師の探索値から求めた勝率 75% と
対局結果 25% を混合した目標に対する交差エントロピーです。

| モデル | 採用 epoch | 検証 loss | テスト loss | テスト RMSE |
|---|---:|---:|---:|---:|
| [前回版](models/selfplay-3914849/nnue-mirrored-half-kp.bin) | 6 | 0.527908 | 0.515181 | 631.6 |
| [統合版](models/selfplay-9420183/nnue-mirrored-half-kp.bin) | 5 | 0.524774 | 0.511949 | 626.3 |

統合版の SHA-256 は `e5e35735a9c26c4705ea40e35468440e577bd1a5e3744fe4de0faeffd467afac` です。
既定の左右反転 HalfKP 32 ユニット版で、選んだ重みを USI の作業ディレクトリに
`nnue-mirrored-half-kp.bin` として配置します。リポジトリ直下の同名ファイルは変更していません。

| 手数 | 局面数 | 前回 loss | 統合 loss | 前回 RMSE | 統合 RMSE |
|---|---:|---:|---:|---:|---:|
| 1〜40 | 3,331 | 0.672362 | 0.670807 | 214.2 | 200.6 |
| 41〜100 | 11,258 | 0.532948 | 0.530591 | 549.8 | 543.9 |
| 101 以降 | 6,436 | 0.402753 | 0.397123 | 866.5 | 862.0 |

テスト元の 281 局を単位に、同じ対局を両モデルで対応させて 10,000 回復元抽出しました
（シード 42）。全体 loss 差（統合版 − 前回版）は −0.003232、95% 区間は
[−0.004965, −0.001606] でした。学習シードは 1 つで、この区間には再学習によるばらつきを含みません。
[深さ 7・16,000 ノード上限で再探索した教師](TEACHER_EXPERIMENT.md) で
同じ局面を評価しても、全体 loss は 0.512526 から 0.508905、序盤 RMSE は 254.5 から 241.3 に下がりました。

## 直接対局

[開始局面 50 件](openings-50.sfen) は従来の 20 件に、テスト用 21,025 局面から
重複しない 13 手目の局面をファイル順に 30 件加えたものです。各開始局面から先後を入れ替え、
各組 100 局を指しました。1 手 10,000 ノード、各 1 スレッド、定跡・先読みなし、256 手上限です。

cshogi 1.3.4 の対局結果と全 300 局の CSA を照合し、指定した 50 局面で
各組み合わせが先後両方で 1 回ずつ指したことと終局結果を確認しました。
表は左側の成績で、引き分けは 0.5 点です。

| 左 | 右 | 勝 | 敗 | 分 | 得点率 | 95% 区間 |
|---|---|---:|---:|---:|---:|---:|
| 統合版 | 前回版 | 67 | 29 | 4 | 69.0% | 60.0〜77.5% |
| 統合版 | 従来版 eval.bin | 27 | 72 | 1 | 27.5% | 19.5〜35.5% |
| 前回版 | 従来版 eval.bin | 13 | 87 | 0 | 13.0% | 7.0〜20.0% |

先後 2 局を 1 組として、開始局面単位で 10,000 回復元抽出しました（シード 42）。
従来版に対する得点率の差を同じ開始局面で対応させると +14.5 ポイント、
95% 区間は +3.5〜+25.5 ポイントです。

今回の固定ノード条件では統合版が前回版に勝ち越し、従来版との差も縮まりました。
今後の NNUE 比較には統合版を推奨します。従来版には依然負け越しており、初手からの駒組みと
1 手 0.5 秒での対局成績はこの実験では確認していません。

## 再現手順

`OLD` は前回の学習用 3,914,849 局面、`VALID`、`OLD_TEST`、`TEST` は
[学習量の比較](VOLUME_EXPERIMENT.md) と同じ評価用 PSV のパスです。
`DEEP` には [再探索したテスト用 PSV](TEACHER_EXPERIMENT.md) のパスを指定します。
従来版を `out/build/teacher`、既定の NNUE 版を `out/build/nnue-half-kp` にビルドします。

```bash
set -e
d=out/nnue/combined
mkdir -p "$d"
psv=out/build/nnue-half-kp/sunfish_psv
m=nnue-mirrored-half-kp.bin
out/build/teacher/sunfish_gensfen --weights eval.bin --depth 3 --nodes 1500 \
  --threads 2 --seed 365 --positions 10000000 --random-plies 12 \
  --opening-candidates 4 --opening-margin 80 --balance-openings \
  --branch-interval 5 --branch-until 40 --output "$d/extra.psv"
python tools/nnue/prepare.py "$OLD" "$d/extra.psv" --cache-mib 1024 \
  --exclude "$VALID" --exclude "$OLD_TEST" --exclude "$TEST" --train "$d/train.psv"
python tools/nnue/train.py --train "$d/train.psv" --validation "$VALID" \
  --stage-mix 1 .9 .75 --validation-mix .75 --epochs 6 --batch-size 2048 \
  --seed 42 --lr .001 --final-lr .00001 --device cpu --data-tool "$psv" \
  --output "$d/combined"
base=tools/nnue/models/selfplay-3914849/$m
for test in "$TEST" "$DEEP"; do
  python tools/nnue/compare.py --data-tool "$psv" --test "$test" "$base" "$d/combined/best/$m"
done
mkdir -p "$d/base" "$d/legacy"
cp out/build/nnue-half-kp/sunfish_usi "$base" "$d/base/"
cp out/build/teacher/sunfish_usi eval.bin "$d/legacy/"
mkdir -p "$d/selected"
cp out/build/nnue-half-kp/sunfish_usi "$d/combined/best/$m" "$d/selected/"
opts='UseBook:false,Threads:1,Snappy:false,MaxNodes:10000'
for pair in selected-base selected-legacy base-legacy; do
  a=${pair%-*}
  b=${pair#*-}
  python -m cshogi.cli "$PWD/$d/$a/sunfish_usi" "$PWD/$d/$b/sunfish_usi" \
    --name1 "M$a" --name2 "M$b" --options1 "$opts" --options2 "$opts" \
    --games 100 --byoyomi 60000 --opening tools/nnue/openings-50.sfen --opening-seed 42 \
    --draw 256 --keep-process -c 2 --csa "$d/games-$pair"
done
```
