# IPv6 Observatory　(6o)

当初は日本の大学のIPv6対応状況を定点で定期的に観測し続けようという目的でしたが、大学に限ったものではないし、IPv6対応状況だけではないなということに気付いたので「公開DNS定点観測に基づく観測」というものにしました。

## 動作環境

- macOS / Linux
- Python 3.12以降（Python 3.14で動作確認済み）
- SHA-256形式のリポジトリに対応したGit

## インストール

```sh
git clone https://github.com/reokashiwa/6o.git
cd 6o

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dns-scanner.txt
```

## 大学マスターの更新

文部科学省のリンク集および学校コードを取得し、観測対象となる大学の情報を更新します。更新内容を事前に確認するには --dry-run オプションを指定します。

```sh
.venv/bin/python jpnu_scraper.py --all --dry-run
```

更新内容に問題がなければ、以下を実行します。

```sh
.venv/bin/python jpnu_scraper.py --all
```

## DNS観測の実行

いきなり全ての大学に対する検証を行うのはこわいという方は、たとえば最初の3大学のみを対象として動作確認を行いましょう。

```sh
.venv/bin/python dns_scanner.py \
    -i data/universities.json --limit 3 --dry-run
```

すべての対象大学を観測する場合は以下を実行します。

```sh
.venv/bin/python dns_scanner.py \
    -i data/universities.json --tag "6o-main"
```

文部科学省のWebサイトの [文部科学省の紹介 > 関係機関リンク集 > 教育](https://www.mext.go.jp/b_menu/link/1294885.htm) に掲載されている国立大学法人、公立大学、私立大学等の名称と公式WebサイトのURLを、2026年5月15日に取得した結果を起点としています。各組織に本プロジェクト固有の永続的な組織IDを付番した上で、同年12月26日に取得したリンク集および文部科学省が公開する[学校コード](https://www.mext.go.jp/b_menu/toukei/mext_01087.html)の令和8年5月1日時点（確定版）との照合を行いました。自動照合で解消できなかった25件については個別に調査し、名称変更13件、統合・一体運営に関する4件の情報を反映するとともに、新設大学8校の公式WebサイトのURLを補完しました。組織の名称変更や統廃合の履歴を追跡可能とするため、観測対象から外れた組織の情報も保持しています。2026年12月26日時点では、826件の組織情報のうち822件を観測対象としており、公式WebサイトのURLから抽出したFQDNは重複を除いて815種類です。大学情報は月次での更新を予定しており、DNSの観測結果は毎日更新します。


- `data/universities.json`: 永続IDをキーとする大学マスター
- `data/overrides.json`: 手動補正・確認済みの同一性
- `data/last_scrape.json`: 成功した更新の時刻、情報源、ページ件数、問題点、差分
- `data/archive/2026-05-15/`: 元の3 JSON、旧リストを遡及的に学校コード照合した初期マスター、照合レポート
- `data/school_codes/2026-05-01_final.csv`: 確定版の取得原本（CP932）
- `data/initial_review_2026-12-26.csv`: 初回の要確認レコード一覧（Excel用UTF-8 BOM付き）
- `data/review_2026-12-26.csv`: 同一性レビュー後の要確認レコード一覧
- `data/archive/2026-12-26-pre-review/`: ID統合前のマスターとクロール報告
- `data/identity_review_report_2026-12-26.json`: 名前変更・ID転送を記録したレビュー報告
- `data/archive/2026-12-26-pre-supplement/`: v3補完前のマスター、クロール報告、override
- `data/supplement_review_report_2026-12-26.json`: v3の補完と前身校の扱いについてのレビュー報告

月次実行は上記 `--all`。文科省「教育」ページから3区分と私立9地区へのリンクをたどります。
入口に別掲される放送大学も取得し、私立ページの同大学と学校コードで結合します。
学校コードCSVは学校コードの公開ページから最新表の大学等用CSVを自動発見します。
現在の表の構成・CSV列を検証する方式なので、文科省のHTML構造が変わった場合はエラーを直して再実行してください。

ネット接続がない場合、取得済CSVを指定してコード表の取得だけを省略できます（リンク集取得にはネット接続が必要）。

```sh
python3 jpnu_scraper.py --all --school-codes data/school_codes/2026-05-01_final.csv \
  --school-codes-origin https://www.mext.go.jp/content/20261225-mxt_chousa01-000011635_6.csv
```

旧方式の個別ページ取得も利用可能。上書きで新しいスナップショットを作るのが既定で、
従来どおりの追記は明示的に `--append` を指定する。

```sh
python3 jpnu_scraper.py -s https://www.mext.go.jp/b_menu/link/daigaku1.htm -o national_university.json
python3 jpnu_scraper.py -s URL -o private_university.json --append
```

## v2からv3への移行

このv3マスターは移行済み。v2利用者は既存のマスターをバックアップし、スクリプトとoverrideを更新して再照合する。
独自に設定を追加しているときはoverrideを単純に上書きせず内容を比較してマージする。

```sh
python3 jpnu_scraper.py --reconcile-existing --dry-run --school-codes data/school_codes/2026-05-01_final.csv
python3 jpnu_scraper.py --reconcile-existing --school-codes data/school_codes/2026-05-01_final.csv
```

文科省未掲載（正確にはリンク集の今回の抽出結果に含まれない）の8新設大学も、
公式Webサイトを確認した別出典から補完して観測候補に含めた。
`mext.listings` は空のままとし、`listed:false` を保持する。
`supplemental_website` はURL・根拠URL・確認日・学校コードを持ち、
`targets.web_source` で `mext_link` / `official_website_supplement` / `manual_target_override` を区別する。
次回リンク集からURLが取得できれば、その単一FQDNを優先する。不一致はレビュー用フラグとして記録し、
複数/未確定のときは確認済みの補完URLを使う。
補完URLの自動HTTP再検証は行わない（出典を確認した日を保存し、後から手動レビュー可能）。
福岡国際音楽大学は学校法人ドメイン下のホストで、NS・MXの対象を機械的に決めず `manual_required` とする。

大阪市立大学・大阪府立大学の学校コードは維持する。2019年法人統合、2022年大阪公立大学開学、
旧大学は在学生がいる間存続という公式説明に従い `predecessor_operated_jointly` を記録し、
別大学としてのDNS集計を行わない。桃山学院教育大学は2025年の統合を公式資料で確認し、
九州芸術工科大学と同じ扱いで観測候補から外した。
新規URLの実通信やIPv6接続性はこの時点では検証していない。

## v1からv2への移行・レビューの再現

v2の同梱マスターは既に移行済み。v1を手元で使用している場合、元のマスターのバックアップを作成し、
新しいスクリプトと確認済みのoverride設定を反映してから、次のコマンドでdry-runしてください。
手元で独自に追加したoverrideがある場合は上書きせずマージする必要があります。
ID対応はv1の同じID空間を前提とし、コード・名前・掲載状態を検査して不一致なら停止します。

```sh
python3 jpnu_scraper.py --reconcile-existing --apply-id-merges --dry-run \
  --school-codes data/school_codes/2026-05-01_final.csv
python3 jpnu_scraper.py --reconcile-existing --apply-id-merges \
  --school-codes data/school_codes/2026-05-01_final.csv
```

`--reconcile-existing` は保存済みリンクを再照合するもので新たなHTTP観測ではありません。
既存IDを正確に再現するには、アーカイブにあるレビュー前マスターをコピーしてから移行処理を実行します。
元の5月JSONから新規マスターを作成する機能は残していますが、ID個別指定のない別のoverrideを使う必要があり、
新しいID空間となる場合があります。

## データモデルとID

`universities.json` は `schema_version`, `page_counts`, `universities` を持つ。
さらに `id_redirects` は統合により廃止したIDと存続IDの対応を持ち、廃止IDの再利用を禁止する。
大学一覧のキーは `jpnu-000001` 形式のプロジェクト独自IDで、既存マスターに保存して再利用する。
既存マスターを消して再生成するとIDが再割当てされる可能性があるため、Gitで永続管理すること。

各レコードは学校コード（13文字、数字に変換しない）、コード履歴、学校コードCSV由来の属性、
設置区分、全掲載リンク、観測用FQDN、初出日、掲載状態、要確認フラグを持つ。
同じFQDNでも別の大学は同一視しない。
コード一致、または一意の正規化名一致で照合し、改称は同じ学校コードなら同一ID。
学校コードが変わる場合はCSVに同名の明示的な移行先がある場合を除き、手動確認を要求する。
曖昧な対応は更新停止。類似名による自動推測はしない。

学校コード表で「本」「廃止年月日なし」の行も収録するが、実際の現存を証明するものではない。
リンク集にないものは `listed:false` とし、確認済みの公式サイト補完がない限り観測用FQDNを作らない。
リンク集から削除されたレコードも永続IDを維持し、`unlisted_since` に初めて未掲載を観測した日を残す。
学校コードが照合できない掲載名も削除しない。同一大学の旧名と現名が別レコードになることがあるため、
件数は確定大学数ではない。レビュー後の同一性統合は明示的に確認した対応のみ適用し、消したIDの再利用を避ける。

`mext.listings` は出典ページ、表示名、URL、ホスト、設置区分、地区を保持する。
Safe Links は埋め込み先を抽出し、元のラッパーホストも保持するが、受信者・トラッキング情報になり得る
クエリパラメータは除外する。大学サイトにHTTPアクセスはしない。

`targets.web_fqdn` は取得候補。NS・MXについてはまだDNSスキャナを実装していないため、
`targets.ns_domain` / `targets.mx_domain` を既定で null とし、
`domain_policy:derive_from_web` の場合は将来のスキャナでPSLに基づいて推定する想定。
`manual_required`（自治体ドメイン・未確定等）は要確認。観測対象選択と到達性計測は次の実装課題。

## 例外処理と手動レビュー

`data/overrides.json`:

- `name_aliases`: リンク集側の名前 → 学校コードCSV側の確認済み名称（NFKCと空白除去で照合）
- `identity_by_school_code`: 新しい学校コード → 既存のjpnu-ID（コード変更等の手動確認済み対応）
- `targets`: jpnu-ID → web_fqdn/ns_domain/mx_domain/domain_policy の個別補正

- `id_merges`: 確認済みの重複IDを元の永続IDに統合する明示的指定。実行には `--apply-id-merges` が必要。
- `institution_history`: 確認済みの名称変更や統合履歴（確認情報の出典も保持）。
- `school_name_corrections`: CSVの特定の学校コードと原表記に対する表示名補正。
- `supplemental_websites`: 未掲載大学の確認済みURL、出典URL、確認日、学校コード。

同梱設定ではユーザーが確認した13件の旧名称・新名称を対応させ、後から付番した重複IDは
`id_redirects` に転送先を残して再利用しない。九州芸術工科大学は九州大学への統合を記録し、
文科省の旧リンクは残しつつ `observation_eligible:false` とした。
CSVの「開志創造?学」は原データを保存したまま表示名だけ「開志創造大学」に補正する。
`observation_eligible` は掲載されWeb FQDNが確定し、明示的に統合済みとされた大学ではないという
暫定判定であり、正式な現存大学数やDNS到達性を表すものではない。v3では掲載または確認済み公式サイトがあり、コード表の明示的廃止・確認済み統合・一体運営の前身校ではないことも条件とする。

## 安全策

- 全ページを取得し、見出し・必須地区・最低件数・前回ページ件数の減少率を検査。
- 既定では前回比10%超のページ件数減少を異常とし、全マスターの更新を止める。
  正当な大規模変更なら、dry-runで内容確認後に `--max-drop` を調整する。
- CSV列不一致・学校コード衝突・ID衝突も停止条件。
- HTTPエラー時には再試行。失敗時は非ゼロ終了し、マスターを書き換えない。
- ファイルごとの原子的置換。報告とマスターをまとめたトランザクションではないので、
  cron等で実行する際には同時実行を禁止し、成功時のみGit commit/pushする。
- dry-runではファイルを書かない。失敗ログは標準エラーに出力する。タイムスタンプはJST。
- 未検出のHTML構造変化や少数件の抽出漏れまですべて検知できる保証はない。

## テスト

```sh
python3 -m unittest -v
```

学校コードの文字列保持、共有FQDN、設置区分重複、改称時のID維持、コード変更時の停止、
リンク削除/再掲載、Safe Links、ページ件数減少の停止、同一入力でマスターが変わらないことなどを確認する。

## 出典

- 文部科学省「教育」: https://www.mext.go.jp/b_menu/link/1294885.htm
- 文部科学省「学校コード」: https://www.mext.go.jp/b_menu/toukei/mext_01087.html
- 2026-05-01時点の学校コード確定版（2026-12-25公開）:
  https://www.mext.go.jp/content/20261225-mxt_chousa01-000011635_6.csv
- 初期3 JSON: ユーザー提供の2026-05-15取得データ。原本はバイト単位で無変更。

公開前に原資料の利用条件と、観測データのライセンス・帰属表示を確認すること。
