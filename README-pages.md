# 6O — GitHub Pages dashboard

6Oの日次DNS観測結果を公開するための静的Webサイトです。
HTML/CSS/JavaScriptのみで動作し、外部CDN、外部フォント、API、npmビルドは不要です。
既存の `dns_scanner.py` と `dns_diff.py` のスキーマ1を入力とします。

## 配置

リポジトリのルートにZIPを展開します。

```
6o/
  build_dashboard.py
  test_build_dashboard.py
  README-pages.md
  data/
    observations.json
    last_scan.json
    changes.json
  docs/
    .nojekyll
    index.html
    assets/
      style.css
      app.js
    data/
      dashboard.json              # ビルド時に生成
      updates/
        YYYY-MM-DD-<hash>.json    # ビルド時に生成
```

最初の3つのJSONは既存スクリプトの出力です。配布ZIPにサンプル・架空の観測データは
含まれていません。公開される観測値は手元のリポジトリから生成されます。

## ローカル動作確認

```sh
cd ~/Documents/source/6o
unzip ~/Downloads/6o-pages.zip

.venv/bin/python -m unittest -v test_build_dashboard.py
.venv/bin/python build_dashboard.py

.venv/bin/python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

ブラウザで http://127.0.0.1:8000/ を開きます。
HTTPサーバは Ctrl+C で終了できます。
`file://` で直接HTMLを開くとブラウザのfetch制限によりJSONを取得できない場合があります。

- 既に `dns_diff.py --previous-ref HEAD` が成功していれば、
  最初のビルドで初回観測のデータが表示されます。
- 1日分しかない場合も、グラフは1点を表示します。
- 生成時には観測・計測レポート・差分JSONが同じ観測に対応している必要があります。
  エラーが出た場合、観測ファイルをコミットする前の段階なら `dns_diff.py` を
  実行してから再ビルドしてください。すでにコミットされた観測については、
  正しい前回観測のコミットを指定して差分を生成します。
- `--no-git-history` を指定すると、Git履歴を参照せず最新観測のみ生成します。
  本番では通常指定しません。
- `--repository-url https://github.com/owner/repo` でサイト内のリポジトリリンクを
  変更できます。既定値は https://github.com/reokashiwa/6o です。

## GitHub Pagesで公開

ローカルで確認できたら既存のソースブランチにコミット・pushします。

```sh
git status --short
git add build_dashboard.py test_build_dashboard.py README-pages.md docs data/changes.json
git commit -m "Add 6O IPv6 Observatory dashboard"
git push
```

GitHubのリポジトリ **Settings → Pages → Build and deployment** で、
Source を **Deploy from a branch**、Branch を実際のブランチ（例: `main`）、
フォルダを **/docs** に指定して保存します。

既定のリポジトリ名が `reokashiwa/6o` なら通常公開URLは
https://reokashiwa.github.io/6o/ です。公開状況はPagesの設定画面またはActionsで確認します。
`.nojekyll` により、Jekyll変換を行わない静的ファイルとして公開します。
原データはリポジトリの `data/` に残し、Pagesには `docs/` の公開用データだけを配置します。

## 日次更新

**新しい観測結果をコミットする前に** 差分とサイトデータを生成します。

```sh
.venv/bin/python dns_scanner.py -i data/universities.json --tag "6o-main" &&
.venv/bin/python dns_diff.py --previous-ref HEAD &&
.venv/bin/python build_dashboard.py
```

すべて成功したら内容を確認し、同一コミットで保存します。

```sh
git add data/observations.json data/last_scan.json data/changes.json docs/data
git commit -m "Update daily DNS observation and dashboard"
git push
```

今後はこの手順をLaunchAgent等から実行する想定です。
失敗した処理がある場合はcommit/pushしないようにします。
並行実行は避けてください。出力ファイルの置換自体は原子的ですが、
複数のファイルの更新全体は単一トランザクションではありません。

## 表示と集計

- 822大学など、実際の対象数とDNS応答成功率（NODATA/NXDOMAINを含む）。
- Web、NS、MXのIPv6広告率。分母はpresent+absent（判定可能のみ）。
- 設置区分別、NS/MXのin_domain/mixed/out_of_domain（presentのみ）。
- 日別のIPv6広告率。選択区分・30日/90日/保持期間の全域を切替。
  欠測日を補間しません。
- 最新および直近30観測日分のイベント詳細。主な変化、全件、アドレス、観測品質で
  フィルタリングできます。イベント件数とユニーク大学数は区別します。
- Web/NS/MXの外部ドメイン上位12件。各ドメインを観測した大学IDを重複排除して数えます。
  IPv6広告ありの数は、当該ドメインが観測されたターゲットにAAAAがあった大学数です。
  AAAA問い合わせそのものが当該外部名へCNAMEされたこと、事業者・所有者・委託先の同定、
  実際のIPv6到達性を意味しません。
- 大学名、永続ID、FQDN、NS/MXターゲット、外部ドメインによる検索。
  設置区分とIPv6状態の絞り込み、ターゲット/アドレス/CNAME詳細、絞り込んだ一覧のCSV出力。
- 観測の定義、最新スナップショットSHA-256、GitHubへのリンク。

## 履歴の生成方法

Gitのfirst-parentに沿って、`data/last_scan.json` または `data/changes.json` が
変更されたコミットを調べます。最新の作業ツリーも加え、JSTの観測終了日ごとに
最も新しい観測1件を使用します。同日再観測はその日の最終観測のみ表示されます。

標準では最大365観測日を保持し、Gitの探索範囲は最大1095該当コミットです。
`--history-days` で変更可能です（期間セレクタの「全期間」はこの保持範囲）。
`--event-days` でイベント詳細の日数（既定30観測日）も変更できます。

現観測とプロファイル（tag、リゾルバ設定、ライブラリ、scanner_version）が異なる
過去の観測は比較可能性を保つため除外します。
履歴中のレポートが有効でもそのコミットに一致した差分JSONがなければ、率のみ掲載し
その日のイベント詳細を省略します。過去レポートの整合性・差分識別子は検証しますが、
過去すべての大きな観測スナップショットのSHA-256再計算はしません。
**最新観測については原データのSHA-256、統計のカウント、差分JSONとの同一性を検証します。**

`docs/data/updates` 以下の生成済みファイルのうち保持範囲外のものは削除します。
元の `data/` の観測データやGit履歴は削除しません。
イベント詳細の古い日付もGitの過去コミットから復元可能です。

公開用データにリゾルバアドレス、タグ、生テレメトリ、TTLを出力しません。
観測された公開DNSアドレスとFQDNは大学詳細として掲載します。
差分に含まれるデータや、Gitリポジトリそのものの公開内容は別途レビューしてください。

## 検証

Python 3.12で8件の生成ロジックテストを実行済みです。
SHA-256 Gitリポジトリの履歴、観測・レポートSHA-256不一致、
古い差分、劣化観測、観測プロファイル変更、unknownの扱いを検証しました。
JavaScript構文と、架空の822大学・4日分のテストデータによるDOM代替環境での
メトリクス、イベント選択・検索、大学フィルタ・詳細の動作を検証しました。
実ブラウザでのレンダリング、Python 3.14、実観測データでの検証は手元環境で行ってください。
