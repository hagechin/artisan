# β版 macOS ビルドの運用

`codex/bullet-ai-*` ブランチの `src/**` などを push すると、`.github/workflows/bullet-ai-macos.yml` が Apple Silicon と Intel を別ジョブでビルドします。成功したジョブの ZIP は、その実行ページの Artifacts から取得できます。成果物の保存期間は7日です。CI の ZIP はテスト用署名で、公証済み配布版ではありません。

## ARM ジョブが実行前に Cancelled になる場合

[実行 #12](https://github.com/hagechin/artisan/actions/runs/47106035496) では Intel ジョブが成功し、ARM ジョブだけが実行ステップなしで Cancelled になりました。GitHub の注記は `The job was not acquired by Runner of type hosted even after multiple attempts` と、macOS ARM Runner の収容能力不足を示しています。`macos-15` は [GitHub が公開する正式な ARM Runner ラベル](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)であり、このブランチの実行 #11 では成功しています。

この場合はコードの失敗と扱わず、Actions の実行ページから対象の失敗ジョブだけを再実行します。CLI なら、実行 ID と ARM ジョブ ID を実行ページで確認してから `gh run rerun <実行ID> --repo hagechin/artisan --job <ARMジョブID>` を使います。実行 #12 の2回目も同じ理由で Cancelled になったため、次のビルドでは正式な Apple Silicon Runner の別ラベル `macos-26` を試します。これは収容能力不足の解消を保証するものではなく、実際にジョブが完了するまで検証中です。Intel が成功していれば、その成果物を先に利用できます。ARM の CI 成功を報告するのは、ARM ジョブが実際にテスト・ビルド・アップロードを完了した後です。

## 配布前の署名

CI のアプリは ad-hoc 署名なので、AirDrop などで渡すβ版は Developer ID で再署名し、Apple 公証を通してチケットを添付します。ZIP を展開した状態で `codesign --verify --deep --strict`、`xcrun stapler validate`、`spctl --assess --type execute -vv` を確認します。証明書の秘密鍵や公証用資格情報はリポジトリへ保存しません。CI 内で署名・公証まで自動化するには、GitHub Secrets への資格情報登録を別途設計する必要があります。
