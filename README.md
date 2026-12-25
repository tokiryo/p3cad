# <img src="apps/web/public/icon-192x192.png" width="42" align="center" alt=""> p3cad

**A local 3D workspace for Plasticity where each CAD tab keeps its own conversation.**

[日本語](README.ja.md) · [Releases](https://github.com/tokiryo/p3cad/releases) · [Report a bug](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml)

Explaining a fillet, rib, or clearance gap in words alone gets tedious fast. In p3cad, you freeze the 3D view, circle or label the exact spot, and drop that snapshot straight into the prompt. Open another part or STEP file in a new tab and the chat switches with it. Return to the first tab and pick up right where you left off.

**Source beta · macOS · local browser.** There is no installer yet—this beta runs from source in a local browser on macOS and requires your own installation of Plasticity. p3cad is an unofficial fork of [T3 Code](https://github.com/pingdotgg/t3code). It is independent of Plasticity and is not affiliated with, endorsed by, or maintained by T3 Tools, Inc.

## Run locally

- **Plasticity** running on macOS with its **Code Mode MCP** server enabled (`http://127.0.0.1:8982/mcp` by default). p3cad uses that connection to load and tessellate geometry, including `.step` and `.stp` files.
- **[Vite+](https://viteplus.dev/guide/)** (`vp`) and **Python 3**.
- **Network access**—the viewport loads Three.js and fonts from the web, and chat connects to your chosen provider.

```sh
git clone --depth 1 --branch p3cad-v0.1.0-beta.1 https://github.com/tokiryo/p3cad.git
cd p3cad
vp i
vp run dev --home-dir "$HOME/.p3cad-dev" --no-seed
```

If you downloaded a source archive from [Releases](https://github.com/tokiryo/p3cad/releases), extract it, open a terminal in that folder, and run from `vp i`.

Open the pairing URL printed in your terminal in a browser and **keep that link private**. The flags above store p3cad data in `~/.p3cad-dev` and skip copying your existing T3 Code chat history.

## Try it with a part

1. **Open a copy of a model.** Click the folder button at the top right (`⌘O`) to open a **copy** of a `.plasticity`, `.step`, or `.stp` file, or pick the live Plasticity scene from the start page. Drag to orbit, click the view cube to snap standard views, or inspect parts with **Fit**, **Ortho**, **Ghost**, **Measure**, and the **Objects** tree. A blue dot marks live sync with Plasticity.
2. **Connect a provider and CAD tools.** Open **Settings** (gear icon or `⌘,`), choose an agent provider under **Providers**, and sign in if prompted. To let the agent inspect the scene and use CAD tools, go to **General → Connections → Plasticity MCP** and click **Set up**.
3. **Mark up the viewport.** Click the blue camera in the composer to freeze the current view. Sketch with the pen or add a short text label over the detail you want to discuss, then click **Keep** to attach the image to your draft.
4. **Check and ask.** Review the attached snapshot before sending, since your provider receives both the image and the prompt. Try asking _“The lid catches near the circled rib. Which two clearances should I check first? Leave the model unchanged.”_
5. **Switch parts without losing context.** Click **Chat** (`⌘J`) to expand the full conversation over the 3D view, or collapse it back to the docked composer while you orbit. Each CAD tab holds its own thread.

## Beta notes

- **Work on copies first.** In live sync, hiding or showing objects in p3cad can carry back to the open document in Plasticity. Agents with Plasticity MCP enabled can also run CAD operations.
- **Model won't load?** Confirm Plasticity's Code Mode MCP server is listening at `http://127.0.0.1:8982/mcp`. The local Python bridge starts automatically. If your MCP URL or Python 3 binary is non-standard, set `P3CAD_PLASTICITY_MCP_URL` or `P3CAD_PYTHON` before starting p3cad.
- **Agent can't reach the viewer after a restart?** **Registered** under **Connections** means the MCP entries are saved, while the local viewer bridge can bind a new port when the server restarts. Check live tool status in **Settings → Tools**.
- **Importing local T3 Code settings.** The optional **Import** button under **Connections → T3 Code** copies provider and MCP configuration from a local T3 Code setup. Review those settings beforehand, as they can include credentials and shell commands. Some options under **T3 Settings** have not been tested in p3cad.
- **Open chat from a CAD tab.** Opening a T3 Code draft URL directly can leave the composer hidden. Open your model and click **Chat**.

Found a bug? [Report an issue](https://github.com/tokiryo/p3cad/issues/new?template=bug_report.yml) with steps to reproduce. Strip confidential designs or screenshots, personal file paths, tokens, and pairing links before posting.

## Credits and license

p3cad builds on the chat and agent runtime from [T3 Code](https://github.com/pingdotgg/t3code). It is an unofficial fork, independent of Plasticity, and is not affiliated with, endorsed by, or maintained by T3 Tools, Inc. Source code is available under the [MIT License](LICENSE). T3 names, logos, and branding remain subject to the upstream [trademark policy](TRADEMARK.md).
