# macOS署名・公証付きβビルドCI

`.github/workflows/bullet-ai-macos-release.yml` はIntel（x86_64）とApple Silicon（arm64）を別々のGitHubホストランナーでビルドします。各アプリをDeveloper ID Applicationで署名し、Appleに公証を申請してチケットを添付します。成功した機種から順にZIPとSHA256を同一コミットの下書きへ追加します。Windows x64も同じ下書きを使います。ドラフトは公開配布されません。

## GitHub Actions Secrets

リポジトリ `hagechin/artisan` の Settings → Secrets and variables → Actions に、次の5つを登録します。値をIssueやチャット、Git履歴に貼らないでください。

| 名前 | 内容 |
|---|---|
| `MACOS_CERTIFICATE_BASE64` | 秘密鍵を含むDeveloper ID Application証明書の `.p12` をBase64化した値 |
| `MACOS_CERTIFICATE_PASSWORD` | その `.p12` の書き出し時に設定したパスワード |
| `MACOS_NOTARY_APPLE_ID` | 公証に使うApple Accountのメールアドレス |
| `MACOS_NOTARY_PASSWORD` | そのApple Accountのアプリ用パスワード |
| `MACOS_NOTARY_TEAM_ID` | Developer ProgramのTeam ID |

証明書を保有するMacのキーチェーンアクセスで、秘密鍵付きの「Developer ID Application」証明書を `.p12` として書き出します。`MACOS_CERTIFICATE_BASE64` の値はMacのターミナルで `base64 -i /path/to/certificate.p12 | pbcopy` としてクリップボードへコピーできます。証明書と秘密鍵が見つからない場合は、開発者アカウント側で再発行が必要です。CIランナーには一時キーチェーンを作り、ジョブ終了時に削除します。

## 実行と確認

Secretsの登録後、対象コミットに `bullet-ai-ci-*` というタグを付けてpushすると起動します。通常のブランチpushでは署名用Secretsを使うジョブは起動しません。ワークフローが既定ブランチに入った後は、Actions画面の手動実行も使えます。

手動実行の `arch` は `both`、`arm64`、`x86_64` から選びます。片方だけ再試行する場合も同じコミットを指定してください。タグ実行では以下の末尾に毎回異なる識別子を付けます。

| タグの先頭 | 実行対象 |
| --- | --- |
| `bullet-ai-ci-arm64-` | Apple Silicon |
| `bullet-ai-ci-x86_64-` | Intel Mac |
| `bullet-ai-ci-both-` | Mac両方 |
| `bullet-ai-win-x64-` | Windows x64 |

従来の `bullet-ai-ci-*` は機種を指定しなければMac両方を実行します。Windowsは専用ワークフローです。各ビルドは独立し、下書きへの追加だけをコミット単位で順番に処理します。公開済みのリリースや別のコミットを指す下書きには追加しません。下書きの存在だけでは全機種の完了は判断できません。

1. `Check signing credentials` が通ることを確認します。Secretsが不足していればMacランナーは起動しません。
2. Intelとarm64の両ジョブで、ビルド、署名検証、公証Accepted、stapler検証、Gatekeeper評価が通ることを確認します。
3. ドラフトRelease内の両ZIPとSHA256を確認します。
4. 両アーキテクチャの実機で展開、初回起動、AI接続、計測機器との接続を確認してから公開します。

GitHubホストのMacランナーは混雑でジョブ取得に失敗することがあります。その場合はActionsのビルドログを確認し、コード・署名・公証の失敗と区別します。
