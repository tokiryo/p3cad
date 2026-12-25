# <img src="apps/web/public/icon-192x192.png" width="42" align="center" alt=""> p3cad

**Plasticityの3Dモデルを見ながら、CADタブごとにエージェントと話せるワークスペース。**

[English](README.md) · [リリース](https://github.com/tokiryo/p3cad/releases) · [不具合を報告](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)

気になる部分を丸で囲んで、そのままチャットで質問できます。別の部品を開くと会話も切り替わり、元のタブに戻れば、さっきの相談を続けられます。

**ソースコード版ベータ · macOSのローカルブラウザ向け**

インストーラーはまだありません。Plasticityは別途必要です。p3cadは[T3 Code](https://github.com/pingdotgg/t3code)の非公式フォークです。T3 Tools, Inc.との提携関係はなく、同社の承認や保守を受けていません。Plasticityからも独立したプロジェクトです。

## Macで起動する

[Vite+](https://viteplus.dev/guide/)とPython 3を用意し、PlasticityでCode Mode MCPサーバーを有効にします。STEPファイルを含め、モデルの読み込みにはPlasticityとの接続が必要です。Three.jsとフォントはインターネットから読み込みます。

```sh
git clone --depth 1 --branch p3cad-v0.1.0-beta.1 https://github.com/tokiryo/p3cad.git
cd p3cad
vp i
vp run dev --home-dir "$HOME/.p3cad-dev" --no-seed
```

ターミナルに表示されたペアリングリンクをブラウザで開きます。このリンクは他の人に共有しないでください。上のコマンドはp3cad専用の保存先を使い、既存のチャット履歴をコピーしません。ソースをZIPでダウンロードした場合は、展開したフォルダ内で `vp i` から実行してください。

## モデルを開いて相談する

1. フォルダボタンから `.plasticity`、`.step`、`.stp` のいずれかの**コピー**を開きます。ドラッグで回転し、右上のキューブで視点を切り替えられます。青い点はライブ同期中の印です。パーツの表示・非表示がPlasticity側に反映されることがあります。
2. **Settings → Providers** でプロバイダーを選び、必要に応じてログインします。エージェントにCADツールを使わせる場合は **Settings → General → Connections → Plasticity MCP → Set up** を選びます。
3. 入力欄の青いカメラで撮影し、気になる部分を囲んで **Keep** を押します。画像と質問はプロバイダーに送信される場合があるので、送る前に添付内容を確認してください。
4. たとえば「丸で囲んだリブの近くで蓋が引っかかります。まずどの2か所の隙間を測ればいい？ モデルは変更しないで」と聞いてみてください。
5. **Chat** を押すとモデルに重ねて会話の全体を表示できます。別のCADタブを選ぶと、そのタブの会話が開きます。

## ベータ版で困ったとき

- **モデルを開けない**場合は、PlasticityのMCPサーバーが `http://127.0.0.1:8982/mcp` で動いているか確認してください。接続先やPythonの場所を変える場合は、起動前に `P3CAD_PLASTICITY_MCP_URL` または `P3CAD_PYTHON` を設定します。Pythonブリッジは自動で起動します。
- **エージェントからモデルが見えない**場合は **Settings → Tools** で接続状態を確認してください。**Registered** は設定が登録済みという意味です。再起動するとビューアーの接続ポートが変わることがあります。
- **T3 Codeの設定を引き継ぐ**には **Connections → Import** を使います。プロバイダーとMCPの設定には認証情報や実行コマンドが含まれることがあるため、事前に内容を確認してください。**T3 Settings** の一部はp3cadでの動作を検証できていません。

[不具合の報告](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)には再現手順を添えてください。非公開の設計、個人のパス、トークン、ペアリングリンクは投稿前に取り除いてください。

## クレジットとライセンス

チャットとエージェントの実行基盤には[T3 Code](https://github.com/pingdotgg/t3code)を使っています。ソースコードは[MITライセンス](LICENSE)で公開しています。T3の名称やロゴには元プロジェクトの[商標ポリシー](TRADEMARK.md)が適用されます。
