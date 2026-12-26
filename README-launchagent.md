# 6O — daily observation / macOS LaunchAgent

既存の6Oリポジトリに以下のファイルを追加します。

- daily_observe.py: 日次観測、差分、Pages生成、Gitコミット・pushの実行
- install_launchagent.py: このMacのパスを使ったユーザーLaunchAgent plistの生成
- test_daily_observe.py: 外部ネットワークを使わないテスト
- README-launchagent.md: 本書

既存の `dns_scanner.py`、`dns_diff.py`、`build_dashboard.py` は変更しません。
新しいpipパッケージは不要です。

## 導入

6Oのリポジトリルートで実行します。

```fish
cd ~/Documents/source/6o
unzip ~/Downloads/6o-launchagent.zip
.venv/bin/python -m unittest -v test_daily_observe.py
```

自動化プログラムをコミットしてpushしてから開始します。ローカルに未公開の
任意のコミットを自動でpushしない設計なので、ここで先に同期しておきます。

```fish
git status --short
git add daily_observe.py install_launchagent.py test_daily_observe.py README-launchagent.md
git commit -m "Automate daily 6O observation"
git push
```

手動の事前診断（ネットワーク操作も観測も行いません）。

```fish
.venv/bin/python daily_observe.py --check
```

ブランチ、upstream、Gitのオブジェクト形式、選択されたGit/Python、依存ライブラリ、
追跡ファイルの状態、既存観測のSHA-256、前回観測日時を確認します。
Gitの同期確認はローカルのremote-tracking refとの照合であり、fetchは行いません。

## LaunchAgentの登録

既定の時刻は毎日05:00（Macのローカルタイムゾーン）です。
日本時間で使用するなら利用するMacのタイムゾーンもJSTにしておきます。

```fish
.venv/bin/python install_launchagent.py --hour 5 --minute 0
plutil -lint ~/Library/LaunchAgents/jp.reo.6o.daily.plist
launchctl bootstrap gui/(id -u) ~/Library/LaunchAgents/jp.reo.6o.daily.plist
launchctl print gui/(id -u)/jp.reo.6o.daily
```

plistの生成時点ではサービスは登録されません。上記のbootstrapが登録操作です。
sudoは使いません。RunAtLoad/KeepAliveはfalseなので、登録時には本格観測を
自動開始しません。

インストーラは実行中のvenv Pythonと対話シェルで選ばれたGitの絶対パスを記録します。
Homebrew GitがSHA-256リポジトリを扱う環境で、launchdのPATHがApple Gitを選んで
しまう問題を避けます。必要なら `--git /opt/homebrew/bin/git` で明示指定できます。

登録したジョブが実際に動くことを確認するには以下を実行します。

```fish
launchctl kickstart gui/(id -u)/jp.reo.6o.daily
tail -n 60 ~/Library/Logs/6o/daily.log
tail -n 60 ~/Library/Logs/6o/daily.err.log
```

**すでに当日分が正常保存されている場合は観測をスキップするのが正常です。**
ログに `observation already exists for ...; skip DNS scan` と表示されます。
このテストでLaunchAgentからリポジトリとvenvを利用できるか確認できます。
同日スキップ時はSSH通信までは検証されません。翌日の実行でpushを確認してください。

### 時刻変更 / 停止

実行していない時間帯に登録を解除し、plistを書き換えて再登録します。

```fish
launchctl bootout gui/(id -u)/jp.reo.6o.daily
.venv/bin/python install_launchagent.py --hour 4 --minute 30 --replace
plutil -lint ~/Library/LaunchAgents/jp.reo.6o.daily.plist
launchctl bootstrap gui/(id -u) ~/Library/LaunchAgents/jp.reo.6o.daily.plist
```

すでにplistがある場合、インストーラは `--replace` なしで上書きしません。
同時実行中のジョブを強制停止する `kickstart -k` は通常使いません。
削除したい場合はbootout後にplistを手動で削除します（観測データは残ります）。

LaunchAgentはユーザーのログインセッションを利用します。ログアウト/電源断中の
観測を保証しません。StartCalendarIntervalはスリープ中に過ぎると通常起床時に
1回実行され、複数回の予定時刻が過ぎても各日分を遡って生成するものではありません。
観測日は実際の観測終了時刻（JST）です。

## 日次処理の内容

1. ローカル分離状態ディレクトリの排他ロックを取得する。
2. 正しいブランチとupstream、追跡ファイルが変更されていないことを確認する。
3. 以前の自動pushが未完了なら、その1コミットを先に復旧・pushする。
4. 当日JSTでまだ正常観測がなければ、最新HEADから一時detached worktreeを作る。
5. そこから既存のvenv Pythonで以下を順番に実行する。

   ```
   dns_scanner.py -i data/universities.json --tag 6o-main
   dns_diff.py --previous-ref <観測前のHEAD>
   build_dashboard.py
   ```

6. 最新スナップショットとレポート、差分、ダッシュボードの一致を確認する。
7. 一時worktree内で次のファイルだけをコミットする。

   - data/observations.json
   - data/last_scan.json
   - data/changes.json
   - docs/data/ 以下の生成データ

8. 元のmainが観測前のHEADのままでクリーンであることを再確認する。
9. 永続pending.jsonを保存し、mainをfast-forwardして作業ツリーにも結果を反映する。
10. そのコミットIDを指定してorigin/mainへpushする。成功時にpending.jsonを削除する。

観測、差分生成、Pages生成が失敗した場合、通常利用する作業ツリーには結果を
反映せず、一時worktreeを破棄します。月次の大学リストクローリングはこのジョブには
含まれません。

同日に再起動・手動起動しても、原則として再計測しません。
手動で意図的に再観測・公開したい場合に限り `--force` を指定できます。

```fish
.venv/bin/python daily_observe.py --force
```

これは実際にDNS問い合わせ、コミット、pushを行います。
デフォルトはscan 90分、build 20分、push 1回180秒の上限付きです。
scannerの既存のdegraded判定、diffのプロファイル照合は解除していません。

## pushの失敗と再試行

Git pushが失敗した場合は、初回、15秒後、さらに45秒後の最大3回実行します。
タイムアウト以外の失敗（non-fast-forward、認証エラーなど）も最大3回で停止します。
強制push、pull、reset、自動stashは行いません。

3回とも失敗した場合も正常な観測コミットはmainに残ります。
同じ自動化を次回起動するとpending.jsonのコミットを優先して再送します。
翌日なら、その未公開コミットのpush成功後に新しい観測へ進みます。
同日ならpush成功後に観測をスキップします。

待たずにpushだけ復旧させる場合:

```fish
.venv/bin/python daily_observe.py --push-only
```

既存のSSH設定を尊重し、既定SSHを使う場合だけ非対話モードとタイムアウトを設定します。
ホスト鍵検証は無効化しません。GUI LaunchAgentには対話シェル独自の環境変数が
引き継がれないことがあります。SSH鍵・Keychain・SSH agentがLaunchAgentから
非対話的に利用できる必要があります。パスフレーズや鍵をplistに書かないでください。

## ログ・状態

```
~/Library/Logs/6o/daily.log
~/Library/Logs/6o/daily.err.log
~/Library/Application Support/6o/daily/run.lock
~/Library/Application Support/6o/daily/pending.json            # push未完了の時のみ
~/Library/Application Support/6o/daily/last_failed_run_report.json  # 失敗時候補報告（存在する時）
```

状態とログはリポジトリ外にあり、GitHubへは公開しません。
ログはlaunchdにより追記され、今回の版に自動ローテーションはありません。
長期運用時には容量を確認してください。

追跡ファイルの未コミット変更、upstreamとの不一致、Git操作の途中状態があると
停止します。利用者が作った未公開コミットを勝手にpushしないためです。
ネットワーク障害や他ホストのpushでnon-fast-forwardになった場合も手動で確認します。
自動化がpending状態にある時は、安易にpending.jsonを消さず、
まずgit status、git log、ログを確認してください。

クラッシュやMacの強制電源断で一時worktreeが残ることがあります。
`git worktree list` で確認し、ジョブが停止していて不要と確かめた
一時checkoutのみ個別に削除してください。
Dropbox等で共有している同一リポジトリに対しては、このLaunchAgentを1台のMacだけに
登録し、別ホストから同時にGit操作や観測を行わないでください。
macOSのプライバシー制御でDocumentsやクラウドストレージへのアクセスが拒否された場合、
ログに現れる具体的なアクセス拒否を確認してから対処します。

## 検証

Python 3.12およびSHA-256形式のローカルGitリポジトリ / bare remoteで、
11件のテスト（実際のworktree、push、失敗、復旧、同日スキップ、排他、plist等）に
合格しました。既存dns_diff.pyとbuild_dashboard.pyを利用したオフラインの
連携テストにも成功しました。
Macの実際のlaunchd、Python 3.14、実DNS・GitHub SSH認証による自動運転は
利用するMacで確認してください。
