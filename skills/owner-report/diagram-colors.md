# Diagram colors from a site's brand

A report diagram uses one designed palette per project, kept in that project's repository and pasted as is. Colors picked per diagram drift, clash with the brand, and stop meaning anything.

## Build the palette once

Build it as its own task, not in the middle of a report. A project with several sites picks the brand its owner sees most (usually the main site) for reports; per-site colors stay in each site's own output.

1. Read the brand colors from the site's own theme files (CSS, theme config, logo script), not from memory. Usually one key color and one accent.
2. Give each color one job. Flowchart nodes: who does the step (automatic, the owner) and its state (waiting, done, problem). Chart series: identity, in a fixed order, at most three; fold the rest into "other" or split the chart.
3. Never let color carry meaning alone: start each node label with an emoji marker (🤖 automatic, 👤 owner, ⏳ waiting, ✅ done, ⚠️ problem) and draw waiting with a dashed stroke.
4. One Mermaid block renders on both a light and a dark chat page, so each value must pass on both. Test against white, `#262624` and `#191919`.
   - Node text on its fill: 4.5:1 or more.
   - Node boundary: 3:1 or more against each page, from the fill or the stroke. A dark stroke shows a pale node on white; the fill or a light stroke shows it on dark.
   - Node fills apart from each other under simulated protanopia and deuteranopia: OKLab delta E 8 or more; a closer pair needs the dash or emoji to tell them apart.
   - Chart series: run the dataviz skill's `scripts/validate_palette.js "<hexes>" --pairs all` once per page color. The raw brand color often fails (too dark on the dark page, or chroma under 0.10); keep its hue and move lightness and chroma until it passes on all pages.
5. In `%%{init}%%` pass only the color variables (`pie1`..., `xyChart.plotColorPalette`). Never set `theme`: a fixed theme keeps lines and text dark on a dark page. Leave uncolored nodes and edges to the chat theme.
6. Render the sample diagrams on both page colors (Mermaid in a Playwright page, `theme: "default"` on white and `"dark"` on `#262624`) and look at them before writing anything down.
7. Write the palette into the repository (the `classDef` block, the chart `init` line, what each color means, and the measured numbers with the command that reproduces them), and point the repository's `CLAUDE.md` at it so every thread pastes it.
