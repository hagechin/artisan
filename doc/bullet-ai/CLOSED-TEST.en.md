# Artisan Roast AI — beta test

Requires macOS 14.4 or later. Choose arm64 for Apple Silicon or x86_64 for Intel. Quit the previous Artisan app, extract the ZIP, and open **Artisan Roast AI.app**.

## Connect an AI provider

Open **View → AI Roast Assistant → Settings**. Choose OpenAI, Claude, Gemini, or Lolipop! AI Gateway. Save your own API key and refresh the model list. OpenAI also offers **Continue with ChatGPT**.

Enable **Attach roast data** and **Allow AI changes** to let the assistant create targets and change the display. The editing preference is saved. Experimental physical P/F/D commands require separate permission each session and currently support Bullet R1 only.

## Try a request

> I use a manual roaster with 600 g batches. BT is Artisan channel 2. Create a sweetness-focused target ending at 9:30 and display it as the background.

Target design works without a connected machine. Stop monitoring and recording before loading or removing a background. Use “hide the background” to keep its data, or “remove the background” to unload it. Removing a background preserves its source file and the foreground roast.

> Add a guide notification at 4:00 suggesting a small heat reduction, and another if channel 2 RoR drops below 10 °C/min after 5:00.

Guidance runs locally during recording, after CHARGE, using fresh measurements. Each condition notifies once per roast. It continues when the AI panel is hidden, while the app is running. Choose **Test guidance notification** to preview the display; sound is optional. Manual-roaster guidance gives suggestions for the operator and sends no machine commands.

Enter sends and Shift+Enter inserts a new line. **Enter inserts a new line** reverses these keys. IME confirmation does not send a message.

## Language

Choose **Config → Language → English / Japanese** and restart Artisan. The AI panel follows this setting. Other languages currently use English for the AI panel; the translation catalogue can be extended. User-written chat, roast names, and saved plan messages are preserved in their original language. The assistant follows the language of your message, using the UI language as its default.

## Feedback

**Export conversation** saves the current chat and Artisan action results as a local Markdown file. It is never sent automatically. Review it before sharing because it may include private chat or roast information.

To let AI find and open an existing roast log, choose a log folder in Settings and enable **Attach roast data when sending**. Search is limited to `.alog` files directly in that folder, with up to 500 recently modified files scanned. File paths stay local. Opening a log also requires permission for AI changes; Artisan handles any unsaved-data prompt.

Ask to show a found log as the background to replace the current background. Background event replay and automatic settings import are disabled; stop monitoring and recording and allow AI changes first. Ask to compare up to three found logs to read event times, DTR, weights and sampled per-channel temperature curves without changing the files. Curves with unknown sensor mappings are not treated as equivalent sensors.

Please include the exact request, expected result, actual result and AI reply. **Settings → Copy feedback info** copies the version, model, device setting, and permissions. It excludes credentials, chat text, and roast-log contents. Review what you share and report one problem per issue. Reports are not submitted automatically.

Track each report in a [public issue](https://github.com/hagechin/artisan/issues). Keep private details out of the issue. To share them, use the [hatte contact form](https://www.hatte.co.jp/) and include the public issue URL. Arrange file transfer in the reply. Never send API keys or tokens.

Actual machine testing is still in progress. RoasTime import is available; reverse conversion and automatic registration are not yet implemented. This is an independent h.coffee test build, not an official Artisan release. Signing is ad-hoc and the app is not notarized. Source identity is recorded in BUILD-SOURCE.json. Licensed under AGPL-3.0-or-later.
