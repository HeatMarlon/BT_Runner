# BT_Runner 取り込み zip の作り方ルール— v1.5（BT_Runner v2.14〜v2.18 対応。パックの形は v2.14 のまま）

ここで決めた形の zip なら、BT_Runner（短い呼び方は BTR。以前の画面名は BT_Runner）の「取り込む」やドロップにそのまま渡せます。
基準にしたもの:
- BT_Runner v2.0（BT_App.py / bt_core.py）の取り込み・実行・結果の処理

v0.1 からの変更: 行番号の参照をやめて v2.0 の動きで書き直し／§2 に結果フォルダの中身と名前の重なり／§8 に check_pack.py の使い方／§10 summary.csv を追加。

v1.1（2026-11-16）: §3 に任意の `currency` / `leverage` 列（BT_Runner v2.02 以降）、§10 の summary.csv に同じ2列を追加。

v1.3（2026-11-18）: §11 に、zip 取り込みの置き場所（jobs.csv つきは `sets\packs\<zip の名前>\`）と、.set の2行目に MT5 と同じ見出し（EA 名）を入れることを追加。zip の形そのものは v1.2 と同じ。

v1.2（2026-11-16）: §11 パック作成（BT_Runner v2.10）が作るパックと、登録したときの置き場所（`sets\packs\`）、`_LOCAL`、check_pack の `--local` を追加。zip の形そのものは v1.1 と同じ。

「必須」を守らないと、取り込みや実行で失敗します。「推奨」は比べやすくするための決まりです。

---

## 1. zip の形（必須）
```
<セッション名>.zip
├─ jobs.csv
├─ README_ja.md
└─ sets/
   ├─ S01_SampleEA_USTEC.set
   └─ …
```
- `jobs.csv` と `sets/` は **zip のいちばん上**に置きます。
  - 余分な親フォルダ（`Suite/jobs.csv` など）は付けません。
  - BT_Runner は先頭の `sets` フォルダしか削らないので、`BT_Runner/sets/...` のように入れると、`sets/BT_Runner/sets/...` に展開されてしまいます。
- `sets/` の中は**フラットにします**（サブフォルダは作りません）。
  - v2.0 は `sets/<set列>` → `sets/<ファイル名>` → サブフォルダの中、の順で探すので、サブフォルダがあっても**同じ名前が1つだけなら**動きます。2つ以上あるとエラー（どれか決められない）になります。
  - テスターへのコピーはファイル名だけで行うので、フラットにしておくのがいちばん安全です。check_pack.py はサブフォルダをエラーにします。
- zip の中に入れるのは `jobs.csv`、`README_ja.md`、`sets/*.set` だけです。ex5 やレポートは入れません（ex5 は別のパッケージで渡します）。
- 圧縮は deflate、文字コードは UTF-8 のファイル名（ASCII のみ）にします。

## 2. zip 名＝セッション名＝結果フォルダの名前（必須）
- 使える文字は `[A-Za-z0-9_-]` だけ、長さは 60 文字以内にします。
- 名前の付け方（推奨）は `<中身>_<YYYYMMDD>` です。例: `Suite_BT_20261110`、`Sample_alloc_20261101`。
  - 同じ日に何回か出すときは `_b`, `_c` を足します。
- この名前が、BT_Runner のセッション出力フォルダ `Reports\Sessions\<名前>\` になります。
  - zip を取り込むと「セッションとして回すか（このフォルダに出すか）／既定の出力先（Reports\QA・Reports\deals）に出すか」を聞かれます。
  - 英数字・`_`・`-` 以外の文字は `_` に置き換えられます。
  - 同じ名前のフォルダがもうあるときは、既定では `<名前>_2`、`<名前>_3` … になります。設定（設定…ボタン）で「日時を付ける」にすると `<名前>_YYYYMMDD_HHMM` になります。上書きはしません。
  - 中断したセッションを「再開…」で続けるときは、同じフォルダをそのまま使います。
- フォルダの中身:
  ```
  Reports\Sessions\<名前>\
  ├─ QA\<label>.htm        MT5 のレポート（レポート）
  ├─ deals\<label>.csv     約定テーブルそのまま（v2.18〜。xlsx は作らない）
  ├─ ini\<label>.ini       テスターに渡した設定の控え
  ├─ evidence.json / run_info.md  実行の控え（ex5・set・ini・htm の SHA256、条件、統計）
  ├─ sets\                 実際に使った .set のコピー
  ├─ jobs.csv              取り込んだときのジョブ表そのまま
  ├─ jobs_run.csv          実際に回したジョブ（期間などを画面で変えたあと）
  ├─ <名前>.zip            取り込んだ zip のコピー
  ├─ summary.csv           1本ごとの結果（§10）
  ├─ session.json          再開用の状態
  └─ run.log               画面のログと同じもの
  ```
- チャットでやりとりすると、zip 名がハッシュに変わることがあります。そのときのために、**README_ja.md の1行目の見出しにもセッション名を書きます**。

## 3. jobs.csv（必須）
- **UTF-8（BOM 付き）、改行は LF** にします。ランナーは BOM の有無も CRLF も読めますが、私たちが出すときは揃えます。
- 1行目の見出しは、**この10列をこの順番で**書きます。
  ```
  enabled,label,expert,set,symbol,tf,from,to,model,deposit
  ```
- **BT_Runner v2.02 以降**は、最後に `currency,leverage` の2列を足した12列でもかまいません（任意）。
  ```
  enabled,label,expert,set,symbol,tf,from,to,model,deposit,currency,leverage
  ```
  - `currency` は英字3文字（`USD` `JPY` など、大文字で書く）、`leverage` は正の整数（`100`。`1:100` も読めますが数字だけで書く）。
  - この2列だけは**空欄でもかまいません**。空ならランナーの画面（config.ini）の値で回ります。
  - v2.01 以前のランナーは2列を無視して画面の値で回るので、README には前提の通貨・レバも書いておきます。
- **空欄は作りません**（上の `currency` / `leverage` を除く）。
  - `tf` が空だと、ini に空のまま書かれます。
  - `deposit` が空だと 2000 になります。
  - `model` が空だと 1 になります。
- 各列の決まり
  | 列 | 決まり | 例 |
  |---|---|---|
  | enabled | `1` か `0` | 1 |
  | label | §4 のとおり | S01_SampleEA_USTEC |
  | expert | .ex5 の名前で、拡張子は付けません。フォルダは付けないのが基本です（ランナーが ExpertsRel → Experts 全体の順で探します） | SampleEA_USTEC_v1.00 |
  | set | `sets/` の中のファイル名（**原則 `<label>.set`**） | S01_SampleEA_USTEC.set |
  | symbol | 銘柄名（`USTEC` `US30` `US500` `DE40` `XAUUSD` `USDJPY` `EURJPY` `GBPJPY` …）。サフィックスのあるブローカー向けは別の zip にします | USTEC |
  | tf | `M1 M5 M15 M30 H1 H4 D1` | M1 |
  | from / to | `YYYY.MM.DD`、from ≦ to | 2018.01.01 |
  | model | `0`=全ティック `1`=1分OHLC `2`=始値 `4`=実ティック | 1 |
  | deposit | 整数（USD） | 3000 |
- label、expert、set、symbol には**日本語を入れません**。
  - v2.0 では日本語が入っていてもバッチ全体は止まらず、label と set は自動で英数字の別名（例 `abc_1a2b3c4d`）に置き換えて回します。EA 名が日本語のときは ini を UTF-16 で書きますが、MT5 が読めるかは未確認です。
  - 結果のファイル名が別名になって比べにくくなるので、出す側では使わないのが決まりです。check_pack.py はエラーにします。
- 遅延（ExecutionMode）は jobs.csv には書けず、ランナーの設定で決まります。通貨・レバレッジは v2.02 以降なら上の任意列で書けます（書かなければ設定の値）。前提にした値は README に書きます（いつもは 遅延 0、USD、1:100）。

## 4. ラベルの付け方（必須＋推奨）
- 必須: 使える文字は `[A-Za-z0-9_]` だけ、長さは 40 文字以内にします。**zip の中で重複させません**（結果ファイルは `<label>.htm/.csv` なので、重なると上書きされます）。
- 推奨: `<頭文字><2桁の番号>_<系統>_<銘柄>[_<補足>]` の形にします。
  | 頭文字 | 意味 | 例 |
  |---|---|---|
  | `S` | 単体 EA | `S04_SampleTrend_USTEC` |
  | `N` | 統合EAで、その系統（1つ）だけ ON | `N04_Suite_SampleTrend_USTEC` |
  | `A` | 統合EAで全系統（既定構成） | `A01_Suite_AllDefault` |
  | `L` ほか | 上のどれでもない検証（あらかじめ README に意味を書きます） | `L01_SampleRangeV2_SampleRangeXAU` |
- **比べるペアは、同じ番号にします。** `S04_…` と `N04_…` は、同じ系統・同じ銘柄・同じ期間・同じ入金にします。
  - 結果一覧の「ペア比較」タブは `^([SN])(\d{2})_` で自動的にペアを作り、純益・取引数・PF・最大DD を並べます（差があれば色が変わります）。
- 番号はセッションの中で通し番号にします（01 から）。

## 5. .set ファイル（必須）
- **UTF-16LE（BOM 付き）、改行は CRLF** にします。MT5 が自分で保存する形式と同じです。
- 1行目は `;` で始まるコメントにしてもかまいません（推奨）。例: `; SampleEA v2.64 全系統 既定 / 単利 基準$3000固定 / 入金$3000`
- 本文は `Name=Value` の1行1入力にします。最適化用の `||` の書き方は使いません。
- **入力は全部書き出します**（必須）。デフォルトと同じ値も省きません。テスターに前回の値が残っていても混ざらないようにするためです。
  - 値は**その版のソースのデフォルト値**から作ります。
  - EA の版を上げて入力が増えたら、作り直します。
- bool は `true/false`、double は `3000.0` のように小数で、文字列は引用符なしで書きます。
- ファイル名は `<label>.set` にします（ほかの zip の .set と重ならないようにするためです。取り込むと sets/ の同じ名前のファイルを上書きします）。

## 6. 結果を再現できるようにする（必須）
- **乱数を使う EA はシードを固定します。** 既定の 0（毎回ランダム）のままにしてはいけません。
  | EA | 入力 | 決めた値 |
  |---|---|---|
  | SampleEA v1.0 | `InpSeed` | 12345 |
  - 乱数を複数の銘柄で共有する EA では、シードを固定しても単体とは合いません。そのことは README に書きます。
- **単利か複利かを README とセットで揃えます。** 比べるときの既定は「ベースの額を固定した単利」です。
  | 系統 | 単体 | 統合EA |
  |---|---|---|
  | 系統A / 系統B / 系統C | `InpFixedUnit=true` | `InpPfFixedUnit=true` |
  | 系統D | `InpUseUnitLot=false` | 同じ |
  | 系統E | `InpUseUnitLot2=false` | 同じ |
  | SampleRange / RB | `InpSampleRange_BaseBalance=<入金>` | 同じ |
  | 系統F | `ManualBalance=<入金>`（実際の残高で判定する場合は完全な単利ではありません） | 同じ |
- ペアになる S と N の期間・足・モデル・入金・チャートの銘柄は、すべて同じにします。

## 7. README_ja.md（必須）
- 1行目: `# <セッション名> — <一言で中身>`
- 書くこと:
  1. **共通の条件**: 期間、足、モデル、入金、前提にしたランナーの設定（遅延、レバレッジ）
  2. **ロットの扱い**（単利か複利か、ベースの額）と、**デフォルトから変えた入力をすべて**
  3. **準備**: 必要な ex5 と版、置き場所、同じ名前の ex5 を置かないこと、必要な銘柄の履歴
  4. **ジョブの一覧と比べ方**: ジョブ、EA、銘柄、セット、変えた入力、ペアの相手
  5. **合わないことがわかっている点**: 乱数の共有、全系統 ON での相互作用など
  6. **確かめたことと、確かめていないこと**: 短い期間の試し BT をしたか、フル期間か

## 8. 出す前のチェック（必須）
`tools/check_pack.py` で、下のうち「試しに回す」以外を自動で確かめます（Python 3 だけで動きます。追加の pip は要りません）。
```
python tools/check_pack.py Suite_BT_20261110.zip
python tools/check_pack.py Suite_BT_20261110.zip --secrets <.env の入ったフォルダ>
python tools/check_pack.py Suite_BT_20261110.zip --strict      # 注意もエラー扱い
python tools/check_pack.py Sample_test_LOCAL.zip --local        # 自分の PC だけで回すパック（§11）
```
- 結果は「エラー」「注意」の件数で出ます。エラーが1件でもあれば終了コード 1 です。
- `--secrets` を付けると、そのフォルダの `KEY=VALUE` の値が zip の中にないか照合します。**値そのものは画面に出しません。**
- [ ] zip のいちばん上に `jobs.csv` と `sets/` がある。余分な親フォルダが無い
- [ ] jobs.csv: BOM、LF、10列、空欄なし、`enabled` が 0/1、日付の書式、from ≦ to
- [ ] ラベル: `[A-Za-z0-9_]`、重複なし、ASCII だけ
- [ ] set 列のファイルが全部 `sets/` にあり、`sets/` に使われていない .set が無い
- [ ] .set: UTF-16LE の BOM、CRLF、`;` か `Name=Value` の行だけ、`||` なし
- [ ] シード: 乱数を使う EA のセットはシード入力が 0 でないこと
- [ ] **秘密情報の grep**（大文字小文字を区別しない）: `password|passwd|pwd=|login=|investor|token|secret|apikey|api_key`、それと、自分の秘密情報を書いたファイル（.env など）に入っている値（口座番号・サーバー名・パスワード。**値は画面に出さず、照合だけ**する）。**1件でも当たったら出しません。** 口座番号やサーバー名を、セットや README に書かないこと。
- [ ] （手で）1〜2本を短い期間で試しに回して、セットの値がレポートの Inputs に出ているか確かめる
- [ ] zip のサイズが 25MB 未満

## 9. やらないこと
- ジョブの中で最適化（Optimization）や遅延の設定はしません（ランナーはそもそも対応していません）。
- 既存の `sets/` のファイルと同じ名前にしません。
- ランナーの `config.ini` を zip に入れません（端末のパスは使う人の PC ごとに違うからです）。

## 10. summary.csv（BT_Runner が作るもの・参考）
- セッションで回したとき、1本終わるごとに `Reports\Sessions\<名前>\summary.csv` を書き直します（UTF-8 BOM 付き、CRLF。Excel でそのまま開けます）。
- 列: `label,status,expert,symbol,tf,from,to,deposit,currency,leverage,net,pf,trades,win_rate,maxdd_usd,maxdd_pct,rf,seconds,htm,xlsx,message,long_n,long_net,short_n,short_net,deals_csv,ex5_sha256,set_sha256`（v2.18 で末尾に追加。`xlsx` 列は互換のため残るが常に空）
  - `status`: `done`（完了）、`warn`（完了だが注意あり）、`error`、`skip`、`stopped`、`wait`
  - `net` `pf` `trades` `win_rate` `maxdd_usd` `maxdd_pct` `rf` は、**レポートの「取引（Deals）」の表から計算した値**です。MT5 の要約欄の値とは丸めなどで少し違うことがあります。
  - `currency` `leverage` は**実際に使った値**です（ジョブの列があればそれ、空なら画面の値。v2.02 で追加）。
  - `seconds` はその1本にかかった秒数、`htm` は結果ファイルのパス、`message` はエラーや注意の内容です。`long_n`〜`set_sha256` は v2.18 追加（ロング／ショート別、約定CSVのパス、実際に回した ex5 と set の SHA256）。
- 既定の出力先（Reports\QA）で回したときは summary.csv を作りません。結果一覧の画面が htm から同じ値を計算して表示します。
- **レポートが古いまま残っていた場合**（MT5 が今回レポートを出さなかった場合）は、前の結果を拾わずに `error` にします。

## 11. パック作成（BT_Runner v2.10）が作るパック
画面の［パック作成…］（または パック作成.bat）で作ると、この文書の形（§1〜§8）に合わせて作ります。手で作るときの見本にもなります。
- 置き場所: `packs\<パック名>\`（`jobs.csv`・`README_ja.md`・`sets\`・`builder.json`）と `packs\<パック名>.zip`。zip の中に `builder.json` は入れません（作り直し用の控え）。
- パック名: `[A-Za-z0-9_-]`、60文字まで。既定は `<EA>_<日付>`（EA が混ざると `Mix_<日付>`）。`packs\` と `Reports\Sessions\` に同じ名前があれば `_b` `_c` を付けます。
- ラベル: `A01_<EA の短い名前>_<銘柄>_<期間名>`（§4 の形。99本を超えたら `B01`…）。頭文字は A〜Z を選べます。下見で直せます。
- .set: MT5 で保存したものをそのまま使い、最適化の書き方（`||開始||刻み||終了||Y/N`）だけを外します（§5 の `||` なし）。2行目は MT5 と同じ見出し `; this file contains input parameters for testing/optimizing <EA> expert advisor`（1行目は `; saved on <日時>`）にし、その次の行に `; PackBuilder v2.13  <ラベル>  ← <元のファイル名>` のコメントを1行足します（元の .set に MT5 の見出しがあればそれを使い、無ければ足します。BT_Runner はこの見出しの EA 名で、EA を選んだときのセットの絞り込みをします。手で作る .set も、2行目をこの形にしておくと絞り込みで迷いません）。Y だった入力はいまの値（最初の値）で回り、README_ja.md にも書きます。
- jobs.csv: 12列（`currency`,`leverage` 付き。BT_Runner v2.01 で取り込むと2列は無視され、画面の値で回ります）。BOM・LF。
- 作る前に `check_pack` と同じ確かめをして、エラーが1件でもあれば何も書きません（書いたあとの zip でももう一度確かめます）。
- 秘密っぽい入力名（§8 の grep と同じ）はエラー。自分の PC だけで回すなら「このPCだけで回す」に印を付けると、名前に `_LOCAL` が付き、その入力は注意になります（値は画面にもログにも出しません）。**`_LOCAL` のパックは人に渡さないこと。** CLI の `--secrets` による値の照合は `--local` を付けても同じくエラーです。
- ランナーに登録すると: .set は `sets\packs\<パック名>\` に入り、jobs.csv の set 列は `packs/<パック名>/<ファイル名>` になります。今の `sets\` のファイルは触りません。`sets\packs\` の中は名前だけでは探さないので、古いジョブが別のパックのセットを拾うことはありません。結果は §2 と同じく `Reports\Sessions\<パック名>\`。
- zip を取り込むとき（v2.13 以降）: jobs.csv つきの zip は、セットを `sets\packs\<zip の名前>\` に展開して set 列を `packs/<zip の名前>/<ファイル>` に直し、`_ea_index.json`（セット → EA の控え）も書きます。jobs.csv の無い zip は今までどおり `sets\` に展開します。v2.12 までの BT_Runner で取り込むと、どちらの zip も `sets\` に展開されます。どちらで作った zip も、ほかの人の BT_Runner で［取り込む］できます。

