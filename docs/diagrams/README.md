# Diagrams

Each diagram has two files: the [Excalidraw](https://excalidraw.com) source (`.excalidraw`) and an SVG export that the READMEs embed. The SVGs include their fonts, so they render the same on GitHub as in Excalidraw.

| Diagram | Used in |
| --- | --- |
| [architecture](architecture.svg) | [README](../../README.md): how every vendor reaches LangSmith, with or without the shared collector |
| [harness](harness.svg) | [README](../../README.md): the three levels of checks |
| [elevenlabs-dataflow](elevenlabs-dataflow.svg) | [vendors/elevenlabs](../../vendors/elevenlabs/README.md) |
| [livekit-dataflow](livekit-dataflow.svg) | [vendors/livekit](../../vendors/livekit/README.md) |
| [strands-dataflow](strands-dataflow.svg) | [vendors/strands](../../vendors/strands/README.md) |

## Edit one

1. Open the `.excalidraw` file in [excalidraw.com](https://excalidraw.com) (**Open**, or drag the file in) or in VS Code with the [Excalidraw extension](https://marketplace.visualstudio.com/items?itemName=pomdtr.excalidraw-editor). The SVGs also contain the scene, so opening an SVG works too.
2. Edit, then save the `.excalidraw` file over the old one.
3. Export the SVG: **Export image** → SVG, with **Background** and **Embed scene** on and dark mode off. Save it over the old SVG with the same name.
4. Check the README on GitHub, or open the SVG in a browser.

Keep the existing colors: blue for vendors and apps, yellow for code you run (bridges, mapping), violet for the collector, green for LangSmith, gray for other destinations and notes.
