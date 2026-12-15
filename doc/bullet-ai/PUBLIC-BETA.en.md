# Artisan Roast AI · Public beta

[日本語](PUBLIC-BETA.ja.md) · [Releases](https://github.com/hagechin/artisan/releases) · [Feedback](https://github.com/hagechin/artisan/issues/new/choose)

Start with a saved roast. You can explore a curve and ask questions without connecting a roaster.

## Choose your download

Open an **Artisan Roast AI** release and expand **Assets**. If the matching file is missing, that build is not available there yet. The source archives are for developers.

| Computer | Look for |
| --- | --- |
| Apple Silicon Mac | `mac-arm64-signed.zip` |
| Intel Mac | `mac-x86_64-signed.zip` |
| Windows x64 | `win-x64-…-setup.exe` |

Back up your profiles and settings, then quit Artisan. On macOS 14.4 or later, check **About This Mac**, extract the appropriate ZIP and move Artisan Roast AI.app to Applications. On Windows, run the installer. If your system reports a damaged app or signature problem, stop and report the filename and OS version.

## Try a saved roast

1. Open **View → AI Roast Assistant → Settings**. Choose OpenAI, Claude, Gemini or Lolipop! AI Gateway. Enter your API key or connect a ChatGPT account for OpenAI. Refresh the models and choose one.
2. Open a copy of a roast you can share. With **Attach roast data** enabled, ask “What changed in the minute before first crack?”
3. Choose **Choose roast log folder** and select a folder you want searched. Allow AI changes to curves and roast details. Leave experimental machine commands off.
4. Ask “Find my last three Pacamara roasts and list their dates.” Substitute a bean from your logs. Then ask “Show the latest as my background.” Check the overlaid curve in Artisan.

![The operator asks in Japanese for an English reply while tracking a roast against a background curve](screenshots/language-switch.png)

*Development build. You can switch languages mid-conversation.*

## During a roast

Monitoring and recording are separate. With data attachment, AI edits and guidance notifications enabled, ask “Check every minute and tell me only if something needs attention.” Checks use fresh recorded data after CHARGE. Collapsing the panel keeps guidance running. Use **Clear guidance** to stop it.

Your selected AI provider receives conversation context and attached roast data. Automatic checks may incur charges even when no advice appears. Fixed reminders are evaluated locally. Responses can be delayed or mistaken. Stay with the roaster and make operating decisions yourself.

## Report a problem

[Search existing issues](https://github.com/hagechin/artisan/issues?q=is%3Aissue) first. Open one public issue per problem. Include the build, OS, model, what you tried, what you expected and what happened. Remove private information, paths and credentials. For sensitive details, send the issue URL through the [hatte contact form](https://www.hatte.co.jp/) and arrange any file transfer by reply. Never send keys or tokens.
