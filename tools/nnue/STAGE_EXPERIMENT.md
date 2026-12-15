# 手数帯別学習と序盤の多様性

[前回の比較](MIX_EXPERIMENT.md) で立てた仮説を、新しいテスト対局で検証しました。
学習時の探索値比率を手数帯別に変える実験と、自己対局の序盤の選び方を変える実験を分けました。
どちらも任意の設定です。既定値と同梱の重みは維持しています。

## 手数帯で探索値の比率を変える

前回と同じ学習用 95,998 局面、検証用 9,367 局面を使いました。別のシードで生成した
32,768 局面から、前回使った局面と重複を除外して 21,025 局面をテストに使いました。
内訳は 40 手目までが 3,331、41〜100 手目が 11,258、101 手目以降が 6,436 局面です。

教師は従来版の `eval.bin`、探索は深さ 3、1,500 ノードです。
左右反転 HalfKP 32 ユニットを CPU で 6 エポック、バッチサイズ 2,048 で学習しました。
学習時の探索値比率は手数帯順に 1.00、0.90、0.75 としました。比較対象は固定比率です。
検証・テストでは全条件で探索値比率 0.75、温度 600 を使いました。
表は各条件の検証損失が最小となった重みで計算したテストの交差エントロピーです。

| 学習シード | 探索値比率 | 全体 | 1〜40 手 | 41〜100 手 | 101 手以降 |
|---|---|---:|---:|---:|---:|
| 42 | 固定 0.75 | 0.541159 | 0.686051 | 0.560267 | 0.432746 |
| 42 | 固定 0.90 | 0.539803 | 0.684065 | 0.558790 | 0.431927 |
| 42 | 固定 1.00 | 0.540296 | 0.683797 | 0.559299 | 0.432786 |
| 42 | 手数帯別 | 0.539713 | 0.683572 | 0.558572 | 0.432268 |
| 43 | 固定 0.75 | 0.541338 | 0.685924 | 0.560526 | 0.432941 |
| 43 | 固定 0.90 | 0.540402 | 0.684279 | 0.559406 | 0.432695 |
| 43 | 手数帯別 | 0.540220 | 0.683744 | 0.559063 | 0.432977 |

2 シードの平均で、手数帯別の全体損失は固定 0.75 より 0.001282 低くなりました。
差の 95% 区間は −0.002243〜−0.000330 です。固定 0.90 との差は −0.000136
（−0.000740〜+0.000469）で、優劣を判断するには小さな差です。101 手目以降は
どちらのシードでも固定 0.90 の損失が手数帯別を下回りました。

## 到達回数の少ない序盤局面を優先する

生成シード 351 で各 131,072 局面を収録しました。両条件とも最初の 12 手で上位 4 候補、
評価値差 80 以内という制限を使います。一方は候補から一様に抽選し、もう一方は
`--balance-openings` で到達回数が最小の候補から抽選しました。

| 指標 | 一様抽選 | 到達回数を考慮 |
|---|---:|---:|
| 全体の異なる局面数 | 95,998 | 100,849 |
| 40 手目までの収録数 | 46,639 | 46,311 |
| 40 手目までの異なる局面数 | 20,943 | 25,037 |
| 40 手目までの重複率 | 55.10% | 45.94% |
| 13 手目の異なる局面数 / 収録数 | 643 / 1,166 | 993 / 1,158 |
| 13 手目の同一局面の最多出現回数 | 87 | 11 |
| 13 手目の評価値の絶対値の中央値 | 87.5 | 105 |

40 手目までの異なる局面数はその範囲内で重複を除いた値です。全手数で先に重複を除く
前回の集計と 1 局面の差があります。13 手目の多様性は増え、評価値の偏りもやや大きくなりました。

検証・テストとの重複を除外し、学習局面数を両方 95,998 に合わせました。
学習シード 42、手数帯別の混合比率を用いた比較です。

| 生成方式 | 全体 | 1〜40 手 | 41〜100 手 | 101 手以降 |
|---|---:|---:|---:|---:|
| 一様抽選 | 0.539713 | 0.683572 | 0.558572 | 0.432268 |
| 到達回数を考慮 | 0.537860 | 0.683536 | 0.557865 | 0.427472 |

全体の差は −0.001853（95% 区間 −0.004575〜+0.000841）、序盤の差は −0.000036
（−0.001666〜+0.001588）です。序盤の重複を減らせましたが、序盤の評価精度が
改善したかは判断できません。実戦の駒組みや勝率は未測定です。

区間は、テストの 281 局を単位に対応のあるブートストラップで別途推定しました。
各局面を最初に現れた対局に割り当てると 265 局にテスト局面が残りました。
シード間の比較では局面ごとに 2 シードの損失差を平均しました。NumPy の default_rng
（シード 42）で対局を 10,000 回復元抽出し、各回の損失差の合計を局面数で割った値の
2.5、97.5 パーセンタイルを使いました。学習用対局や初期重みのばらつきは含みません。

## 再現手順

[前回の手順](MIX_EXPERIMENT.md#再現手順) で作ったデータと重みを使います。
初めに [ビルド手順](SELFPLAY.md#小規模な動作確認) に従って教師生成ツールを更新してください。

```sh
old=out/nnue/mix
d=out/nnue/stage
mkdir -p "$d"
gen=out/build/teacher/sunfish_gensfen
"$gen" --weights eval.bin --threads 1 --depth 3 --nodes 1500 --random-plies 12 \
  --opening-candidates 4 --opening-margin 80 --seed 354 --positions 32768 --output "$d/fresh.psv"
python tools/nnue/prepare.py "$old/used.psv" "$old/independent.psv" \
  --holdout "$d/fresh.psv" --train "$d/previous.psv" --validation "$d/newtest.psv"

"$gen" --weights eval.bin --threads 1 --depth 3 --nodes 1500 --random-plies 12 \
  --opening-candidates 4 --opening-margin 80 --balance-openings \
  --seed 351 --positions 131072 --output "$d/balanced.psv"
python tools/nnue/stats.py --by-ply 40 "$old/learn.psv"
python tools/nnue/stats.py --by-ply 40 "$d/balanced.psv"

# 検証と新旧のテストに使った局面を先に登録し、重複を除いた候補を取り出す
python tools/nnue/prepare.py "$old/validation.psv" "$old/independent.psv" "$d/newtest.psv" \
  --holdout "$d/balanced.psv" --train "$d/blocked.psv" --validation "$d/pool.psv"
# シャッフル済みの候補から従来の学習ファイルと同じ局面数を取る
python - "$old/train.psv" "$d/pool.psv" "$d/baltrain.psv" <<'PY'
from pathlib import Path
import sys
original, pool, output = map(Path, sys.argv[1:])
size = original.stat().st_size
if pool.stat().st_size < size:
    raise SystemExit("Generate more positions for the balanced run")
with pool.open("rb") as src, output.open("xb") as dest:
    dest.write(src.read(size))
PY

train_stage_model() (
  data=$1
  seed=$2
  name=$3
  shift 3
  python tools/nnue/train.py --train "$data" --validation "$old/validation.psv" \
    --validation-mix 0.75 --epochs 6 --batch-size 2048 --device cpu \
    --seed "$seed" --output "$d/$name" "$@"
)
export OMP_NUM_THREADS=2
train_stage_model "$old/train.psv" 42 staged --stage-mix 1 0.9 0.75
train_stage_model "$d/baltrain.psv" 42 balanced --stage-mix 1 0.9 0.75
export OMP_NUM_THREADS=1
train_stage_model "$old/train.psv" 43 fixed75-43 --mix 0.75
train_stage_model "$old/train.psv" 43 fixed90-43 --mix 0.9
train_stage_model "$old/train.psv" 43 staged-43 --stage-mix 1 0.9 0.75
python tools/nnue/compare.py --test "$d/newtest.psv" --validation-mix 0.75 \
  "$old"/mix-*/best/nnue-mirrored-half-kp.bin "$d"/*/best/nnue-mirrored-half-kp.bin \
  > "$d/results.csv"
```
