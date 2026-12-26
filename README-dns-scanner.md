# Project 6O — DNS scanner

IPv6の公開DNS上の広告状況と、A/AAAA、CNAME、NS、MXの構造を定点観測します。
SMTP、HTTP、DNSのIPv6実通信・到達性はこの段階では計測しません。

## 導入（macOS / Python 3.14）

このZIPは、すでに作成済みの `~/Documents/source/6o` に追加するファイルだけを収録しています。
既存の大学マスターやスクレイパーは上書きしません。

```sh
cd ~/Documents/source/6o
unzip ~/Downloads/6o-dns-scanner.zip
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dns-scanner.txt
.venv/bin/python -m unittest -v test_dns_scanner
```

既存の .venv を使用する場合は、作成を省略してPythonバージョンを確認する。
上記はvenvをactivateしなくても動くため、fishでも同様に実行できる。
`requirements-dns-scanner.txt` は実装時に検証した直接依存パッケージを固定している。

## 最初の計測

```sh
# 対象を確認するだけ（ネットワーク問い合わせなし）
.venv/bin/python dns_scanner.py -i data/universities.json --plan

# 3大学を試しに観測し、保存せずに集計だけ出力
.venv/bin/python dns_scanner.py -i data/universities.json --limit 3 --dry-run

# 3大学の詳細を一時ファイルに保存
.venv/bin/python dns_scanner.py -i data/universities.json --limit 3 \
  -o /tmp/6o-test-observations.json --report /tmp/6o-test-scan.json
jq '.results["jpnu-000001"]' /tmp/6o-test-observations.json

# 全対象の初回計測
.venv/bin/python dns_scanner.py -i data/universities.json --tag "6o-main"
```

指定した順ではなく、永続IDの昇順に逐次実行する。
通常はシステムの再帰リゾルバを使用する。観測地点・リゾルバの変更は結果に影響するので、
定点観測では同一の設定を推奨する。必要なら、管理者が利用を許可した再帰リゾルバのIPを指定する。

```sh
.venv/bin/python dns_scanner.py -i data/universities.json --resolver 192.0.2.53
```

上記IPは説明用の予約アドレスであり、実在のリゾルバに置き換えること。
`--resolver` は複数回指定可。 `--tcp` はTCP DNSを明示する。既定は通常UDPで、切り詰め応答などでTCPに切り替わり得る。
既定の最小問い合わせ開始間隔は0.1秒（一意の論理問い合わせは最大約10件/秒、再試行等の実パケット数とは異なる）。
タイムアウトは2秒、問い合わせlifetimeは4秒。 `--query-delay`, `--timeout`, `--lifetime` で調整可能。
全822大学は多数の名前への照会を行うため、初回は所要時間を計測して定期実行間隔を決める。

## 入力形式

1. 既存の6O大学マスター（schema_version=1、universitiesキー）。
   observation_eligible が true の行だけを対象とし、listed=false の補完大学も含める。
2. 汎用のID付きエンティティマスター：

```json
{
  "entities": {
    "bank-001": {
      "name": "Example Bank",
      "category": "bank",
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

3. 旧スクリプト形式（旧データ互換）：

```json
{"Example University": "www.example.ac.jp"}
```

旧形式では名称がIDになるので、継続観測には2の永続ID付き形式を推奨。
`web_fqdn`、`ns_domain`、`mx_domain` はそれぞれ個別指定・null可。
`domain_policy:derive_from_web` （汎用形式の既定）はNS/MX未指定時のみ
Web FQDNから登録可能ドメインを求めて照会する。
`manual_required` は明示指定のないNS/MXを照会しない。大学マスターの自治体ドメインと
学校法人ドメイン下の福岡国際音楽大学については、そのまま要確認にする。
PSLはtldextract同梱の固定スナップショット（ICANN部分のみ）を使用し、
実行時にネットワークから更新しない。登録可能ドメインは組織の所有権を証明するわけではない。

## 観測内容

- **Web**: A/AAAAの全アドレス、各問い合わせのCNAME連鎖（個別に保存、同一と仮定しない）、
  応答内の全CNAME/DNAME、最終canonical name、登録可能ドメイン、ドメイン内/外の分類。
- **NS**: NS RRset全体と全NSターゲットのA/AAAA。IPv4のみのターゲットも記録し、
  CNAME連鎖が見える場合は別フラグを記録。
- **MX**: MX RRset全体、preference、全ターゲットのA/AAAA。Null MX・MXなし（implicit MX）
  ・NXDOMAIN・照会失敗を分離する。implicit MX はRFC 5321に基づく名前解決の候補であり、
  SMTPが稼働しているという証拠ではない。Null MX はRFC 7505。
- A/AAAAに対する応答に含まれるCNAMEの連鎖を保存する。CNAME専用クエリを独立には発行しない。
  SERVFAIL等のため応答自体が得られない場合や回答に現れないCNAME flatteningは観測不能。
- `in_domain` / `out_of_domain` は参照ドメインとのDNSラベル境界に基づく一致（所有/運用主体ではない）。
  Webの参照先は掲載FQDNの登録可能ドメイン、NS/MXの参照先は実際の問い合わせドメイン。
- 同一の (qname, type) は1回の観測内で結果を再利用する。タイムアウトなどの失敗結果もこのキャッシュの対象。
  異なるレコード種の問い合わせ結果と異なる時点の応答は混同しない。

### DNS問い合わせ結果

`ANSWER`, `NODATA`（NOERRORで目的RRsetなし）, `NXDOMAIN`, `TIMEOUT`,
`SERVFAIL`, `REFUSED`, `NO_NAMESERVERS`, `ERROR` 等を区別する。
結果には rcode、canonical name、records、cname_chain、cname_records、dname_records を記録する。
NoNameservers例外にRCODEが含まれる場合は error_rcodes も記録する。

### サービスのIPv6指標

- `present`: Aとは独立に、対象AAAAレコードを少なくとも1個観測した。
- `absent`: AAAAがNODATA/NXDOMAIN、またはNS・MXの対象が観測上存在しない。
- `unknown`: 照会失敗等で有無を断定できない。NS/MXでは陽性ターゲットがなく、未確定のターゲットがあるとunknown。
- `not_applicable`: Null MX（受信メールサービスなしの明示）。
- `not_configured`: 観測先未指定。

NS/MXの `coverage` は全ターゲット数、陽性、陰性、未確定を保持する。
`ipv6_scope` は陽性のターゲットだけに基づく in_domain/out_of_domain/mixed/none/unknown。
一つでもAAAAを観測すれば present だが、全NS/MXがIPv6対応という意味ではない。
MXの明示レコードとimplicit MXは `mode` とレポート内の `explicit_present`, `implicit_present` によって分離。
旧版のNative/Cloud推定は引き継がない（事業者の分類は後処理で設計する）。
`present_pct_determinate` の分母は present+absent のみ。全対象を分母とする割合はレポートの entities から算出可能。

## 出力ファイルとGit管理

- `data/observations.json`: 安定した観測結果。永続IDごとの結果を `results` に保存する。
  IPアドレス、NS/MXターゲット、JSONキーはソート。CNAMEチェーンは順序が意味を持つため連鎖順を維持。
  TTL・観測日時・処理時間・リゾルバ情報を含めないため、同じレコードなら同じバイト列になる。
- `data/last_scan.json`: 開始/終了時刻、計測点ラベル、リゾルバ、入力SHA-256、観測候補SHA-256、
  依存ライブラリバージョン、集計、問い合わせごとの時刻・TTL・時間・エラー種別等。
  TTLは再帰キャッシュの残存値であり、権威DNSの設定TTLと同義ではない。
  公開前にリゾルバや計測点ラベルが公開してよい情報であるか確認すること。

初回は上書き後に結果を確認して手動コミットし、後日 cron/LaunchAgent 等で実行する。
成功した場合のみコミット・pushするのを推奨する。

```sh
git status --short
git add dns_scanner.py test_dns_scanner.py requirements-dns-scanner.txt README-dns-scanner.md
git add data/observations.json data/last_scan.json
git commit -m "Record first DNS observation"
```

毎日同じファイルを更新する設計なので、Gitの履歴から観測結果を復元可能。
観測されたアドレス変化にはCDN、ラウンドロビン、キャッシュ、観測地点などの要因が含まれ、必ずしも設定変更ではない。
失敗率（成功/負応答以外の一意問い合わせ数 / 全一意問い合わせ数）が25%を超える場合、
reportのみ保存して終了コード2とし、既存observations.jsonは書き換えない。
閾値は `--max-error-rate`、明示的に劣化観測を採用する場合は `--allow-degraded`。
この閾値は経験的な安全弁で、正常性を保証するものではない。
各ファイルは個別の原子的置換であり、複数ファイルのトランザクションではない。
reportの snapshot_sha256 と実ファイルのSHA-256を照合できる（degraded時は未保存の候補ハッシュ）。
並列実行を避けること。

`--id`, `--category`, `--limit` で一部だけ観測する場合は `--dry-run` または
明示的に別の -o と --report を指定する。既存スナップショットの対象集合が大幅に異なる場合も停止する。
観測対象の正当な変化を確認できた場合は `--force` で再実行できる。

## 検証

Python 3.12 + 固定依存関係で17テスト（実DNS wire形式の模擬応答、例外、実UDPループバック通信、
キャッシュ、安定JSON、劣化時上書き防止など）成功。6O v3実マスターのplan結果は822大学、815 Web FQDN、
809 NS/MX照会ドメイン、NS/MX未設定各2件。
実行環境から外部DNSサーバへの通信が遮断されたため、インターネット上のDNSに対する成功時実測は未検証。
失敗時にunknownとし、閾値超過で保存を停止することは実際に確認した。
MacのPython 3.14と実際の再帰リゾルバでは小規模試験を行ってから全体計測すること。

参考:
- dnspython: https://dnspython.readthedocs.io/
- tldextract: https://github.com/john-kurkowski/tldextract
- RFC 5321: https://www.rfc-editor.org/rfc/rfc5321
- RFC 7505: https://www.rfc-editor.org/rfc/rfc7505
