# Bullet AI開発の現状

2026-11-30時点。

## 開発ベース

- 本家の安定版 `v5.0.0` を既存フォークへマージ。
- 既存の `fuji-royal-acs13a-compass` ブランチを統合。
- 開発ブランチ：`codex/bullet-ai-assistant`。
- 元の作業フォルダとインストール済みアプリには変更を加えていない。

## 富士ローヤル対応の調整

本家5.0がSR900用に機器番号209〜211を使用しているため、Shinko ACS-13A（CMA）を212へ移した。通信先の計器番号は従来の0のまま。設定プリセット、機器選択、通信ハンドラー、タイマー連携、シリアルポート設定を212にそろえた。

古い設定の機器番号209は、保存された機器名がShinkoの場合、または機器名がなく焙煎機名が `Fuji Royal(ACS)` の場合に212へ読み替える。新規に保存する設定には機器名も含め、SR900と区別する。機種を識別できない旧209設定は自動変換しないので、その場合は機器または機械プリセットを選び直す。

## 確認

- Shinko通信フレーム、タイマー接点、旧設定の読み替え、SR900およびBulletの機器番号を保つことを、依存ライブラリ不要のユニットテストで確認。
- 統合したPythonソースの構文を確認。
- `git diff --check` を本家5.0からの独自変更に対して確認。本家タグ自体が含む空白差分は変更対象にしていない。
- 全体テスト、アプリのビルド・起動、実機接続は未確認。実行環境にはpytest、SciPy、Matplotlib等の依存ライブラリが不足している。

通信・互換性テストの実行方法（リポジトリ直下から）：

```sh
cd src
python3 -m unittest discover -s test/unitary/artisanlib -p test_shinko_acs13a_protocol.py -v
```

## 次の実装

1. 提供されるサンプルに基づいてRoasTime連携を実証する。変換ファイルの生成に加え、取り込み、一覧表示、焙煎番号、重複防止を確認する。
2. 共通の目標プロファイルを基に、カーブ追従、既存プロファイル再現、会話から編集可能なプロファイルを生成する機能を実装する。
3. BT／IBTS／RoRと直前の操作から応答遅れを評価し、ローカル制御処理が火力・排気を調整する。会話AIの応答待ちで計測や手動操作を止めない。

## AI常駐パネル（第一段階を実装）

開発コピーのソースに、`表示 → AI焙煎アシスト` から開く常駐パネルを追加した。インストール済みのアプリにはまだ反映していない。

- OpenAIのResponses APIとAnthropicのMessages APIに対応。接続先、モデルID、APIキーをパネルで設定する。
- 初期モデルは `gpt-6.2-sol` と `claude-sonnet-5-5`。モデルIDは変更できる。
- キーは起動中のメモリにのみ保持する。代わりに `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` を起動環境に設定してもよい。接続先とモデルの設定だけを専用のQSettingsに保存し、Artisan設定や焙煎プロファイルへAPIキーを保存しない。
- 相談の目的として、カーブ追従、既存プロファイル再現、プロファイルのベース作成を選択できる。現在は文章での相談・提案までで、カーブファイルの生成や機械の自動操作は行わない。
- 送信時にBT／IBTS／RoR、P/F/Dの取得値、直近120秒のカーブ（最大61点）、直近40件のイベント、参照カーブ（最大121点）、豆・重量・焙煎名を添付できる。添付をオフにすると新しい計測データは送らない。以前の会話に含まれた情報は会話履歴として送るので、完全に分けたい場合は「新しい会話」を使う。
- 送信前にデータを確認できる。記録済みデータとライブ計測、BTとIBTS、摂氏と華氏を区別する。USBの値が更新されずグラフだけ進んだ場合も、取得値の古さを示す。
- パネル上の表示は1秒ごとに更新する。外部APIへ送信するのは送信ボタン／送信ショートカットを押したときだけで、自動的なAPI呼び出しはしない。
- Qt Networkによる非同期通信で、計測用スレッドやUSB接続は増やさない。データロックを即時に取得できないときは待たず、送信を見送る。
- 通信中止、60秒のタイムアウト、応答サイズの制限、認証・利用枠のエラーに対応。失敗した質問は入力欄に戻し、成功していないターンを会話履歴に混ぜない。
- OpenAIへのリクエストは `store=false` とし、会話履歴はアプリ側で最大20メッセージを送る。会話は終了時にファイル保存しない。

### 確認できたことと残っている確認

履歴デモ追加後は、データ・API形式・履歴読み込みの33件と、別プロセスで動かすQt画面の13件を確認した。API通信は偽のトランスポートを使い、有料のAPI呼び出しはしていない。画面単体の起動・表示も確認した。

実APIでの応答、Artisan全体の起動・ビルド、実機接続、RoasTimeへの転送は未確認。実行環境で不足する依存パッケージの取得ができず、全体テストはまだ実行できていない。実APIの確認には、アプリ内でユーザーのAPIキーを入力する必要がある。

テスト（`src` から。Qt画面は独立した子プロセスで確認し、既存のQtテストに影響させない）：

```sh
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s test/unitary/artisanlib -p 'test_bullet_ai*.py' -v
```

ソースからの起動は、プロジェクトの必要な依存パッケージを導入した環境で `src` に移動し、`python3 artisan.py` を実行する。今回追加したAI機能に専用SDKは不要だが、Artisan全体の起動には `requirements.txt` の依存ライブラリが必要。

### API仕様の参照（2026-11-30確認）

- [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)
- [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol)
- [Anthropic Messages API](https://platform.claude.com/docs/en/api/messages/create)
- [Claude Sonnet 5.5](https://platform.claude.com/docs/en/models/sonnet-5-5/overview)

次の段階は、会話から作る目標プロファイルのデータ形式と、ローカルのカーブ追従制御。RoasTime変換はサンプルの検証と並行して進める。

## ビルドと開発環境

以前のGitHub Actions設定は、既存の `h-coffee-intel-build` / `fuji-royal-build-test` ブランチに残っている。今回のAI開発用には、現在の5.0.0向けのビルド定義を別に用意した。

### GitHub Actionsで確認用アプリを作る

`.github/workflows/bullet-ai-macos.yml` は `codex/bullet-ai-*` ブランチへのpushで起動する。Apple Siliconは `macos-15`、Intelは `macos-15-intel` を使い、各環境のPython 3.14と `src/requirements.txt` で依存ライブラリを導入する。

AIと富士ローヤルのテスト、アプリ本体のimport、QtのTLS対応を確認してからPyInstallerでビルドする。GitHubのビルドにAIのAPIキーやAppleの秘密鍵は不要。APIキーをCIのSecretsへ設定する必要はない。

Actionsの実行結果のArtifactsから、各CPU向けのZIP、SHA-256、ソースのコミットと依存パッケージ一覧を取得できる。アプリ名は `Artisan Bullet AI.app`、Bundle IDは `jp.hatte.artisan.bulletai`。macOSの最低バージョンは、5.0.0のQt依存に合わせて14.4に設定した。

これはアドホック署名の動作確認用アプリで、公証済みの配布版ではない。以前のDeveloper ID署名・公証の手順は、動作確認後の配布準備で再利用する。自動でGitHub Releaseを公開する処理は含めていない。

最初のpushはこの開発コピーから行う：

```sh
git push -u origin codex/bullet-ai-assistant
```

手動実行用の `workflow_dispatch` も記述したが、新しいワークフローがデフォルトブランチにない段階ではActions画面からの手動実行ができない場合がある。初回は上記pushで起動する。

### 手元のMacで開発・ビルドする

日常の画面調整やBulletのUSB接続確認には、プロジェクト専用の `.venv` を使う。HomebrewのPythonや他のプロジェクトへ依存ライブラリを混ぜない。

Python 3.14とlibusbが未導入の場合：

```sh
brew install python@3.14 libusb
```

リポジトリ直下から環境作成と起動：

```sh
bash .ci/setup-bullet-ai-macos.sh
cd src
../.venv/bin/python artisan.py
```

リポジトリ直下からアプリをビルド：

```sh
bash .ci/build-bullet-ai-macos.sh
```

成果物は `dist-bullet-ai/` に出力する。GitHubと手元で同じビルドスクリプトを使い、実行中のPythonと同じCPU向けに作る。Apple SiliconからIntelへのクロスビルドは行わず、Intel版はGitHubのIntelランナーで作る。

環境の場所は `BULLET_AI_VENV`、環境作成に使うPythonは `BULLET_AI_PYTHON`、成果物の出力先は `BULLET_AI_OUTPUT_DIR` で変更できる。

現時点ではスクリプトの構文、2つのCPU向けspec生成、ワークフローの構造をローカルで検証した段階。GitHubでの初回実行と成果物の動作確認はまだ。

## 過去の焙煎と会話するデモ

Artisan本体の `表示 → AI焙煎アシスト → 履歴デモ` から、グラフとAIパネルを並べた履歴ウィンドウを開ける。Artisanで通常の方法で開いたログについても、そのままAIパネルから質問できる。過去ログでは直近120秒に加え、焙煎全体の温度・RoR（最大241点）、投入・乾燥終了・1ハゼ・排出、DTR、重量減少率をAIへ渡す。

Artisan全体の依存ライブラリがなくても、Python 3.12以上とPyQt6だけで同じ履歴デモを起動できる。現在のMacでは既存のPython 3.13環境を自動検出する。

```sh
bash .ci/run-bullet-ai-demo.sh
```

ファイルを指定して起動する場合：

```sh
bash .ci/run-bullet-ai-demo.sh /path/to/roast.alog
```

起動直後は「デモ：Bullet 600g（合成データ）」を表示する。これは実際の測定結果ではない。上部の「ログを開く」でArtisanの `.alog` / JSON、RoasTimeのJSONを選べる。「RoasTimeの履歴」では、このMacの `~/Library/Application Support/roast-time/roasts` にある最近更新された100件から選択できる。元のファイルやRoasTimeデータベースには書き込まない。実際の履歴はアプリへ同梱せず、リポジトリにも保存しない。

右側でOpenAIまたはClaudeのAPIキーを入力し、「全体」「1ハゼ前後」「次の一釜」から質問例を選び、送信する。質問例を押しただけでは送信しない。APIキーなしでもグラフとローカルの数値要約を確認できるが、AIの回答にはAPI接続が必要。

読み込んだログにRoRがなければ、前後15秒の温度差から近似値を計算し、近似であることをAIへ伝える。RoasTimeの時刻・イベントは旧Artisanインポーターのインデックス規則に合わせた読み込みで、元の表示に対して1サンプル程度の時刻差があり得る。RoasTimeへデータを登録・転送する機能ではない。

実際のローカルRoasTimeログ1件について、1228サンプルの読み込み、全体カーブ、フェーズ集計を確認し、ファイルのハッシュが読み込み前後で変わらないことを確認した。デスクトップへの起動は、この実行環境のmacOS GUIサービス接続エラーで失敗したため、手元のターミナルから上記スクリプトで起動する。オフスクリーンでの画面描画とUIテストは通過している。
