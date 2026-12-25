# <img src="apps/web/public/icon-192x192.png" width="42" align="center" alt=""> p3cad

**A 3D workspace for Plasticity with a conversation for each CAD tab.**

[日本語](README.ja.md) · [Releases](https://github.com/tokiryo/p3cad/releases) · [Report a bug](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)

Open a model, circle a detail, and ask your agent about it. Switch to another part and the chat follows the tab. Come back to the first part and pick up where you left off.

**Source beta · macOS · local browser.** This release includes source code only. You'll need your own installation of Plasticity. p3cad is an unofficial fork of [T3 Code](https://github.com/pingdotgg/t3code). It is independent of Plasticity and is not affiliated with, endorsed by, or maintained by T3 Tools, Inc.

## Run locally

Install [Vite+](https://viteplus.dev/guide/) and Python 3. Start Plasticity with its Code Mode MCP server enabled. The viewer uses that connection to load geometry, including STEP files. It also loads Three.js and fonts from the web.

```sh
git clone --depth 1 --branch p3cad-v0.1.0-beta.1 https://github.com/tokiryo/p3cad.git
cd p3cad
vp i
vp run dev --home-dir "$HOME/.p3cad-dev" --no-seed
```

Open the pairing link printed in your terminal. Keep it private. This command uses a separate data directory and skips copying your existing chat history. If you downloaded a source archive, open a terminal in its extracted folder and start at `vp i`.

## Try it with a part

1. Open a **copy** of a `.plasticity`, `.step`, or `.stp` file using the folder button. Drag to orbit or select a face on the view cube. The blue dot marks live sync. Visibility changes can carry back to the active Plasticity document.
2. Choose a provider under **Settings → Providers** and sign in if prompted. To let an agent use the CAD tools, choose **Settings → General → Connections → Plasticity MCP → Set up**.
3. Click the blue camera in the composer, mark the area you want to discuss, and choose **Keep**. Check the attachment before sending. Your provider may receive the image and prompt.
4. Ask a specific question. For example, “The lid catches near the circled rib. Which two clearances should I measure first? Leave the model unchanged.”
5. Open **Chat** to read the full conversation over the model. Switch CAD tabs to move between conversations.

## Beta notes

- **Model won't load?** Check that Plasticity's MCP server is listening at `http://127.0.0.1:8982/mcp`. If needed, set `P3CAD_PLASTICITY_MCP_URL` or `P3CAD_PYTHON` before starting p3cad. The Python bridge starts automatically.
- **Agent can't see the model?** “Registered” means the tools are configured. Check their status in **Settings → Tools**, especially after restarting the server. The viewer bridge can change ports.
- **Already using T3 Code?** The optional **Import** action under **Connections** copies provider and MCP configuration from your local settings. Review those settings first, as they can include credentials and commands. Some options under **T3 Settings** are untested in p3cad.

[Report a problem](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml) with the steps to reproduce it. Remove private designs, paths, tokens, and pairing links before posting.

## Credits and license

p3cad builds on the chat and agent runtime from [T3 Code](https://github.com/pingdotgg/t3code). The source is available under the [MIT license](LICENSE). The upstream [trademark policy](TRADEMARK.md) applies to T3 branding.
