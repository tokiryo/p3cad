# <img src="apps/web/public/icon-192x192.png" width="42" align="center" alt=""> p3cad

**A local workspace for viewing Plasticity models in 3D, with a separate agent chat for each CAD tab.**

[日本語](README.ja.md) · [Releases](https://github.com/tokiryo/p3cad/releases) · [Report a bug](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)

It can be hard to describe exactly which rib or boss you mean, or where two parts interfere. In p3cad, you can freeze the 3D view, circle the spot, and attach the image to your question. Open another part or STEP file in a new tab and the chat switches with it. Return to the first tab and pick up right where you left off.

**[Download for Mac (Apple silicon DMG)](https://github.com/tokiryo/p3cad/releases/download/p3cad-v0.1.0-beta.4/p3cad-0.1.0-beta.4-mac-arm64.dmg)** · [SHA-256](https://github.com/tokiryo/p3cad/releases/download/p3cad-v0.1.0-beta.4/p3cad-0.1.0-beta.4-mac-arm64.dmg.sha256)

Apple silicon (M series) Macs running macOS 13 or later only · Beta 4 · **Not notarized by Apple**

Open the DMG, drag **p3cad** to **Applications**, and launch it from there. Because this beta is not notarized by Apple (ad hoc signed), macOS may block the first launch since it cannot verify the developer. Only proceed if you trust the download, following [Apple's guidance](https://support.apple.com/en-us/102445).

The CAD viewer requires **Python 3** on your Mac. Viewing `.plasticity` files and live sync still require **Plasticity** with **Code Mode MCP** enabled (`http://127.0.0.1:8982/mcp` by default). When p3cad cannot connect to Plasticity, you can still open `.step` and `.stp` files as a single mesh (without the per-part hierarchy) on a Mac with [uv](https://docs.astral.sh/uv/getting-started/installation/) (`uvx`) installed by clicking **Set up** under **Settings → General → Connections → Cegitsu MCP**.

p3cad is an unofficial fork of [T3 Code](https://github.com/pingdotgg/t3code). It is independent of Plasticity and is not affiliated with, endorsed by, or maintained by T3 Tools, Inc.

## Run from source (optional)

You can also run p3cad from source on your Mac and open it in a browser instead of using the DMG app. You'll need:

- **Plasticity** running with its **Code Mode MCP** server enabled (`http://127.0.0.1:8982/mcp` by default), or **[uv](https://docs.astral.sh/uv/getting-started/installation/)** (`uvx`) to open `.step` / `.stp` files without Plasticity.
- **[Vite+](https://viteplus.dev/guide/)** (`vp`) and **Python 3**.
- **Network access**—chat connects to your chosen provider, and initial Cegitsu MCP setup downloads Cegitsu from GitHub.

```sh
git clone --depth 1 --branch p3cad-v0.1.0-beta.4 https://github.com/tokiryo/p3cad.git
cd p3cad
vp i
vp run dev --home-dir "$HOME/.p3cad-dev" --no-seed
```

If you downloaded a source archive from [Releases](https://github.com/tokiryo/p3cad/releases), extract it, open a terminal in that folder, and run from `vp i`.

Open the pairing URL printed in your terminal in a browser and **keep that link private**. The flags above store p3cad data in `~/.p3cad-dev` and skip copying your existing T3 Code chat history.

## Open a model and ask your agent

1. **Open a copy of a model.** Click the folder button at the top right (`⌘O`) to open a **copy** of a `.plasticity`, `.step`, or `.stp` file, or pick the live Plasticity scene from the start page. Drag to orbit or click the view cube at the top right to change views. Inspect the model using **Fit**, **Ortho**, **Ghost**, and **Measure** in the top bar or the **Objects** tree on the left. A blue dot marks live sync with Plasticity.
2. **Connect a provider and CAD tools.** Open **Settings** (gear icon at the top left or `⌘,`), choose an agent provider under **Providers**, and sign in. To let the agent inspect the scene and use CAD tools, go to **General → Connections → Plasticity MCP** and click **Set up**. To open `.step` / `.stp` files without Plasticity, click **Set up** beside **Cegitsu MCP** on the same screen.
3. **Mark up the viewport.** Click the blue camera in the composer to freeze the current view. Circle a detail with the pen or add a short text label, then click **Keep** to attach the image to that tab's draft.
4. **Review the attachment and ask your question.** Check the image before sending. Your chosen provider may receive both the image and your prompt. Try asking _“The lid catches near the circled rib. Which two clearances should I check first? Leave the model unchanged.”_
5. **Switch conversations by switching tabs.** Click **Chat** (`⌘J`) in the top bar to expand the full conversation over the 3D view. Close it to keep chatting in the composer at the bottom while you rotate the model. Each CAD tab keeps its own conversation.

## Beta notes

- **Work on copies first.** During live sync, showing or hiding an object in p3cad also changes its visibility in the open Plasticity document. With Plasticity MCP enabled, agents can run CAD operations too. We recommend making a copy of important files before giving an agent access to them.
- **Model won't load?** For `.plasticity` files and live sync, make sure Plasticity is running and **Code Mode MCP** is listening on `http://127.0.0.1:8982/mcp`. To open `.step` / `.stp` files when Plasticity cannot be reached, make sure `uvx` is installed on your Mac and click **Set up** under **Settings → General → Connections → Cegitsu MCP**. The local Python bridge starts automatically. If your MCP URL or Python 3 binary is non-standard, set `P3CAD_PLASTICITY_MCP_URL` or `P3CAD_PYTHON` before starting p3cad.
- **Agent can't reach the viewer after a restart?** **Registered** under **Connections** means the MCP entries are saved, while the local viewer bridge can bind a new port when the server restarts. Check live tool status in **Settings → Tools**.
- **Importing local T3 Code settings.** The optional **Import** button under **Connections → T3 Code** copies provider and MCP configuration from a local T3 Code setup. Review those settings beforehand, as they can include credentials and shell commands. Some options under **T3 Settings** have not been tested in p3cad.
- **Open chat from a CAD tab.** Opening a T3 Code draft URL directly can leave the composer hidden. Open your model and click **Chat**.

Found a bug? [Report an issue](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml) with steps to reproduce. Strip confidential designs or screenshots, personal file paths, tokens, and pairing links before posting.

## Credits and license

p3cad builds on the chat and agent runtime from [T3 Code](https://github.com/pingdotgg/t3code). It is an unofficial fork, independent of Plasticity, and is not affiliated with, endorsed by, or maintained by T3 Tools, Inc. Source code is available under the [MIT License](LICENSE). T3 names, logos, and branding remain subject to the upstream [trademark policy](TRADEMARK.md).
