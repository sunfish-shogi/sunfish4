# 自己対局から左右反転 HalfKP を学習する

従来版の `eval.bin` または学習済みの NNUE を使って自己対局を行い、
探索値と対局結果から左右反転 HalfKP を学習します。既定は 32 ユニットです。
既存の棋譜から指し手の優劣を学習する場合は [learn.py の手順](README.md#learning-from-recorded-moves) を参照してください。

## 小規模な動作確認

リポジトリのルートから実行します。Python 3.10 以降、NumPy、PyTorch 2.2 以降、
CMake と C++ のビルド環境を用意してください。PyTorch は利用するデバイスに合うものを選びます。
下の例は別途用意した従来版の `eval.bin` をルートに置いた場合です。

```sh
cmake -S src/usi -B out/build/teacher -DCMAKE_BUILD_TYPE=Release -DSUNFISH_USE_NNUE=OFF
cmake --build out/build/teacher --target sunfish_gensfen -j 2

cmake -S src/usi -B out/build/nnue-half-kp -DCMAKE_BUILD_TYPE=Release \
  -DSUNFISH_USE_NNUE=ON -DSUNFISH_NNUE_MODEL=MIRRORED_HALF_KP
cmake --build out/build/nnue-half-kp --target sunfish_psv sunfish_gensfen sunfish_usi -j 2

mkdir -p out/nnue
out/build/teacher/sunfish_gensfen --weights eval.bin \
  --positions 4096 --depth 2 --nodes 500 --threads 2 --output out/nnue/raw.psv

python tools/nnue/prepare.py out/nnue/raw.psv \
  --train out/nnue/train.psv --validation out/nnue/validation.psv

python tools/nnue/train.py \
  --train out/nnue/train.psv --validation out/nnue/validation.psv \
  --epochs 3 --batch-size 256 --device auto --output out/nnue/run
```

各エポック終了時に `out/nnue/run/nnue-mirrored-half-kp.bin` を更新します。
USI エンジンは**作業ディレクトリ**の重みを読みます。上の例では次のように起動できます。

```sh
(cd out/nnue/run && ../../build/nnue-half-kp/sunfish_usi)
```

## 隠れ層の幅を選ぶ

エンジンの構成はビルド時に決まります。学習時には同じ名前を `--model` で指定します。

| ユニット数 | CMake の `SUNFISH_NNUE_MODEL` と学習の `--model` | 重み |
|---:|---|---|
| 32（既定） | `MIRRORED_HALF_KP` | `nnue-mirrored-half-kp.bin` |
| 64 | `MIRRORED_HALF_KP_64` | `nnue-mirrored-half-kp-64.bin` |
| 128 | `MIRRORED_HALF_KP_128` | `nnue-mirrored-half-kp-128.bin` |

```sh
cmake -S src/usi -B out/build/half-kp-64 -DCMAKE_BUILD_TYPE=Release \
  -DSUNFISH_NNUE_MODEL=MIRRORED_HALF_KP_64
cmake --build out/build/half-kp-64 --target sunfish_usi sunfish_psv sunfish_gensfen -j 2
python tools/nnue/train.py --model MIRRORED_HALF_KP_64 \
  --data-tool out/build/half-kp-64/sunfish_psv --train out/nnue/train.psv \
  --validation out/nnue/validation.psv --output out/nnue/run64
```

入力の並びは共通なので、学習時の特徴量変換は 32 ユニット版の `sunfish_psv` でも実行できます。
同一入力と同一変換ツールを使えば `--feature-cache` を再利用できます。
エンジンと `sunfish_psv evaluate` はビルド時に指定した幅の重みだけを読み込みます。
`--init` には同じ幅の重みが必要です。`--resume` は保存時の幅を復元します。
旧形式のチェックポイントは 32 ユニットとして扱います。
`compare.py` はヘッダーから幅を判定するため、一度に複数の幅を比較できます。

## 教師生成

教師をビルド時に選びます。`eval.bin` がない場合や次世代の教師を生成する場合は
NNUE 版の `out/build/nnue-half-kp/sunfish_gensfen` に
`--weights nnue-mirrored-half-kp.bin` など対応する重みを渡します。
同梱の初期重みは小規模な動作確認用です。

大きめの実行例を示します。棋力や最適な探索量は別途検証が必要です。

```sh
out/build/teacher/sunfish_gensfen --weights eval.bin \
  --positions 10000000 --depth 10 --nodes 10000 --threads 8 \
  --output out/nnue/raw-10m.psv
```

- 既定では平手初期局面から 12 手をランダムに指し、その後の局面を収録します。
  `--starts FILE` で 1 行 1 局面の SFEN を指定すると、対局ごとに開始局面を抽選します。
  用意した開始局面からすぐに探索する場合は `--random-plies 0` を指定します。
  平手の全 40 駒が必要です。手合割の変更や局面に至るまでの履歴には対応していません。
- `--seed N` で開始局面の選択、ランダム手、探索のルート指し手の並びを固定できます。
  再現性を確認する場合は同じ実行ファイル・重み・設定で `--threads 1` を使って新規生成してください。
  並列生成では終局順が変わります。再開時は収録済みの局面数も乱数の初期化に使います。
- 各ワーカーが評価関数と置換表を個別に持ち、1 スレッドで 1 局ずつ探索します。
  `--nodes` は静止探索を含めた 1 手あたりの目安で、0 は無制限です。
  最初の反復は必ず完了し、途中で打ち切った場合は直前に完了した反復の結果を使います。
- `--quiet` は静止探索の読み筋の末端を収録します。局面が変わった場合はそこで改めて探索します。
  この追加探索にも同じ探索量を割り当てます。勝敗は元の自己対局のものです。
- 詰み相当の探索値、合法手なし、入玉宣言、千日手と連続王手の千日手を判定します。
  `--max-plies` の既定は開始局面から 320 手で、未決着なら引き分けです。
- 終局後に勝敗を付け、指定局面数まで書き込みます。中断時は未完の対局を破棄します。
  同じ生成コマンドに `--resume` を追加すると既存ファイルを検査して不足分を追記します。
  `--positions` は再開後の総数です。乱数や対局途中の状態は復元しません。
  進捗の `positions/s` は今回の起動後に追加した局面数を経過秒数で割った値です。
  教師や生成条件が変わった場合は別ファイルに出力してください。

### 同じ局面で探索量を比較する

従来版と NNUE 版の速度・到達深さ・差分更新・対局結果は [探索性能の比較](SEARCH_EXPERIMENT.md) を参照してください。

重複を除いた PSV から 1〜40 手、41〜100 手、101 手以降を同数抽出します。
入力ファイルを先頭に指定してください。各手数帯に指定した数の局面が必要です。

```sh
python tools/nnue/depth.py out/nnue/validation.psv \
  --data-tool out/build/teacher/sunfish_gensfen --weights eval.bin \
  --per-stage 128 --seed 42 --depths 3 5 7 --nodes 1500 10000 40000 0 \
  > out/nnue/depth.csv
```

`--nodes 0` はノード数の制限なしです。最も深い設定では必ず制限なしの探索も行うので、
初めは `--per-stage 8 --depths 3 5` などで時間を確認してください。
`reached / positions` が指定深さに到達した割合です。途中で詰みを発見した場合も分母に含めます。
`mean_depth` は完了した反復の深さ、ノード数と時間は中断した反復を含む探索全体の平均です。
`mean_cpu_ms` は CPU 時間、`mean_wall_ms` は経過時間で、ファイル読み込みと探索前のテーブル初期化は含みません。

最深の制限なし探索を比較基準にします。基準が指定深さに達し、全条件で詰み・終局・入玉宣言を
除いた共通の局面数が `paired` です。この集合で最善手一致率 `move_agreement`、評価値の
絶対差の平均 `score_mae` と 90 パーセンタイル `score_p90` を求めます。基準の正しさは未検証です。

個々の探索は `sunfish_gensfen --probe FILE --weights eval.bin --depth 5 --nodes 10000` で
TSV に出力できます。局面ごとに置換表と履歴をクリアし、1 スレッドで棋譜履歴なしの単一 PV を
探索します。自己対局中の MultiPV や過去の探索を引き継ぐ場合とは結果が変わり得ます。

### 既存の PSV の一部を再探索する

[序盤を深さ 7 で再探索した実験](RELABEL_EXPERIMENT.md) に学習・対局の手順と結果をまとめました。

[全手数帯の再探索実験](TEACHER_EXPERIMENT.md) に、同じ局面を異なる探索条件で再評価する手順があります。
`python tools/nnue/compare_labels.py first.psv second.psv` で局面・手数・勝敗・パディングの一致を確認し、
手数帯ごとの最善手と評価値の変更件数、評価値の平均絶対変化を CSV で出力できます。

`relabel.py` は手数範囲を指定して、局面ごとに探索値と最善手を更新します。
元の局面、手数、対局結果、並び順、範囲外のレコードは維持します。
Python 3.10 以降と NumPy を使用します。先に `sunfish_gensfen` を再ビルドしてください。
`--probe` 出力の `move16` 列に PSV と同じ形式の指し手が必要です。

```sh
python tools/nnue/relabel.py out/nnue/train.psv --output out/nnue/deeper.psv \
  --data-tool out/build/teacher/sunfish_gensfen --weights eval.bin \
  --min-ply 1 --max-ply 40 --depth 7 --nodes 10000 --workers 2 --seed 42
```

- `--search-seconds 1200` を指定すると全手数帯を対象に、入力の先頭から探索 CPU 時間の合計が
  1,200 秒以内の局面だけを出力します。入力順が偏らないよう、事前に学習用局面をシャッフルしてください。
  このモードは 1 ワーカー専用です。手数範囲は省略するか `--min-ply 0 --max-ply 65535` とします。
  予算超過を検出した局面とそれ以降は出力しません。予算到達前に入力を使い切ると
  `input exhausted` と表示します。CPU 時間は各局面の `--probe` の `cpu_ms` を合算します。
  準備・入出力や、超過判定のための探索・パイプの先読みは含まないため、実際の処理時間は異なります。
  [探索時間をそろえた実験](BUDGET_EXPERIMENT.md) に使用例があります。
- `--search-seconds` を省略した場合、既定では 1〜40 手目（両端を含む）を深さ 7、10,000 ノードで再探索します。
  `--nodes 0` でノード上限を解除できます。既定の `--workers` は 1 です。
  各ワーカーは 1 スレッドで独立に教師を読み込みます。ワーカー数に応じてメモリも増えます。
- 局面ごとに置換表と履歴を消去して単一 PV で探索します。千日手などの対局履歴は復元できません。
  教師を深くしても実戦の着手や勝敗は再生成しません。評価値と勝敗は PSV の手番視点を維持します。
- 上限に達した場合は最後に完了した反復を採用します。詰み判定、合法手なし、入玉宣言の場合は
  元の教師値と指し手を両方残し、`skipped` に計上します。`reached` は対象局面中の指定深さへの到達数です。
- 時間指定がない場合は 8,192 件ずつ読み込み、入力順に書き戻します。指定範囲だけをネイティブ側で復号・検査します。
  出力先には新しいパスを指定してください。空ファイル、端数、更新対象なし、探索エラー時は
  出力を作成しません。一時ファイルを同じディレクトリに作成し、完了時にハードリンクで公開します。
- 新しい PSV で学習する場合は `train.py --train out/nnue/deeper.psv` と新しい出力先を指定します。
  比較用には元の検証データを固定してください。既存のチェックポイントの `--resume` は
  入力の変更を検出するため使用できません。

### 序盤の駒組みを学習する実験

`--opening-candidates 4 --opening-margin 80` を指定すると、開始局面から `--random-plies`
の手数だけ MultiPV で上位 4 手を探索します。最後まで完了した反復の候補のうち、最善手との
評価値の差が 80 以内の手から一様に選びます。この期間の局面も収録します。実戦で別の手を
選んだ場合も、PSV の指し手・探索値には最善手とその評価値を記録し、勝敗は対局結果を使います。
追加の分岐を指定しなければ、その後は通常の最善手で進めます。候補数は 1〜32 で、既定の 0 は従来のランダム着手です。
MultiPV では同じノード数でも到達する深さが浅くなることがあります。

`--balance-openings` を加えると、同じ候補集合の中で、指した後の局面への到達回数が
最も少ない手を選びます。同数なら一様に抽選します。`--opening-candidates` は 2 以上に
設定します。手順が異なっても、盤面、持ち駒、手番が同じなら同じ局面として数えます。
探索値の許容差は変わりません。記録する指し手と評価値は引き続き探索上の最善手のものです。

初めの連続した候補選択を終えた後も、間隔を空けて候補を選ぶには
`--branch-interval` と `--branch-until` を組み合わせます。

```sh
out/build/teacher/sunfish_gensfen --weights eval.bin --depth 3 --nodes 1500 \
  --threads 1 --positions 100000 --seed 362 --random-plies 12 \
  --opening-candidates 4 --opening-margin 80 --balance-openings \
  --branch-interval 5 --branch-until 40 --output out/nnue/periodic.psv
```

この例では 1〜12 手目に加え、17・22・27・32・37 手目で同じ MultiPV の選択規則を使います。
それ以外は通常探索の最善手を指します。奇数間隔では追加の選択機会が先後交互に来ます。
手数は `--starts` で与えた局面から数え、上限の手も間隔に合えば対象に含めます。
両オプションは正の整数で、最初の追加選択が上限以内、上限が `--max-plies` 以下、
`--opening-candidates` が 2 以上の場合に使えます。既定では追加選択を行いません。
[自己対局の重複と探索コストの比較](DIVERSITY_EXPERIMENT.md) も参照してください。

到達回数は全ワーカーで共有する 262,144 要素の固定長ハッシュ表で管理します。
衝突時には古いカウントを置き換えるため概算です。初期局面の選択、候補手を使わない期間、
静止探索の末端は数えません。`--resume` 時は回数をゼロから数え直します。
指定を省略すると、従来通り候補から一様に抽選します。

学習と検証で別々の対局を使う例です。数値は動作確認用です。上のビルドを済ませてから実行します。

```sh
mkdir -p out/nnue/opening
d=out/nnue/opening
gen=out/build/teacher/sunfish_gensfen
"$gen" --weights eval.bin --depth 3 --nodes 1500 --threads 1 --seed 177 \
  --random-plies 12 --opening-candidates 4 --opening-margin 80 \
  --positions 16384 --output "$d/games.psv"
"$gen" --weights eval.bin --depth 3 --nodes 1500 --threads 1 --seed 178 \
  --random-plies 12 --opening-candidates 4 --opening-margin 80 \
  --positions 4096 --output "$d/held-out-games.psv"
python tools/nnue/prepare.py "$d/games.psv" --holdout "$d/held-out-games.psv" \
  --train "$d/train.psv" --validation "$d/validation.psv"
for weight in 1 2; do
  python tools/nnue/train.py --train "$d/train.psv" --validation "$d/validation.psv" \
    --epochs 4 --batch-size 512 --device cpu --opening-weight "$weight" --output "$d/run-$weight"
done
```

`--opening-weight 2` では、手数が 40 以下の局面の損失に 2 倍の重みを付け、バッチ内の
重みの合計で割ります。既定値は 1 です。検証時は常に等しい重みで集計します。
`validation 1-40` の `loss` と、同じ局面で駒割りだけを使った `material loss` の両方を
確認してください。検証損失が下がっても、実際の駒組みや棋力の改善は別途確認が必要です。

## 教師データの統計

```sh
python tools/nnue/stats.py out/nnue/raw.psv
python tools/nnue/stats.py --by-ply 40 out/nnue/opening/games.psv
python tools/nnue/stats.py --json out/nnue/train.psv out/nnue/validation.psv
```

複数ファイルをまとめて集計します。全体と手数帯ごとに手数・探索値の絶対値の分位点、
先手から見た勝ち・引き分け・負けの局面数、手番別の平均評価値を表示します。後手番の
評価値と勝敗は符号を反転して先手視点にそろえます。勝敗は局面数で重み付けされるため、
長い対局ほど集計への影響が大きくなります。手番別の差には局面の構成の違いも含まれます。

`--by-ply 40` を指定すると、40 手目までの各手数について、収録数、異なる局面数、
重複率、同じ局面の最多出現回数も表示します。この集計では各手数内で重複を判定します。
`--skip-duplicates` とは併用できません。

全体の重複率は全入力を通じて先頭 32 バイトが一致する 2 件目以降の割合です。分布には重複分も
含みます。重複の集計には一時 SQLite ファイルを使います。`--temp-dir` で保存場所を指定し、
`--skip-duplicates` で集計を省略できます。レコード長と勝敗の範囲を検査します。盤面の復号を
確認するには `sunfish_psv unpack` を使ってください。

## 前処理と学習

`prepare.py` は複数の PSV ファイルを受け付けます。先頭 32 バイトが一致する局面は
最初の 1 件を採用し、シード付きハッシュ順に並べ、既定で 10% を検証に回します。
`--seed` と `--validation-fraction` で変更できます。学習ファイルの隣に一時的な
SQLite データベースを作るため、入力の数倍程度のディスク空き容量を確保してください。
1,000 万局面の PSV 本体は 400 MB です。既存の出力ファイルは上書きしません。

既定の分割では、同じ対局の隣接局面が学習用と検証用の両方に含まれることがあります。
`--holdout FILE` で別途生成した対局を検証専用に指定すると、学習用に存在する局面を検証側から
除外し、残りを検証に使います。複数ファイルは `--holdout` を繰り返して指定できます。
`--validation-fraction` と併用はできません。棋力評価には別の開始局面群と
先後を入れ替えた対局を使ってください。大会向けには教師のバージョン、重み・開始局面の出所と
利用条件、生成コマンドを保存し、参加する大会の規定を確認してください。

検証用とテスト用のデータが既にある場合は、`--exclude` でそれらの局面を除外し、
学習用だけを出力できます。`--validation`、`--validation-fraction`、`--holdout` は併用できません。

```sh
python tools/nnue/prepare.py out/nnue/raw.psv --train out/nnue/filtered.psv \
  --exclude out/nnue/validation.psv --exclude out/nnue/test.psv
```

`train.py` は既定で `out/build/nnue-half-kp/sunfish_psv` を使い、特徴量を
8 バッチずつ読み込みます。別の場所にビルドした場合は `--data-tool` で指定します。
デバイスの自動選択は CUDA、MPS、CPU の順です。`--device cpu` などで固定できます。

- 教師の目標確率は `mix * sigmoid(score / temperature) + (1 - mix) * (result + 1) / 2`。
  `--mix 0.75`、`--temperature 600` が既定です。評価値、勝敗ともに先手視点にそろえます。
- 損失は予測値を同じ温度で割ったロジットに対する二値交差エントロピーです。
  駒割りを加算し、順伝播では重みの int8 量子化、活性値のクリップと整数除算を再現します。
  Adam で浮動小数点の重みを更新し、学習率はエポック単位で `--lr 0.001` から
  `--final-lr 0.00001` まで等比で減らします。既定は 10 エポック、8,192 局面/バッチです。
- 学習前と各エポック後に、全体と手数帯ごとに検証損失、駒割りのみの損失、探索値との Pearson 相関、
  量子化前後の評価値の RMSE を表示します。評価値は Sunfish4 の単位です。

### 学習規模を変えて比較する

[100 万・300 万・1,000 万局面での比較](VOLUME_EXPERIMENT.md) に学習済みの重みと対局結果を掲載しています。
[ユニット数の比較](WIDTH_EXPERIMENT.md) では同じ学習局面で幅を 32・64・128 に変えています。

`prepare.py --limit N` は入力ファイルを指定順に連結した先頭 N レコードを使います。
重複除去と除外処理の前の件数です。重複も 1 件として数え、検証用の `--holdout` や
除外用の `--exclude` は件数に含めません。N 件に届かないときは出力せずに終了します。
入力が追記中でも既に書き込まれた範囲を指定できます。N 件以降は検査しません。

```sh
python tools/nnue/prepare.py out/nnue/first.psv out/nnue/more.psv \
  --limit 3000000 --train out/nnue/train-3m.psv --cache-mib 512 \
  --exclude out/nnue/validation.psv --exclude out/nnue/test.psv
python tools/nnue/feature_stats.py --train out/nnue/train-3m.psv --test out/nnue/test.psv \
  --threshold 100 > out/nnue/coverage-3m.csv
```

`--cache-mib` で重複除去用 SQLite のページキャッシュの目安を指定します（既定 64 MiB）。
大きい値は十分な RAM がある場合に限って使用してください。

`feature_stats.py` は NumPy と `sunfish_psv` を使い、8,192 局面ずつ処理します。
学習データの両視点の特徴量を延べ回数で数えます。1 局面は 38 × 2 = 76 回で、
同一局面でも両視点が同じ入力行を使う場合は 2 回と数えます。
`active_rows` は学習で 1 回以上使われた入力行数、`rows_at_threshold` は指定回数以上の行数です。
69,030 行には配置できない駒と升の組み合わせも含まれます。

テスト局面を手数帯別に分け、学習で出現しなかった特徴量を 1 つでも含む局面数を
`positions_with_unseen` に、指定回数未満（未出現を含む）の特徴量を含む局面数を
`positions_below_threshold` に記録します。閾値は診断用で、学習や推論は変化しません。

### 特徴量の再利用

`train.py --feature-cache out/nnue/cache` を付けると、学習・検証用の特徴量を初回だけ変換して
保存します。1 局面あたり 320 バイト、100 万局面で約 320 MB の追加ディスク容量が必要です。
読み込みとシャッフルは引き続き 8 バッチ単位です。指定しない場合は毎回 PSV から変換します。

入力と変換ツールの SHA-256、バイト順と形式に応じてファイルを分けます。
起動時にサイズと内容のハッシュを確認し、壊れたキャッシュは再生成します。
学習を停止していればキャッシュは削除できます。使用中の入力やキャッシュを変更しないでください。

### 学習曲線と最良モデル

| 出力ディレクトリ内のファイル | 内容 |
|---|---|
| `history.csv` | 初期状態と各エポックの学習率、損失、手数帯別の検証結果、最良エポック |
| `best/nnue-mirrored-half-kp.bin` | 全局面の検証損失が最小の重み。初期状態も候補に含む |
| `nnue-mirrored-half-kp.bin` | 最後まで完了したエポックの重み |
| `checkpoint.pt` | 中断・再開用の学習状態、履歴と最良の重み |

`history.csv` の `stage=all` を抽出すると、横軸を `epoch` として `train_loss` と
`validation_loss` の推移を比較できます。`train_loss` は学習中の各バッチの損失を局面数で
加重平均した値です。検証には各エポックの終了時点の量子化済みモデルを使います。
`teacher_loss` は探索値由来の確率に対する交差エントロピー、`outcome_loss` は実際の勝敗に
対する交差エントロピーです。`teacher_rmse` は探索値との評価値の差、`quantization_rmse` は
量子化前後の評価値の差を測ります。相関が未定義のときは `nan` になります。

`--patience 3` で、検証損失の最小値を 3 エポック連続で更新できなければ学習を終了します。
既定は 0 で自動終了を無効にします。同点では先の重みを残します。

### 手数帯ごとに混合比率を変える

```sh
python tools/nnue/train.py --train out/nnue/train.psv --validation out/nnue/validation.psv \
  --stage-mix 1.0 0.90 0.75 --validation-mix 0.75 --output out/nnue/staged
```

`--stage-mix` は学習目標に占める探索値の比率を、PSV の手数が 40 以下、41〜100、
101 以上の順に指定します。各値は 0〜1 で、残りが勝敗の比率です。上の例では 40 手目まで
探索値のみ、41〜100 手目は勝敗を 10%、101 手目からは勝敗を 25% 使います。
`--opening-weight` は目標を作った後に損失に掛ける重みで、併用できます。

`--mix` と `--stage-mix` は同時に指定できません。どちらも省略すると全手数で 0.75 です。
手数帯別学習での検証比率は既定で全局面 0.75 に固定します。`history.csv` の `mix` 列では
`all` に 3 値をスラッシュ区切りで記録し、各手数帯には対応する数値を記録します。
チェックポイントにも 3 値を保存します。手数帯別のチェックポイントを再開するには
この機能を含むバージョンを使用してください。

[手数帯別学習と序盤の多様性の比較](STAGE_EXPERIMENT.md) に結果と再現手順を掲載しています。

### 混合比率の比較

固定比率で学習するときの `--validation-mix` の既定は `--mix` と同じ値です。異なる `--mix` を比較するときは
検証用の比率・温度・局面をそろえてください。`--validation-temperature 600` で検証時の
目標確率と予測値の温度を固定でき、最良モデルの選択と早期終了にも使われます。省略時は
`--temperature` と同じです。両方の温度は `history.csv` に記録されます。
[探索量と学習データ規模の比較](SCALE_EXPERIMENT.md) に実測結果を掲載しています。

`compare.py` は書き出した複数の重みを
共通のテスト局面で CPU 評価し、CSV を標準出力に出します。
[比較実験の手順と結果](MIX_EXPERIMENT.md) に再現用コマンドをまとめています。

### 途中から再開する

```sh
python tools/nnue/train.py --resume out/nnue/run/checkpoint.pt
```

初期状態、既定で 1,000 バッチごと、および各エポック終了時にチェックポイントを更新します。
保存間隔は開始時に `--checkpoint-every` で指定します。浮動小数点の重み、Adam、学習設定、
進捗と乱数状態を復元し、保存済みの位置から同じ順序で再開します。PSV の SHA-256 が
変わっていると停止します。自分で作成した信頼できるチェックポイントを使ってください。
再開時は `--device` と `--feature-cache` を変更できます。デバイスが異なる場合の数値の一致は保証されません。

再開時はチェックポイントから `history.csv` と最良の重みを復元します。
旧形式のチェックポイントでは過去の履歴を復元できないため、再開時点がエポックの境界なら
そこから、それ以外は次の検証時点から最良モデルを選択します。旧形式から途中再開した
最初のエポックの `train_loss` は空欄になります。

学習済みの重みで新しい学習を始める場合は、新規の出力先と `--init PATH.bin` を指定します。
この場合、Adam と学習率のスケジュールは初期状態から始まります。
各エポック終了時に量子化した重みが初期ファイルと同一なら標準エラーに警告を表示し、学習は続けます。
浮動小数点の重みが変化しても丸めで差が消える場合があります。警告が続くときは学習率と更新回数を確認してください。
この照合には新しい学習開始時にチェックポイントへ保存する初期重みのハッシュを使います。

## PSV の確認とテスト

1 レコード 40 バイトの PackedSfenValue を使用します。PackedSfen 32 バイトに続き、
手番視点の評価値 int16、指し手 uint16、手数 uint16、手番視点の勝敗 int8（勝ち 1、引き分け 0、負け −1）、
パディング 1 バイトを格納します。複数バイトの整数はリトルエンディアンです。

```sh
tool=out/build/nnue-half-kp/sunfish_psv
"$tool" unpack out/nnue/validation.psv > out/nnue/validation.tsv
"$tool" pack < out/nnue/validation.tsv > out/nnue/roundtrip.psv
"$tool" evaluate out/nnue/validation.psv out/nnue/run/nnue-mirrored-half-kp.bin
python tools/nnue/test_psv.py
```

TSV の列は SFEN、評価値、USI 指し手（未指定なら `none`）、勝敗です。
SFEN だけの行では評価値・勝敗を 0 とします。`evaluate` は先手視点の静的評価値を 1 行ずつ返します。
テスト用ビルド先は環境変数 `SUNFISH_BUILD` で変更できます。
