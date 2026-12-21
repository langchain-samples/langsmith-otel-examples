# Diagrams

Each diagram has two files: the [Excalidraw](https://excalidraw.com) source (`.excalidraw`) and an SVG export that the READMEs embed. The SVGs include their fonts, so they render the same on GitHub as in Excalidraw.

| Diagram | Used in |
| --- | --- |
| [architecture](architecture.svg) | [README](../../README.md): how every vendor reaches LangSmith, with or without the shared collector |
| [harness](harness.svg) | [README](../../README.md): the three levels of checks |
| [elevenlabs-dataflow](elevenlabs-dataflow.svg) | [vendors/elevenlabs](../../vendors/elevenlabs/README.md) |
| [livekit-dataflow](livekit-dataflow.svg) | `vendors/livekit/README.md`, once [#4](https://github.com/langchain-samples/langsmith-otel-examples/pull/4) lands |
| [strands-dataflow](strands-dataflow.svg) | `vendors/strands/README.md`, once [#3](https://github.com/langchain-samples/langsmith-otel-examples/pull/3) lands |

## Edit one

1. Open the `.excalidraw` file in [excalidraw.com](https://excalidraw.com) (**Open**, or drag the file in) or in VS Code with the [Excalidraw extension](https://marketplace.visualstudio.com/items?itemName=pomdtr.excalidraw-editor). The SVGs also contain the scene, so opening an SVG works too.
2. Edit, then save the `.excalidraw` file over the old one.
3. Export the SVG: **Export image** → SVG, with **Background** and **Embed scene** on and dark mode off. Save it over the old SVG with the same name.
4. Check the README on GitHub, or open the SVG in a browser.

Keep the LangChain brand colors. They come from the [Macaw](https://github.com/langchain-ai/macaw-design-system) design tokens (`packages/tokens/src/tokens.css`); enter them as custom hex values in Excalidraw.

| Role | Stroke | Fill |
| --- | --- | --- |
| Vendors and apps (blue) | `#006ddd` | `#cce9ff` |
| Code you run: bridges, mapping, exporters (amber) | `#cd6002` | `#fedf89` |
| Shared collector (violet) | `#6244a0` | `#e3d9ff` |
| LangSmith (green) | `#079455` | `#acefc6` |
| Other destinations and notes (gray) | `#475569` | `#e2e8f0` |
| Warnings (red) | `#d92d20` | `#fee4e2` |
| Code listings | `#006ddd` or `#6244a0` | `#ffffff` |

Text is `#0f172a`, subtitles and notes `#475569`, and arrows `#334155`.
