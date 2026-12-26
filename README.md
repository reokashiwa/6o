# 6O — IPv6 Observatory

公開DNSの定点観測に基づくIPv6対応状況の調査・記録・可視化を行うプロジェクトです。

**観測結果: [6O / Japan University IPv6 Observatory](https://reokashiwa.github.io/6o/)**

## 背景と目的

日本の大学では、どの程度IPv6によるサービスの提供が進んでいるのでしょうか。また、IPv6への対応はどのように進み、どのような変化を経ているのでしょうか。6Oは、こうした問いに対する定量的な議論の材料を得るため、日本の大学の公式Webサイト、DNSコンテンツサーバ、受信用メールサーバを対象として、公開DNSに現れるIPv6アドレスを継続的に観測することから始まりました。

大学等のIPv6利用状況に関する先行研究として、小林らによる[「2017年度におけるIPv6の大学等による利用状況」](https://axies.jp/_files/report/publications/papers/papers2017/FC3-1.pdf)があります。6Oは、このような調査を継続的な観測へと発展させ、IPv6アドレスの有無だけでなく、外部サービスの利用と関係するDNSの構成や、その経時的な変化を追跡することを目的としています。たとえば、大学の公式WebサイトがIPv6アドレスを持つCDNを介して公開されている場合と、大学のネットワーク上でIPv6によるサービスが提供されている場合とでは、その意味合いは異なります。一方、外部サービスを利用しているという理由で、IPv6によるサービス提供の可能性を集計から除外することも適切ではありません。そこで、IPv6アドレスの観測結果と、DNS上の名前空間の関係を別々に記録します。観測の仕組み自体は大学に特化したものではありません。観測対象となる組織とドメインの一覧を用意することで、金融機関、自治体、企業など、ほかの組織群にも適用できます。

なお、現時点での観測は公開DNSに限定しています。AAAAレコードを観測したことは、実際にIPv6で通信できることや、その組織のネットワーク全体がIPv6に対応していることを意味しません。

## 観測結果の閲覧

[公開ダッシュボード](https://reokashiwa.github.io/6o/)では、以下の情報を閲覧できます。

- 組織に紐付けられたWebサイトのURLのホスト名（以下、Web）、NSレコードおよびMXレコードが示すホスト名（以下、それぞれNS、MX）のIPv6アドレス観測率と、設置区分別の集計- 観測率の時系列推移と、前回観測からの変化
- 組織のドメイン外に現れる名前空間の集計
- 大学ごとの観測結果、IPアドレス、NS・MXのターゲット、CNAMEの連鎖
- 大学名、組織ID、ドメイン名等による検索、絞り込み、一覧のCSV出力

公開ダッシュボードだけでなく、元となる観測データとその履歴も、このGitリポジトリから取得できます。

### 観測対象と初回観測

2026年12月26日時点の大学マスターには826組織の情報があり、そのうち822組織を観測対象としています。公式WebサイトのFQDNは重複を除いて815種類です。同日の初回観測結果は以下のとおりです。

| 設置区分 | 観測対象数 | Web | NS | MX |
| --- | ---: | ---: | ---: | ---: |
| 国立 | 85 | 16 / 85 (18.82%) | 71 / 85 (83.53%) | 50 / 82 (60.98%) |
| 公立 | 102 | 5 / 102 (4.90%) | 70 / 101 (69.31%) | 71 / 100 (71.00%) |
| 私立 | 635 | 54 / 634 (8.52%) | 430 / 633 (67.93%) | 435 / 633 (68.72%) |
| 全体 | 822 | 75 / 821 (9.14%) | 571 / 819 (69.72%) | 556 / 815 (68.22%) |

各サービスの分母はIPv6アドレスの有無を判定できた組織数です。判定不能、対象未確定、Null MXなどは分母に含めていません。分母の違いや指標の定義については後述します。この表は観測開始時点の記録であり、最新の観測結果はダッシュボードを参照してください。

## 観測方法

### 観測するサービスとDNSレコード

各組織について、Web、DNS、受信用メールの三つのサービスを観測対象とします。各サービスのDNS問い合わせ対象と、観測結果として記録する情報を以下の表に示します。

| サービス | 問い合わせ対象 | 記録する情報 |
| --- | --- | --- |
| Web | 公式WebサイトのURLから抽出したFQDN | A・AAAAレコード、応答から得られるCNAMEの連鎖とDNAME、最終的なcanonical name |
| NS | 観測対象のDNSドメイン | NSレコードに列挙されたすべてのターゲットと、それぞれのA・AAAAレコード |
| MX | 観測対象のメールドメイン | MXレコードのpreferenceとすべてのターゲット、それぞれのA・AAAAレコード |

NS・MXについては、WebサイトのFQDNからPublic Suffix List (PSL) に基づいて登録可能ドメインを求め、既定の観測対象とします。公式Webサイトが自治体や学校法人などの共有ドメインの下にある場合には、機械的な推定を行わず、観測対象を個別に指定できるようにしています。NS・MXのターゲットについても、IPv4アドレスのみを持つものを含めて記録します。また、MXレコードが存在しない場合のimplicit MX ([RFC 5321](https://www.rfc-editor.org/rfc/rfc5321)) と、受信メールサービスが存在しないことを明示するNull MX ([RFC 7505](https://www.rfc-editor.org/rfc/rfc7505)) を区別します。

### IPv6アドレスの観測結果

Web・NS・MXそれぞれについて、以下の状態を記録します。

| 状態 | 意味 |
| --- | --- |
| `present` | 少なくとも一つの対象AAAAレコードを観測した。 |
| `absent` | DNSの正常応答または否定応答から、対象AAAAレコードが観測されないことを判定できた。 |
| `unknown` | タイムアウト、SERVFAILなどの問い合わせ失敗により、有無を判定できなかった。 |
| `not_configured` | 観測先が指定されていない。 |
| `not_applicable` | Null MXが設定されており、受信メールサービスがないことが明示されている。 |

NS・MXの場合、複数のターゲットのうち一つでもAAAAレコードが観測されれば `present` となります。全ターゲットにIPv6アドレスが設定されていることを意味するものではありません。また、AAAAレコードを観測できたターゲットが一つもなく、問い合わせに失敗したターゲットがある場合は `unknown` となります。

IPv6アドレス観測率は次式により算出します。

    present / (present + absent) × 100 [%]

`unknown` をIPv6非対応として集計することはありません。各状態の件数も保存しているため、全観測対象を分母とした集計も可能です。個別のDNS問い合わせについては、レコードを取得できた `ANSWER`、目的のレコードがない `NODATA`、名前が存在しない `NXDOMAIN`、各種の問い合わせ失敗を区別して記録します。

### 名前空間の関係

公式WebサイトのFQDN、NS・MXのターゲット、および観測されたCNAMEの転送先について、参照ドメインとの名前空間上の関係と、登録可能ドメインを記録します。NS・MXでは実際に問い合わせたドメインを、Webでは掲載FQDNの登録可能ドメインを参照ドメインとします。例えば、観測対象が `example.ac.jp` である場合、`ns1.example.ac.jp` は `in_domain`、`ns1.example.net` は `out_of_domain` です。単純な文字列の部分一致ではなく、DNSのラベル境界を考慮して判定します。

NS・MXについては、AAAAレコードを観測したターゲットの名前空間に基づき、次の区分でも集計します。

- `in_domain`: ドメイン内のみ
- `out_of_domain`: ドメイン外のみ
- `mixed`: ドメイン内とドメイン外の双方

これらはあくまでDNS上の名前空間の関係です。ドメイン内にあることは自組織による運用を保証せず、ドメイン外にあることも外部委託の証明にはなりません。CDNやクラウドサービスなどの利用状況を分析する上での手がかりとして用います。

### 変化の検出

観測対象には永続的な組織IDを用い、前回と今回の観測結果を比較します。主なイベントは以下のとおりです。

| イベント | 意味 |
| --- | --- |
| `ipv6_gained` | 同じ観測先について `absent` から `present` へ変化した。 |
| `ipv6_lost` | 同じ観測先について `present` から `absent` へ変化した。 |
| `resolution_failed` / `resolution_recovered` | 判定不能になった、または判定不能な状態から復帰した。 |
| `address_changed` | 同じ名前・レコード種別のA・AAAAレコードの集合が変化した。 |
| `ns_changed` / `mx_changed` | NS・MXレコードの集合が変化した。 |
| `cname_changed` / `dname_changed` | 観測されたエイリアス構成が変化した。 |
| `scope_changed` | IPv6アドレスを観測したNS・MXターゲットの名前空間区分が変化した。 |
| `external_domains_changed` | 観測された外部ドメインの集合が変化した。 |
| `entity_added` / `entity_removed` | 組織が観測対象に加わった、または外れた。 |
| `service_target_changed` | 観測対象のFQDN・ドメインが変化した。 |

大学の新設や廃止、観測対象の変更と、同じ観測先でのIPv6アドレスの出現・消失とを区別します。また、問い合わせ失敗をレコードの削除として扱うことはありません。比較は隣接する二つの観測結果の間で行います。たとえば `present → unknown → absent` の場合は、判定不能への遷移とその復帰が記録され、直接の `ipv6_lost` とはなりません。一つのDNSの変化から複数のイベントが発生することがあり、同じDNSターゲットを共有する複数組織にも影響するため、イベント数と変化が観測された組織数とは区別します。

### 観測の制約

- 再帰リゾルバを通じた観測であり、権威DNSサーバの設定内容を直接調査するものではありません。
- DNSへの問い合わせに用いたIPプロトコルと、応答に含まれるIPアドレスの種類は別のものです。
- DNS応答は、再帰リゾルバのキャッシュ、観測時刻・地点、CDN、負荷分散などにより変化し得ます。アドレスの増減が直ちに組織による設定変更を意味するわけではありません。
- CNAME・DNAMEはA・AAAA問い合わせの応答に現れる範囲を記録します。応答に現れないCNAME flatteningなどは検出できません。
- WebへのHTTP(S)接続、権威DNSサーバへのIPv6での問い合わせ、メールのSMTP接続、学内ネットワークのIPv6対応状況などは、現在の計測対象ではありません。
- 観測地点やリゾルバが異なる場合には、同じドメインでも結果が異なる可能性があります。

## システム構成

```text
文部科学省の大学リンク集・学校コード
    │ jpu_scraper.py
    ▼
data/universities.json  ← 手動確認・補正 (data/overrides.json)
    │ dns_scanner.py
    ▼
data/observations.json + data/last_scan.json
    │ dns_diff.py  ← 前回の観測結果 (Git)
    ▼
data/changes.json
    │ build_dashboard.py  ← 観測履歴 (Git)
    ▼
docs/data/
    │ Git commit / push
    ▼
GitHub Pages
```

| プログラム | 役割 |
| --- | --- |
| [jpu_scraper.py](jpu_scraper.py) | 大学情報の取得、学校コードとの照合、永続IDを維持した大学マスターの更新 |
| [dns_scanner.py](dns_scanner.py) | DNSの問い合わせと観測結果の保存 |
| [dns_diff.py](dns_diff.py) | 二つの観測結果の比較とイベントの生成 |
| [build_dashboard.py](build_dashboard.py) | Git履歴を含む観測データからダッシュボード用JSONを生成 |
| [daily_observe.py](daily_observe.py) | 日次観測、差分生成、公開データ生成、Gitへの保存を一連の処理として実行 |
| [install_launchagent.py](install_launchagent.py) | macOSで日次観測を起動するLaunchAgentの設定ファイルを生成 |

公開ダッシュボードは静的なHTML・CSS・JavaScriptで構成され、外部のAPIやJavaScriptライブラリ、npmによるビルドを必要としません。

## 動作環境とインストール

- macOS / Linux（自動起動用のLaunchAgentはmacOSのみ）
- Python 3.12以降（Python 3.14での動作実績あり）
- SHA-256形式のリポジトリに対応したGit

```sh
git clone https://github.com/reokashiwa/6o.git
cd 6o
git rev-parse --show-object-format

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dns-scanner.txt
```

本リポジトリのオブジェクト形式はSHA-256です。cloneやGit操作に失敗する場合は、使用しているGitのバージョンと、この形式への対応状況を確認してください。

## DNS観測の実行

### 動作確認

取得したリポジトリには、大学マスターと公開済みの観測結果が含まれています。まず、観測対象の確認を行います。この処理ではDNS問い合わせを発行しません。

```sh
.venv/bin/python dns_scanner.py -i data/universities.json --plan
```

一部の大学を対象として、実際にDNS問い合わせを行うこともできます。以下の例では、永続ID順の最初の3大学を観測します。`--dry-run` により観測ファイルは更新されません。

```sh
.venv/bin/python dns_scanner.py \
    -i data/universities.json --limit 3 --dry-run
```

### 全対象の観測

公開済みデータと自身の計測結果を混同しないよう、独自の観測では出力先と観測地点を表すタグを分けることを推奨します。

```sh
mkdir -p local-observation

.venv/bin/python dns_scanner.py \
    -i data/universities.json \
    --tag "local-observation" \
    -o local-observation/observations.json \
    --report local-observation/last_scan.json
```

`jq` がインストールされていれば、集計結果を次のように表示できます。

```sh
jq '.statistics' local-observation/last_scan.json
```

通常はシステムに設定された再帰リゾルバを利用します。観測用リゾルバの指定には `--resolver` を使用します。既定では一意の論理的なDNS問い合わせの開始間隔を0.1秒以上とし、同一の名前・レコード種別への問い合わせ結果は一回の観測内で再利用します。初回の全対象観測では約14分を要しました。継続観測ではリゾルバ、観測地点、タグ、ライブラリのバージョンなどを揃えることが重要です。同じ出力先を再利用する場合は、前回のファイルを保存してから次の観測を行ってください。

### 大学以外を対象とした観測

入力JSONは、大学マスターに限りません。例えば、以下のような形式で組織ID、名称、分類、観測対象を指定できます。

```json
{
  "entities": {
    "org-001": {
      "name": "Example Organization",
      "category": "organization",
      "observation_eligible": true,
      "targets": {
        "web_fqdn": "www.example.com",
        "ns_domain": "example.com",
        "mx_domain": "example.com",
        "domain_policy": "manual_required"
      }
    }
  }
}
```

`domain_policy` を `derive_from_web` とすると、明示指定されていないNS・MXの観測対象をWeb FQDNの登録可能ドメインから推定します。`manual_required` では、明示指定されていないNS・MXは観測しません。旧形式の「名称とFQDNの組み合わせ」からなるJSONにも対応しますが、その場合は名称が識別子となるため、経時的な観測には永続IDを持つ形式を推奨します。DNSスキャナと差分生成は汎用入力に対応しています。公開中のダッシュボードは日本の大学の観測に合わせて構成しているため、ほかの分野で公開する際には表示や集計区分を適宜変更してください。入力形式、観測パラメータ、出力の詳細は[DNSスキャナの仕様](README-dns-scanner.md)を参照してください。

## 大学マスターの作成と更新

### 情報源

文部科学省のWebサイトの「[文部科学省の紹介 > 関係機関リンク集 > 教育](https://www.mext.go.jp/b_menu/link/1294885.htm)」に掲載されている国立大学法人、公立大学、私立大学等の名称と公式WebサイトのURLを、2026年5月15日に取得した結果を起点としています。各組織に本プロジェクト固有の永続的な組織IDを付番した上で、2026年12月26日に取得したリンク集および文部科学省が公開する[学校コード](https://www.mext.go.jp/b_menu/toukei/mext_01087.html)の、[2026年5月1日時点の確定版（2026年12月25日公開）](https://www.mext.go.jp/content/20261225-mxt_chousa01-000011635_6.csv)との照合を行いました。自動照合で解消できなかった25件については個別に調査し、名称変更13件、統合・一体運営に関する4件の情報を反映するとともに、新設大学8校の公式WebサイトのURLを補完しました。

大学マスターは月に一度程度の更新を予定しています。大学情報の更新頻度と、DNSの観測頻度は独立しています。

### 更新手順

文部科学省のリンク集にある国立・公立・私立の各ページ（私立大学については9地区）と、別掲されている放送大学の情報を取得します。また、学校コードの公開ページから大学等に対応する最新のCSVを探し、取得した大学情報と照合します。

```sh
.venv/bin/python jpu_scraper.py --all --dry-run
```

更新候補に問題がなければ、次のコマンドで大学マスターを更新します。

```sh
.venv/bin/python jpu_scraper.py --all
```

更新後は差分と要確認項目を確認してください。正当な変更であることを確認できたものをGitで管理します。自動観測ジョブの実行中には更新しないでください。既存の大学マスターを削除して作り直すと、過去の観測と異なる組織IDが付与される可能性があります。継続観測では既存のマスターを引き継いで更新することが重要です。

<details>
<summary>大学マスターの詳細仕様と例外処理</summary>

#### 組織の識別と掲載状態

大学マスター（`schema_version`、`page_counts`、`universities`、`id_redirects`）では、`jpnu-000001` 形式の永続IDをキーとし、学校コードは属性として保存します。学校コードは13文字の文字列として扱います。名称変更の場合にも、学校コードや確認済みの同一性に基づき、可能な限り既存のIDを維持します。学校コードの履歴、掲載URL、設置区分、地区、初出日、掲載状態等を保持します。異なる大学が同じFQDNを利用していても、同じ組織であるとはみなしません。照合には学校コードまたは一意な正規化済み名称を用います。学校コードが変更されたときは、CSVに同名の移行先が明示されている場合を除き、手動の確認を求めます。類似した名称に基づく推測で同一性を確定することはありません。重複IDを確認して統合する場合は `id_redirects` にその対応を保存し、旧IDを再利用しません。リンク集から削除された組織もマスターに残し、最初に未掲載を確認した日を `unlisted_since` に記録します。学校コード未照合の掲載組織も保持します。`listed:false` はリンク集から取得できなかったことを示すものであり、閉学を意味しません。学校コードCSVで廃止年月日のない本校も、それだけで現存が確認されたとはみなしません。観測対象の選択には `observation_eligible` を使います。掲載リンクまたは確認済みの公式サイトがあり、Web FQDNが確定していて、明示的な廃止・統合や一体運営の前身校としての除外条件に該当しない組織を対象とします。

#### 掲載リンクと観測先

`mext.listings` に出典ページ、表示名称、URL、ホスト、設置区分、地区を保存します。Safe Links形式のリンクについては転送先を抽出し、ラッパーのホストも記録します。受信者情報やトラッキング情報となり得るクエリパラメータは保存対象から除きます。未掲載の新設大学の公式サイトを補完する場合にも、文部科学省のリンク集への掲載状態を書き換えません。`supplemental_website` にURL、根拠となるURL、確認日、学校コードを保存します。`targets.web_source` により、文科省リンク（`mext_link`）、公式サイトの補完（`official_website_supplement`）、個別指定（`manual_target_override`）を区別します。次回以降に文科省リンク集から単一のFQDNが確定できれば、その掲載情報を優先し、補完URLとの不一致を要確認事項として記録します。掲載情報が未確定の場合には確認済みの補完URLを用います。大学サイトへのHTTPアクセスや補完URLの自動再検証は行いません。NS・MXの観測先は `targets.ns_domain`、`targets.mx_domain` による個別指定が可能です。未指定の場合、`domain_policy:derive_from_web` ならDNSスキャナがWeb FQDNから推定し、`manual_required` なら観測先未確定として扱います。

#### 手動確認・補正

[**data/overrides.json**](data/overrides.json) に、自動照合では判断できない事項を記録します。

| キー | 用途 |
| --- | --- |
| `name_aliases` | リンク集の名称と学校コードCSVの名称との対応（NFKC正規化・空白除去） |
| `identity_by_school_code` | 学校コード変更等に伴う既存IDとの対応 |
| `targets` | 観測対象のFQDN、ドメイン、推定方針の個別設定 |
| `id_merges` | 確認済みの重複IDの統合（`--apply-id-merges` 指定時のみ実行） |
| `institution_history` | 改称・統合等の履歴とその出典 |
| `school_name_corrections` | 学校コードと原表記を特定した上での表示名称の補正 |
| `supplemental_websites` | 未掲載大学の公式サイトと確認根拠 |

2026年12月26日のレビューでは、旧名称と新名称の13件の対応を確認し、後から重複して付与されたIDを旧来のIDへ統合しました。学校コードCSVの「開志創造?学」は原表記を保持し、表示名称を「開志創造大学」に補正しています。九州芸術工科大学と桃山学院教育大学は統合を確認した上で観測対象から除外しています。大阪市立大学と大阪府立大学については、大阪公立大学の開学（2022年）に先立つ2019年の法人統合と、旧大学が在学生のために存続することを区別し、一体運営の前身校として別個のDNS集計を行いません。福岡国際音楽大学は学校法人のドメイン下にWebサイトを持つため、NS・MXの観測先を自動推定しません。

#### 更新時の安全策

- 全ページの取得、見出し・地区・件数、前回件数との比較を確認します。既定でページごとの件数が前回比10%を超えて減少した場合、大学マスターの更新を中止します。正当な大幅変更の場合は `--dry-run` で確認してから `--max-drop` を調整できます。
- HTTPエラー時は再試行し、取得失敗、CSVの列構成不一致、学校コード・IDの衝突などを検出した場合は非ゼロで終了します。
- ファイルの書き換えは個別に原子的に行いますが、マスターと更新報告を一体としたトランザクションではありません。同時実行を避け、すべての処理が成功した結果をコミットしてください。
- 上記の検査によって、HTML構造の変化や少数件の抽出漏れをすべて検知できるわけではありません。

#### アーカイブした学校コードCSVの利用

学校コードCSVの自動取得の代わりに、保存済みのCSVとその取得元を指定することができます（リンク集の取得にはネットワーク接続が必要です）。

```sh
.venv/bin/python jpu_scraper.py --all \
    --school-codes data/school_codes/2026-05-01_final.csv \
    --school-codes-origin https://www.mext.go.jp/content/20261225-mxt_chousa01-000011635_6.csv
```

#### 個別ページの取得（旧来のJSON形式）

文部科学省の個別ページを取得し、大学名とFQDNの組み合わせを出力することもできます。既定では出力先を置き換え、複数ページの結果を同じファイルへ追記するときは `--append` を指定します。

```sh
.venv/bin/python jpu_scraper.py \
    -s https://www.mext.go.jp/b_menu/link/daigaku1.htm \
    -o national_university.json
```

この方式は既存の永続ID付き大学マスターを更新するものではありません。

#### 初期マスターの照合と移行履歴

初回のマスター作成・レビューに用いたデータは `data/archive/` 以下に保存しています。現在のマスターには以下の移行を適用済みなので、通常の利用時に再実行する必要はありません。

v1からv2へは、確認済みの重複IDを統合し、名称変更を反映しました。

v2からv3へは、新設大学の公式サイト補完および前身校の扱いを反映しました。旧マスターに移行を適用する場合は、まずファイルをバックアップし、対応する `overrides.json` を確認してください。独自の補正設定がある場合は失わないようマージします。

```sh
# v1 → v2 の照合とID統合の事前確認
.venv/bin/python jpu_scraper.py --reconcile-existing \
    --apply-id-merges --dry-run \
    --school-codes data/school_codes/2026-05-01_final.csv

# v2 → v3 の照合の事前確認
.venv/bin/python jpu_scraper.py --reconcile-existing --dry-run \
    --school-codes data/school_codes/2026-05-01_final.csv
```

内容を確認した後、各コマンドの `--dry-run` を外すことで移行を適用できます。`--reconcile-existing` は保存済みのリンク情報を再照合するもので、新たなクロールは行いません。

既存IDを再現するには対応するレビュー前マスターを使用します。IDを指定した補正設定は元のID空間を前提としており、学校コード、名称、掲載状態が一致しない移行は中止します。5月の旧形式JSONからマスターを新規作成する場合は、既存IDを個別指定していない補正設定を用いる必要があります。

</details>

## 観測結果の保存と履歴の利用

### 主なデータファイル

| ファイル | 内容 |
| --- | --- |
| [data/universities.json](data/universities.json) | 永続IDをキーとした大学マスター |
| [data/overrides.json](data/overrides.json) | 大学情報の手動確認・補正 |
| [data/last_scrape.json](data/last_scrape.json) | マスター更新時の情報源、日時、件数、差分、要確認項目 |
| [data/observations.json](data/observations.json) | 最新のDNS観測スナップショット |
| [data/last_scan.json](data/last_scan.json) | 計測日時、計測条件、問い合わせ結果の詳細、集計、スナップショットのSHA-256 |
| [data/changes.json](data/changes.json) | 前回から今回の観測までに検出した変化 |
| [docs/data/](docs/data/) | 公開ダッシュボード用の集計・履歴・イベント詳細 |

観測スナップショットには観測日時やTTLなど、毎回変動するメタデータを含めず、順序に意味を持たないレコード集合はソートした上で保存します。これにより、同じ観測結果を得た日の不要な差分を抑制できます。一方、CNAMEの連鎖など順序に意味があるデータの順序は保存します。観測条件と問い合わせごとの詳細は別ファイルに保存します。記録されたSHA-256を用いて、観測スナップショットと計測報告の対応を検証できます。TTLは再帰リゾルバから得た値であり、権威DNSの設定TTLと同じとは限りません。

<details>
<summary>大学マスターの作成・更新に関するアーカイブ</summary>

| ファイルまたはディレクトリ | 内容 |
| --- | --- |
| [data/archive/2026-05-15/](data/archive/2026-05-15/) | 2026年5月15日に取得した三つのJSONの原本（無加工）、初期マスター、照合結果 |
| [data/school_codes/2026-05-01_final.csv](data/school_codes/2026-05-01_final.csv) | 学校コード確定版のCSV原本（CP932） |
| [data/initial_review_2026-12-26.csv](data/initial_review_2026-12-26.csv) | 初回の要確認レコード一覧 |
| [data/review_2026-12-26.csv](data/review_2026-12-26.csv) | 同一性レビュー後の要確認レコード一覧 |
| [data/archive/2026-12-26-pre-review/](data/archive/2026-12-26-pre-review/) | ID統合前のマスターとクロール報告 |
| [data/identity_review_report_2026-12-26.json](data/identity_review_report_2026-12-26.json) | 名称変更・ID転送のレビュー結果 |
| [data/archive/2026-12-26-pre-supplement/](data/archive/2026-12-26-pre-supplement/) | 公式サイト補完前のマスター、クロール報告、補正設定 |
| [data/supplement_review_report_2026-12-26.json](data/supplement_review_report_2026-12-26.json) | 公式サイト補完と前身校に関するレビュー結果 |

</details>

### 履歴の取得

日付ごとの観測結果はGitのコミットとして保存します。観測結果の変化を追跡するには、Gitの履歴を利用できます。

```sh
git log -- data/last_scan.json
git log -p -- data/universities.json
```

過去の観測結果を取得するときは、対象とする観測日のコミットIDを上の履歴などから確認し、次の形式で指定します。

```sh
git show COMMIT:data/observations.json
git show COMMIT:data/last_scan.json
git show COMMIT:data/changes.json
```

`COMMIT` は実際のコミットIDに置き換えてください。観測結果以外の変更もコミットされるため、単に `HEAD~1` が前回観測を指すとは限りません。たとえば、直近の比較でIPv6アドレスが新たに観測された組織とサービスは、次のように抽出できます。

```sh
jq -r '.events[] | select(.type == "ipv6_gained") |
    [.entity_id, .name, .service] | @tsv' data/changes.json
```

差分の定義と任意の二つの観測結果を比較する方法については、[DNS差分生成の仕様](README-dns-diff.md)を参照してください。

### ダッシュボードの再生成と閲覧

```sh
.venv/bin/python build_dashboard.py
.venv/bin/python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

ブラウザで [http://127.0.0.1:8000/](http://127.0.0.1:8000/) を開くとダッシュボードを閲覧できます。HTTPサーバは Ctrl+C で終了できます。すでに生成されている公開データを閲覧するだけであれば、再生成は不要です。ダッシュボードには既定で最大365観測日分の集計結果と、直近30観測日分のイベント詳細を掲載します。観測できなかった日は補間しません。同日に複数の観測が保存されている場合は、その日の最終観測を使用します。また、観測プロファイルの異なる履歴は時系列集計から除外します。古い観測もGit履歴には残ります。生成方法やGitHub Pagesの公開設定については、[ダッシュボードの仕様](README-pages.md)を参照してください。

## 継続観測と運用

### 手動での更新

本プロジェクトの公開観測では、新しい観測結果をGitにコミットする前に、前回との差分とダッシュボード用データを生成します。

```sh
.venv/bin/python dns_scanner.py -i data/universities.json --tag "6o-main" &&
.venv/bin/python dns_diff.py --previous-ref HEAD &&
.venv/bin/python build_dashboard.py
```

すべて成功し、観測品質と差分の内容に問題がないことを確認してから、以下のファイルを同じコミットに保存します。

```sh
git add data/observations.json data/last_scan.json data/changes.json docs/data
git commit -m "Update daily DNS observation"
git push
```

これは公開観測を管理するための手順です。独立した観測では前述のように出力先を分けてください。自分のリポジトリへの書き込み権限と、整合した既存の観測条件が必要です。

### 日次観測

本プロジェクトでは2026年12月26日にmacOSのLaunchAgentを設定し、毎日午前5時（JST）にDNS観測を行うようにしています。大学マスターの月次更新は現時点ではこのジョブに含めていません。日次観測は `daily_observe.py` により実施します。一時的なGit worktreeで観測・差分生成・公開データ生成を行い、すべて成功した結果をコミットしてからmainブランチに反映します。Gitへのpushに失敗した場合には再試行し、失敗が継続しても観測コミットをローカルに保存します。次回起動時にはその未送信コミットのpushを優先します。管理者は次のコマンドにより、観測を開始せずに事前診断を実行できます。

```sh
.venv/bin/python daily_observe.py --check
```

LaunchAgentの設定、ログ、再試行、障害復旧については、[日次観測の運用手順](README-launchagent.md)を参照してください。電源断、ログアウト、ネットワーク障害等によって観測されない日が生じる可能性があります。そのような欠測も、観測の記録として扱います。

### 観測品質と安全策

DNS問い合わせの失敗率が既定の閾値（25%）を超えた場合には、新しい観測スナップショットを採用しません。問い合わせ失敗率は、一意の論理問い合わせのうち成功応答・否定応答以外の結果となった割合です。閾値以下であっても個別の判定不能は記録します。差分生成では観測スナップショットのSHA-256、計測条件、対象集合、観測日時等を確認し、不整合な比較を既定で拒否します。公開データ生成でも最新の観測結果、集計、差分が同じ観測に対応していることを検証します。問い合わせの制約や計測条件は、比較可能性を維持する上で重要です。意図せず観測プロファイルを変更した場合や多数の観測対象が変化した場合に、安全策を安易に解除しないでください。計測報告にはリゾルバのアドレスや観測地点を表すタグも記録されます。ダッシュボード用データには含めませんが、Gitリポジトリを公開する場合は計測報告も公開されるため、公開して差し支えない情報かを確認してください。

## テスト

```sh
.venv/bin/python -m unittest discover -v
```

大学情報の照合・IDの維持、DNS応答の解釈、観測結果の安定性、差分生成、Git履歴の利用、劣化観測の保存防止、日次ジョブの失敗・復旧などを検証します。日次ジョブのテストには一時的なGitリポジトリとローカルのリモートリポジトリを用いるものがあります。テストの過程で意図的にpushを拒否し、再試行と復旧を検証する場合があるため、テスト全体の終了結果を確認してください。

## 参考文献・情報源

- 小林貴之、鈴田伊知郎、前野譲二、近堂徹、北口善明: [2017年度におけるIPv6の大学等による利用状況](https://axies.jp/_files/report/publications/papers/papers2017/FC3-1.pdf)、大学ICT推進協議会2017年度年次大会、2017年。
- 文部科学省: [関係機関リンク集 — 教育](https://www.mext.go.jp/b_menu/link/1294885.htm)
- 文部科学省: [学校コード](https://www.mext.go.jp/b_menu/toukei/mext_01087.html)
- [Public Suffix List](https://publicsuffix.org/)
- [RFC 5321 — Simple Mail Transfer Protocol](https://www.rfc-editor.org/rfc/rfc5321)
- [RFC 7505 — A "Null MX" No Service Resource Record for Domains That Accept No Mail](https://www.rfc-editor.org/rfc/rfc7505)

## フィードバック

大学情報や観測先に関する誤り、観測・集計方法に関する問題などがあれば、[GitHub Issues](https://github.com/reokashiwa/6o/issues)にてお知らせください。対象となる組織IDや該当する観測日、訂正の根拠を添えていただけると助かります。研究などで観測結果を参照する場合は、観測日と対応するコミットID（または観測スナップショットのSHA-256）を併記することを推奨します。元資料を利用する際は、各情報源の利用条件を確認してください。
