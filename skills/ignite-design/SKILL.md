---
name: ignite-design
description: Design distinctive, non-generic interfaces, brand marks, purposeful motion, and clear UI microcopy with multi-direction exploration and cross-family visual verification.
---

# Ignite Design

This built-in skill is released under IgniteRail's MIT License.

## 01 Multi-Direction Exploration (3-Proposal Gate)

Show three distinct proposals for the same representative screen. Give each its own layout, palette, typography, and motion direction. Compare how each serves the primary task, select a direction with the project owner, and lock those decisions in `DESIGN.md` before coding screens. Use purple or violet gradients only when the brand calls for them.

## 02 Design-System & Screen Architecture

Start with the manifest's `design_system` ID: `apple-hig`, `material-3`, `fluent-2`, `ibm-carbon`, `atlassian`, or `ant-design`. Lock one spacing scale and apply it to the grid, components, and responsive layouts. Prefer real product assets and relevant images to filler. Design the populated, loading, empty, error, and overflow states for each screen. Test overflow with long labels and crowded data.

## 03 Logo & Brand Mark Workflow

Sketch several silhouettes and turn the strongest concept into clean vector SVG geometry. Test it in monochrome and as a `16px` favicon to catch details that disappear. Check its crop and safe zone in square and circular avatars on both light and dark backgrounds.

## 04 Purposeful Motion & Frame-Accurate Transitions

Define the state change the motion communicates. Specify the easing curve, frame rate, and timing frame by frame, including key poses and the final resting state. Animate only the GPU-composited properties `transform` and `opacity`. Honor `prefers-reduced-motion` with an immediate or subdued transition that communicates the same result. Keep launch and demo animations code-driven with reproducible timing.

## 05 Sharp UI Microcopy

Name the action and its object on buttons, for example `Save manifest`. State the known cause of an error and give the user a concrete recovery step. Keep helper copy short and close to the field it supports. Use empty states to explain what's missing and offer the next action when one is available.

## 06 Cross-Family Visual QA & Review Gate

Ask `igniterail__test-engineer` to exercise the designed states at `390px`, `1024px`, and `1440px`. Require `0px` horizontal page overflow, tap targets of at least `44px`, and WCAG AA text contrast of at least `4.5:1`. Check reduced motion and capture viewport evidence. Run `igniterail check-review --authors <builder-model> --reviewers <reviewer-model>` and require an eligible independent reviewer from a different model family to review the tested revision.

## Curated External Design Skills Ecosystem

Inspect each upstream repository's license before installing its skills.

| Community resource | Use |
| --- | --- |
| [Huashu Design](https://github.com/alchaincyf/huashu-design) | App screens, prototypes, slides, and a curated style library |
| [Stitch Skills (Google Labs)](https://github.com/google-labs-code/stitch-skills) | Design workflows using Google Labs Stitch MCP |
| [Logo Design Skill](https://github.com/kaankiziltug/logo-design-skill) | Structured logo work from concept sketches to testing |
| [transitions.dev](https://github.com/Jakubantalik/transitions.dev) | UI transition examples and motion patterns |
| [Oil UI](https://github.com/oil-oil/oil-ui) | Exploring distinct interface directions before building |
| [Reanimate](https://github.com/NiazMorshed2007/reanimate) | Studying and rebuilding animations frame by frame |
| [Motion Graphics Skills](https://github.com/charlie947/motion-graphics-skills) | 15 code-driven motion skills for launch videos |
| [Better Microcopy](https://github.com/rileycx/better-microcopy) | Clearer buttons, dialogs, and error messages |
