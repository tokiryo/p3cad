# <img src="apps/web/public/icon-192x192.png" width="42" align="center" alt=""> p3cad

**Plasticityのモデルを3Dで見ながら、CADタブごとにエージェントと相談できるローカルワークスペース。**

[English](README.md) · [リリース](https://github.com/tokiryo/p3cad/releases) · [不具合を報告](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)

リブやボス、嵌合の干渉など言葉だけでは場所を伝えにくい形状でも、3Dビューを止めて丸で囲み質問に添えられます。別の部品やSTEPファイルを新しいタブで開けば会話もそのタブに切り替わり、元のタブに戻ればさっきの続きから再開できます。

**[Mac用DMGをダウンロード（Appleシリコン）](https://github.com/tokiryo/p3cad/releases/download/p3cad-v0.1.0-beta.4/p3cad-0.1.0-beta.4-mac-arm64.dmg)** · [SHA-256](https://github.com/tokiryo/p3cad/releases/download/p3cad-v0.1.0-beta.4/p3cad-0.1.0-beta.4-mac-arm64.dmg.sha256)

Appleシリコン（Mシリーズ）搭載Mac・macOS 13以降のみ · Beta 4 · **Apple未公証**

DMGを開いて **p3cad** を **Applications**（アプリケーション）にドラッグしてから起動してください。Apple未公証のため、開発元を確認できず初回起動時にmacOSがアプリをブロックすることがあります。入手元を信頼できる場合のみ、[Appleの案内](https://support.apple.com/ja-jp/102445)を確認して開いてください。

CADの表示にはMac側に **Python 3** が必要です。`.plasticity` ファイルの表示とライブ同期には引き続き **Code Mode MCP**（既定は `http://127.0.0.1:8982/mcp`）を有効にした **Plasticity** が必要です。Plasticityに接続できないときは、[uv](https://docs.astral.sh/uv/getting-started/installation/)（`uvx`）が入ったMacの **Settings → General → Connections → Cegitsu MCP** で **Set up** を押すと、`.step` / `.stp` ファイルを1つのメッシュとして表示できます（部品ごとの階層は表示されません）。

p3cadは[T3 Code](https://github.com/pingdotgg/t3code)をもとにした非公式フォークであり、T3 Tools, Inc.との提携・承認・保守関係はありません。また、Plasticityからも独立した非公式プロジェクトです。

## ソースから起動する（任意）

DMGを使わず、手元のMacでソースから起動してブラウザで開くこともできます。必要な環境は次のとおりです。

- **Code Mode MCP**サーバーを有効にした **Plasticity**（既定は `http://127.0.0.1:8982/mcp`）、またはPlasticityなしで `.step` / `.stp` を開くための **[uv](https://docs.astral.sh/uv/getting-started/installation/)**（`uvx`）。
- **[Vite+](https://viteplus.dev/guide/)**（`vp`）と **Python 3**。
- **インターネット接続**（各プロバイダーとの通信や、Cegitsu MCPの初回セットアップに使います）。

```sh
git clone --depth 1 --branch p3cad-v0.1.0-beta.4 https://github.com/tokiryo/p3cad.git
cd p3cad
vp i
vp run dev --home-dir "$HOME/.p3cad-dev" --no-seed
```

[リリース](https://github.com/tokiryo/p3cad/releases)からソースコード（ZIPなど）をダウンロードした場合は展開したフォルダをターミナルで開き、`vp i` から実行してください。

起動後にターミナルへ表示されるペアリング用URLをブラウザで開きます。**このURLは他人に共有しないでください。** 上のコマンドは保存先を `~/.p3cad-dev` に分け、既存のT3 Codeのチャット履歴をコピーせずに起動します。

## モデルを開いて相談する

1. **モデルのコピーを開く** — 右上のフォルダボタン（`⌘O`）から `.plasticity`・`.step`・`.stp` ファイルの**コピー**を開くかスタート画面から起動中のPlasticityシーンを選びます。ドラッグで回転、右上のビューキューブで視点切り替え、上部バーの **Fit / Ortho / Ghost / Measure** や左の **Objects** ツリーを活用し形状を確認できます。青い点はPlasticityとのライブ同期中を示します。
2. **プロバイダーとCADツールを設定する** — **Settings**（左上の歯車アイコン、または `⌘,`）を開き、**Providers** で使うプロバイダーを選んでログインします。エージェントにシーン参照やCADツールを使わせる場合は、**General → Connections → Plasticity MCP** の **Set up** を押します。Plasticityなしで `.step` / `.stp` を開く場合は、同じ画面の **Cegitsu MCP** で **Set up** を押してください。
3. **気になる箇所に書き込む** — 入力欄の青いカメラを押すと現在の3D画面が固定されます。ペンで囲むか短いテキストを置いて **Keep** を押すと、そのタブの下書きに画像が添付されます。
4. **添付を確認して質問する** — 画像と入力文は選んだプロバイダーに送信される場合があるため送る前に添付内容を確認してください。たとえば「丸で囲んだリブの付近で蓋が引っかかります。まず確認すべきクリアランスを2か所教えて。モデルは変更しないで」のように具体的に聞くとスムーズです。
5. **タブごとに相談を切り替える** — 上部バーの **Chat**（`⌘J`）を押すと3Dビューの上に会話全体が広がり、閉じればモデルを回しながら下部の入力欄で続けられます。別の部品を新しいタブで開けば会話もタブごとに独立して残ります。

## ベータ版の注意点

- **まずはファイルのコピーで試す** — ライブ同期中にp3cad側でオブジェクトの表示・非表示を切り替えると開いているPlasticityドキュメントにも反映されます。Plasticity MCPを有効にするとエージェントもCAD操作を実行できます。大事なデータはエージェントに触らせる前にコピーを取ることを推奨します。
- **モデルが読み込まれないとき** — `.plasticity` やライブ同期を使う場合はPlasticityのCode Mode MCPが `http://127.0.0.1:8982/mcp` で動いているか確認してください。Plasticityに接続できない状態で `.step` / `.stp` を開く場合は、`uvx` の入ったMacで **Settings → General → Connections → Cegitsu MCP** がセットアップ済みか確認してください。Pythonブリッジは自動で起動します。接続先URLやPython 3の場所を変える場合は、p3cadの起動前に `P3CAD_PLASTICITY_MCP_URL` または `P3CAD_PYTHON` を設定してください。
- **再起動後にエージェントからモデルが見えないとき** — **Connections** の **Registered** は設定が登録済みであることを示します。サーバーを再起動するとビューアー用ブリッジのポートが変わることがあるため、**Settings → Tools** で接続状態を確認してください。
- **既存のT3 Code設定を取り込むとき** — **Connections → T3 Code → Import** で、手元のT3 CodeからプロバイダーとMCPの設定を引き継げます。認証情報や実行コマンドが含まれることがあるため、事前に設定内容を確認してください。また、**T3 Settings** にはp3cadで未検証の項目があります。
- **チャットはCADタブから開く** — T3 Codeの下書きURLを直接開くと、入力欄が表示されないことがあります。モデルを開いてから **Chat** を押してください。

不具合を見つけた場合は、再現手順を添えて[Issueから報告](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)してください。投稿前に、非公開の設計データやスクリーンショット、個人のパス、トークン類、ペアリングリンクを必ず取り除いてください。

## クレジットとライセンス

p3cadは[T3 Code](https://github.com/pingdotgg/t3code)のチャット・エージェント実行基盤をもとにした非公式フォークです。T3 Tools, Inc.との提携・承認・保守関係はなく、Plasticityからも独立しています。ソースコードは[MITライセンス](LICENSE)で公開しています。T3の名称・ロゴ・ブランド表示には元プロジェクトの[商標ポリシー](TRADEMARK.md)が適用されます。
