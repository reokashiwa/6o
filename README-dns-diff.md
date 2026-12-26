# 6O — DNS observation diff

`dns_diff.py` は、`dns_scanner.py` v1.0.0 の観測スナップショット
（schema_version 1）を2つ比較し、GitHub Pages等から利用できる
`data/changes.json` を生成します。DNSへの再問い合わせはしません。
Python標準ライブラリのみ使用します。Python 3.12.16、Git 2.56.1で
オフラインテスト済みです。Python 3.14でも動作する想定です。

## 導入と実行

リポジトリルートに3ファイルを置きます。

```sh
.venv/bin/python -m unittest -v test_dns_diff.py

# 初回の動作確認: コミット済み観測と作業ツリーを照合
.venv/bin/python dns_diff.py --previous-ref HEAD --dry-run

# JSONを書き出す
.venv/bin/python dns_diff.py --previous-ref HEAD
jq '.summary' data/changes.json
```

初回観測結果をすでにコミットしており、再観測していなければ
events=0 が正しい結果です。0件でもJSONを生成します。

以降は **新しい観測をコミットする前に** 比較してください。

```sh
.venv/bin/python dns_scanner.py -i data/universities.json --tag "6o-main" &&
.venv/bin/python dns_diff.py --previous-ref HEAD &&
git add data/observations.json data/last_scan.json data/changes.json &&
git commit -m "Update DNS observation"
```

pushする前には集計、warnings、変更イベントを確認してください。
上の && は前段が失敗した場合に後段を実行しないためのものです。
初回はコード3ファイルも別途git addしてください。

既定の比較対象:

- 前回: GitのHEADの `data/observations.json` と `data/last_scan.json`
- 今回: 作業ツリーの `data/observations.json` と `data/last_scan.json`
- 出力: 作業ツリーの `data/changes.json`

Gitのハッシュ長を仮定していないのでSHA-1/SHA-256両方に対応します。
すでに今回の観測をコミットしてしまった場合は、前回観測のコミットを
`--previous-ref <commit>` で指定します。HEAD~1 が必ず前回観測とは限りません。
履歴は `git log -- data/last_scan.json` などで確認できます。

任意の手元のファイルを比較する場合:

```sh
.venv/bin/python dns_diff.py \
  --previous /tmp/yesterday.json --previous-report /tmp/yesterday-scan.json \
  --current /tmp/today.json --current-report /tmp/today-scan.json \
  -o /tmp/changes.json
```

レポートがない実験・旧データは `--allow-unverified` を指定すると比較可能です。
警告が残り、時刻はnullになります。これは本番の運用には非推奨です。

## 判定ポリシー

比較の主キーは永続entity ID。名前や配列順を識別子に使いません。
Web/NS/MXごとに同じ観測対象FQDN/ドメインを比較します。

| type | group | 内容 |
|---|---|---|
| ipv6_gained | ipv6 | absent → present |
| ipv6_lost | ipv6 | present → absent |
| ipv6_status_changed | configuration | 上記以外の確定状態間の変化（Null MX等） |
| resolution_failed | observation | サービスのIPv6判定がunknownになった |
| resolution_recovered | observation | unknownから他状態に復帰した |
| scope_changed | configuration | 両方presentかつAAAA観測が完全なときのNS/MXの名前空間区分の変化 |
| scope_observation_changed | observation | 不完全なAAAA観測を含むscope変化 |
| query_failed / query_recovered / query_error_changed | observation | 個別問い合わせの失敗、復帰、エラー種別変更 |
| dns_status_changed | observation | ANSWER/NODATA/NXDOMAIN間の変化 |
| ns_changed / mx_changed | configuration | NS/MX RRsetの変化（MXはpreferenceとtargetの組） |
| mx_mode_changed | configuration | explicit/implicit/null_mx/nxdomainの変化 |
| address_changed | address | 同一QNAME・RR typeのA/AAAA RRsetの変化 |
| cname_changed / dname_changed | configuration | CNAME連鎖/RRset、DNAME RRsetの変化 |
| canonical_name_changed | configuration | 別のaliasイベントを伴わないcanonical nameの変化 |
| external_domains_changed | configuration | 観測された外部登録可能ドメイン集合の変化 |
| entity_added / entity_removed | inventory | 永続IDの観測対象への追加・除外 |
| entity_metadata_changed | inventory | name/category/domain_policyの変化 |
| service_target_changed | inventory | 観測先変更（このサービスはDNS差分を推定しない） |
| target_source_changed | inventory | 観測先の根拠変更 |

- `unknown` は「IPv6非対応」と扱いません。タイムアウトした問い合わせと
  正常・否定応答のレコード差分を比較しないため、タイムアウトによる偽の
  レコード削除イベントを防ぎます。
- `present → unknown → absent` は隣接観測だけを比較するので
  resolution_failed、resolution_recovered になります。過去の最後の確定状態との
  比較（last known good）はまだ実装していません。
- NS/MXのターゲットが増減すればns_changed/mx_changedになりますが、
  新規・消滅ターゲットのアドレスは以前と同一qnameの観測がないため比較しません。
- RRsetは集合として比較し、返答順序の違いは無視します。
  CNAME chainだけは連鎖順が意味を持つため順序を保持します。
- 外部ドメインは全ターゲット・観測されたCNAME先・canonical nameの
  out_of_domainの登録可能ドメイン（なければFQDN）を使います。
  両観測で当該サービスの問い合わせがすべて成功または否定応答だった場合のみ
  比較します。IPv6対応先に限定しません。経営主体・運用主体・クラウド事業者を
  同定したという意味ではありません。
- サービスの状態変化と、それを説明する具体的なDNSレベルの変化を両方記録します。
  1つの変更から複数イベントが生成される場合があります。共有DNS先の変化が
  複数大学のイベントになることもあります。イベント数と大学数は別の指標です。
- `configuration` は観測された名前・構成の差分という分類名であり、権威DNS側の
  設定変更を断定しません。CDN、負荷分散、キャッシュ、観測地点などの影響が
  あり得ます。IPv6アドレス広告と実際のIPv6到達性も別です。
- 同一ID・同一サービスに対する複数のqueryイベントはqname/rrtypeで区別します。
- 観測メタデータが malformed な場合や存在しない観測は推定で補いません。

## GitHub Pages向けJSON

出力のトップレベル:

- schema_version, diff_version
- previous, current: 各スナップショットのSHA-256、大学数、計測開始・終了時刻、
  tag、比較元Gitコミット（Gitから読んだ前回のみ）、レポート照合結果
- warnings: レポート未検証、観測プロファイルの違い等
- summary: 総イベント数、変化大学数、追加・除外数、イベント種別/グループ/
  サービス/設置区分別の件数、イベント種別ごとのユニーク大学数
- events: type、group、entity_id、name、category、service、before、after、
  必要に応じて qname、rrtype、added、removed 等

```sh
# 新たにIPv6の広告が観測された大学・サービス
jq -r '.events[] | select(.type=="ipv6_gained") |
    [.entity_id, .name, .service, .before, .after] | @tsv' data/changes.json

# Web/NS/MXのいずれかでIPv6広告が出現したユニーク大学数
jq '.summary.entities_by_type.ipv6_gained // 0' data/changes.json

# NS/MX/CNAME等の外部ドメイン変化
jq '.events[] | select(.type=="external_domains_changed")' data/changes.json

# DNS観測品質の変化
jq '.events[] | select(.group=="observation")' data/changes.json
```

`data/changes.json` は直近2スナップショット間のイベントのみ保持し、
日次コミットによるGit履歴から過去のイベントを復元できます。
GitHub Pagesで直近30日などのイベントを表示する場合は、別途Git履歴を集約した
公開用インデックスを生成します。本バージョンはその集約処理を含みません。

## 安全弁

- それぞれのlast_scan.jsonに記録されたsnapshot_sha256を実ファイルの
  SHA-256と照合。劣化観測、未保存、部分観測を拒否。
- レポートが揃わない場合は既定で拒否。明示オプションでも不一致や劣化は許可しない。
- 前回の対象集合との重複が90%未満なら拒否。真の大規模変更であることを確認して
  `--allow-cohort-change` で解除可能。
- tag、リゾルバ設定、依存ライブラリ、scanner_versionの違いは既定で拒否。
  意図的な変更は `--allow-profile-change` で比較できるが、警告を残す。
- レポートの終了時刻が逆転していたら拒否。
- 出力は原子的に置換し、エラー時は既存出力を更新しない。
  入力スナップショットやレポートの上書きも拒否する。
- 観測処理と比較処理を並行実行しないこと。
- 出力には問い合わせ時刻、リゾルバアドレス、TTL等の生テレメトリを含めない。
  公開前にはtagが公開可能であることも確認すること。

同じ入力と同じコミットを指定した比較結果はバイト単位で再現可能です。
