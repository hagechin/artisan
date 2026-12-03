# Artisan Roast AI開発の現状

2026-12-03追記：背景の非表示と解除を専用ツールに分け、状態の反映を確認してから成功を返す。背景解除は元ファイルを削除しない。AIパネルの英語・日本語UI、他言語の英語フォールバック、ユーザーの言語に従う返答指示を追加した。[翻訳の追加方法](I18N.md)、[β報告の運用](BETA-FEEDBACK.ja.md)、[英語のテスト手順](CLOSED-TEST.en.md)を参照。報告用の環境情報は設定からコピーでき、会話・ログ・認証情報は含めない。

2026-12-02。Artisan全機種の焙煎設計・履歴相談・ガイド通知を対象にした、独立したh.coffee開発版。富士ローヤル等の手動機にも対応する。実機コマンド送信の対応範囲は現時点ではBullet R1 V2の実験的P/F/D操作に限る。Artisan安定版5.0.0の既存フォークを使用する。

## いま使える機能

`表示 → AI焙煎アシスト` に常駐パネルを追加した。UIは「チャット」「設定」の2タブ。カテゴリーを選ばず、豆や味の狙い、過去の焙煎、現在の調整を会話できる。

会話は、人間の発言を右寄せの枠付き吹き出し、AIの返答を左寄せ・枠なしで表示する。AIの太字・箇条書き等のMarkdownを表示し、接続先とモデル名は小さく添える。本文の選択・コピーができ、過去のメッセージへスクロールしているときは新着で最下部へ移動させない。表示の整形はAPIへ渡す会話履歴とは分離する。メッセージ内のHTMLや画像は読み込まず、利用者が押したHTTP/HTTPSリンクのみブラウザで開く。

入力欄は既定でEnter送信、Shift+Enter改行。「Enterで改行」をチェックするとEnter改行、Shift+Enter送信へ切り替え、次回起動時も選択を維持する。IME変換中・確定に使うEnterは送信にも改行にも使わない。入力欄内のCtrl/Command+Enterも送信できる。入力欄でEnterを処理し、Artisan本体の記録・計測ショートカットへ伝えない。Qt入力イベントによる両モード、テンキー、IME確定のイベント順、キー長押しと設定再読込をテストする。実際の日本語IMEによる最終操作確認は利用環境で行う。

- 接続先はOpenAI、Claude、Gemini、ロリポップ！AIゲートウェイ。
- モデルはドロップダウンで選択。「モデル一覧を更新」で、その認証情報で利用できる会話モデルを取得する。初期候補は補助用で、サービスの権限や提供状況により使用できない場合がある。
- APIキーは設定画面の「APIキーを保存」でOSの認証情報ストアへ保存。Macはキーチェーン、WindowsはCredential Manager、LinuxはSecret Serviceを使う。平文バックエンドへフォールバックしない。環境変数のAPIキーは読まない。
- OpenAIは「ChatGPTアカウント → Continue with ChatGPT」でブラウザ連携するコードも追加。公式OSS向けSign in with ChatGPT、PKCE、state/nonce、署名済みID Token、トークン更新・接続解除を実装。アカウント・ワークスペースごとの接続とAPIキーを分離する。実アカウントでの疎通は未確認。
- Claude、Gemini、ゲートウェイは現在APIキー接続。Claudeの組織向けOAuthを個人のClaudeログインと同一視しない。これらのブラウザ連携は未実装。
- キーとトークンはArtisan設定、焙煎ファイル、会話ログへ保存しない。QSettingsに保存するのは接続先、モデル、公開のアカウント識別子等。

## 全機種の焙煎計画とガイド通知

`set_roast_guidance` / `get_roast_guidance` / `clear_roast_guidance` を追加した。機器83/99の限定を目標生成から取り除き、BT/ETの設計は機器未接続でも可能。BulletのBTがch1にある設定以外では、BTの目標は通常のArtisan ch2を使う。チャンネルの明示指定も可能。IBTSの対応が確認できない機種ではチャンネルを明示する。生成した設計のセンサー名を、現在の機器の実測センサーだとは解釈しない。

会話で合意した計画に、最大30件の通知を設定する。条件はCHARGEからの秒、温度の上限・下限到達、RoRの上限・下限到達。温度・RoRはArtisanのch1/ch2を指定し、`after_seconds` / `before_seconds` で対象フェーズを制限する。計画は保存して次回起動時にも読み込み、チャンネル対応が変わる機器設定変更後は通知を保留する。

通知判定はアプリ内で動き、定期API呼出や実機へのコマンド送信を行わない。AIパネルを閉じてもアプリ起動中は継続する。記録中・CHARGE後・新しい実測データという条件を満たしたときだけ通知し、履歴・予熱・古い計測値では発火しない。各通知は1焙煎につき1回。途中から計画を設定した場合、通過済みの時刻をまとめて通知せず、温度・RoRは条件への移行を検知する。新しい焙煎では再び待機する。

チャット上部に計画名、残り件数、次の通知条件を表示し、発火時は通知本文と操作記録を表示する。ウィンドウが非アクティブなら注意を促し、設定で通知音を選べる。これはアプリ内のガイドで、アプリを終了すると停止する。手動機では人が通知を判断して操作する。

利用可能な操作をチャット上に表示し、送信時にはツール一覧と利用できない理由もAIに渡す。表示・編集・計画の許可は利用者の選択を保存し、実機P/F/Dの許可は引き続き起動ごとにオフとする。

## 富士ローヤル対応の調整

本家5.0がSR900用に機器番号209〜211を使用しているため、Shinko ACS-13A（CMA）を212へ移した。通信先の計器番号は従来の0のまま。設定プリセット、機器選択、通信ハンドラー、タイマー連携、シリアルポート設定を212にそろえた。

古い設定の機器番号209は、保存された機器名がShinkoの場合、または機器名がなく焙煎機名が `Fuji Royal(ACS)` の場合に212へ読み替える。新規に保存する設定には機器名も含め、SR900と区別する。機種を識別できない旧209設定は自動変換しないので、その場合は機器または機械プリセットを選び直す。

## Artisanを操作する内部ツール

[61パターンの操作一覧と仕様](operation-patterns.ja.md) に、公式ドキュメントとの対応、会話例、実装済み・未実装、実機試験の条件をまとめた。

`ArtisanTools.list_tools()` / `call_tool()` を共通入口とし、4接続先のfunction callingへ変換する。外部MCPサーバーはまだ公開しない。

| 機能 | 現状 |
| --- | --- |
| 状態・温度・RoR・P/F/D、Artisan設定の参照 | 対応 |
| 曲線の表示変更 | 編集許可が有効なら対応（この選択を保存） |
| 焙煎名・豆名・重量・メモの編集 | 編集許可＋計測停止中に対応 |
| 会話から目標.alogを生成 | BT/ET/IBTSと必要ならArtisanチャンネルを明示。機種・接続に依存せず、1秒間隔で直線補間、フェーズ目標を指定可能 |
| 生成した目標を背景に表示 | 編集許可＋計測停止中。グラフ画面へ切替、曲線の表示を有効化、温度軸を調整。背景イベント再生を解除し、アラーム・PIDの自動読込を抑止 |
| 現在の焙煎のコピー保存 | 編集許可＋計測停止中。UUIDによる新規保存で元ログを上書きしない |
| P/F/Dの単発操作 | 実験的。起動ごとの明示的な実機操作許可が必要。実機検証は未実施 |
| 焙煎計画とガイド通知 | 全機種。CHARGE基準の時刻、Artisanチャンネルの温度・RoR条件。アプリ内通知と任意の通知音 |
| 連続自動追従、予約した実機操作、ライブの主要イベント、アラーム・PIDの変更 | 未実装 |
| RoasTimeへの逆変換・自動登録 | 未実装。現在は履歴の読込まで |

データ添付をオフにすると、その送信で新しい焙煎データを送らず、ツールも使用不可になる。過去の会話に含まれるデータは履歴に残るため、完全に分ける場合は「新しい会話」を使う。

単発の実機操作は機器83/99、焙煎・記録中、3秒以内のUSB計測、10秒以内の確認トークン、現在値の一致、通信ワーカーの存在を検証する。有効なアラーム・背景イベント再生・PIDがあれば拒否。1操作ずつ送り、新しい実測で反映を確認するまで次の送信を止める。実機操作の許可は返信待ち中にも解除できる。「中止」は送信済みの機器操作を取り消さない。

生成・コピーした.alogはMacでは `~/Library/Application Support/h.coffee/ArtisanBulletAI/profiles/` に保存する。目標の背景読み込みは、そのセッションで生成したIDのみ受け付ける。任意のファイルパスやArtisanの任意コマンドをAIから実行できる機能はない。

## 計測とAPI通信

送信時に温度・RoR、P/F/D、直近120秒の最大61点、直近40イベント、背景の最大121点、豆・重量・焙煎名を添付する。過去ログでは焙煎全体の最大241点、FC、DTR、重量減少率も渡す。BT/IBTS、C/F、記録時の機器、ライブ・過去ログ、計測の古さを区別する。間引きデータだけで瞬間的なスパイクを断定しない。

Qt Networkで非同期通信し、UIのローカル表示は1秒ごとに更新する。API呼び出しは送信ボタンから始まる会話、同じ送信内のツール往復、モデル更新、ログイン・トークン更新に限る。周期的な外部送信や連続制御はしない。1送信で最大4回のツール往復、12操作。60秒タイムアウト、応答1MiB上限、中止、重複要求・不正引数の拒否を設ける。

OpenAIは `store=false`。会話は最大20メッセージ、アプリ終了時にはファイル保存しない。実行後にAPI通信を中止・失敗した場合も、操作の結果はその会話内に残す。APIの利用条件・料金は各サービスに従う。

## 過去の焙煎と会話するデモ

`表示 → AI焙煎アシスト → 履歴デモ` でグラフとAIパネルを並べる。起動直後は「Bullet 600g」の合成データ。実測ではない。「ログを開く」でArtisan .alog/JSONまたはRoasTime JSONを選択し、「RoasTimeの履歴」でMacの `~/Library/Application Support/roast-time/roasts` の最近100件から選べる。元ファイル・DBへ書き込まない。

```sh
bash .ci/run-bullet-ai-demo.sh
# または
bash .ci/run-bullet-ai-demo.sh /path/to/roast.alog
```

設定で接続先・認証情報・モデルを選び、チャットへ質問を入力する。キーなしでもグラフとローカル要約は使える。RoRのないログは前後15秒の温度差から近似し、近似であることをAIへ渡す。RoasTime読込のイベント時刻は旧インポーターの規則に基づき、1サンプル程度の差があり得る。実際の履歴はアプリへ同梱しない。

履歴デモでは、AIから状態・設定の参照、曲線の表示変更、目標カーブ作成、生成した目標の重ね表示を行える。温度グラフの実線が履歴、破線が設計用の目標。RoRグラフは履歴の値で、目標RoRは表示しない。目標が元ログより長い場合は時間軸を延ばす。華氏の履歴でもC温度の目標を正しく重ね、元のログ・読み込んだ履歴データは変更しない。

AIへ提示するツールは、現在のウィンドウが提供する機能と許可設定の両方で絞る。履歴デモに実機操作、焙煎情報の書換、本体の別名保存は提示しない。Artisan本体の機器操作は別に検証する。

## 確認と残っている作業

### 2026-12-02：モデル一覧が取得できない配布版の修正

ChatGPTアカウント連携後のモデル一覧取得で通信エラーが発生した。上流macOS specの軽量化処理がQtの`tls`プラグインを削除しており、配布アプリのプラグインだけを検索すると`QSslSocket.availableBackends()`が空、`supportsSsl()`がfalseとなることを再現した。OAuthログインはPython requests、モデル取得・会話はQt Networkを使うため、ログインのみ成功していた。

派生specで`tls`とmacOS標準の`libqsecuretransportbackend.dylib`を残す。ビルド後、配布アプリだけをプラグイン検索対象にして`.ci/check-bullet-ai-tls.py`でTLSのロードを検証し、失敗時はZIPを作らない。`--probe-openai`を付けると、認証情報を使わずOpenAIへHTTPS接続して暗号化とHTTP応答を確認できる。通常のCI検証は外部APIへ接続しない。証明書検証を無効化する回避は行わない。

UIでもTLSモジュールの欠落、TLS接続失敗、DNS、タイムアウトを区別する。モデル選択や編集中の質問、保存済みアカウントは取得失敗時にも保持する。

模擬API・模擬ドライバーで、API形式、モデル一覧、鍵保存、ログインの検証処理、履歴読込、内部ツール、拒否条件、反映確認、Qtの中止・権限取消・回数制限をテストする。有料APIと実機を自動テストから呼び出さない。

Artisan本体をオフスクリーンで起動し、BTをチャンネル1とする目標481点の生成・背景読込、60秒位置の90℃、背景イベント再生の解除を確認した。模擬ウィンドウだけでなく、本体の実際の背景読込処理を通している。

2026-12-02の再開時にGitHubとMacの`21e25ac04`の一致を確認した。追加テストでは、履歴デモの目標生成から重ね表示までのAPI往復、元ファイルのハッシュ不変、C/Fの変換、ウィンドウごとのツール一覧、他のP/F/D項目への手動介入、引数を省略したGeminiの参照要求を確認する。

```sh
PYTHONPATH=src QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s src/test/unitary/artisanlib -p 'test_bullet_ai*.py' -v
PYTHONPATH=src .venv/bin/python -m unittest discover -s src/test/unitary/artisanlib -p 'test_shinko_acs13a_protocol.py' -v
```

実APIの4接続先・モデル別互換性、ChatGPT実ログイン、キーチェーンの実保存、Bullet実機、RoasTimeへの転送は未確認。連続自動追従を使える状態にはしていない。次の優先順は、実APIの履歴会話と目標生成、実機の単発操作検証、RoasTimeの逆変換・登録、ローカル追従制御。

## 開発とビルド

開発コピーのブランチは `codex/bullet-ai-assistant`。元の `/Users/hage/git_repos/artisan` とインストール済みアプリは変更対象にしない。ローカルの専用 `.venv` はPython 3.14 arm64で構築済み。

```sh
# 初回の環境作成
brew install python@3.14 libusb
bash .ci/setup-bullet-ai-macos.sh
# ソースから起動
cd src
../.venv/bin/python artisan.py
```

リポジトリ直下から `bash .ci/build-bullet-ai-macos.sh` で現在のCPU向けにビルド。`BULLET_AI_VENV` と `BULLET_AI_OUTPUT_DIR` で環境・出力先を変更できる。出力は既定で `dist-bullet-ai/`。GitHub Actionsの `.github/workflows/bullet-ai-macos.yml` も同じビルドスクリプトを使う。

成果物は `Artisan Roast AI.app` のZIP、SHA-256、ソース識別情報、依存パッケージ一覧。Bundle IDは `jp.hatte.artisan.bulletai`、macOS 14.4以降向け。確認用のアドホック署名で、公証済み配布版ではない。GitHub Releaseの自動公開やAppleの秘密鍵は不要。ソースはAGPL-3.0-or-later。

## 参照したAPI仕様

2026-12-01に確認。

- [OpenAI Responses](https://developers.openai.com/api/reference/resources/responses/methods/create)
- [Sign in with ChatGPT（OSS）](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Claude Messages](https://platform.claude.com/docs/en/api/messages/create) / [Tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview)
- [Gemini Models](https://ai.google.dev/api/models) / [Function calling](https://ai.google.dev/gemini-api/docs/function-calling)
- [ロリポップ！Responses](https://ai-gateway.lolipop.jp/docs/api-reference/text/responses) / [モデル一覧](https://ai-gateway.lolipop.jp/docs/api-reference/models/list)
