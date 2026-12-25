# The repository's social image

GitHub shows this image wherever someone shares a link to the repository. None is set today,
so GitHub draws its own card. The [image in `docs/launch/github`](../github/social-preview.png)
is a placeholder about an invented company and should not be uploaded.

Use the drawing and words of the [website's card](../../../site/social/card.svg), so that a
link to the repository and a link to exograph.ai look like one project.

## The file

- PNG, 1280 × 640 pixels, under 1 MB, with a solid background. These are
  [GitHub's limits and recommendations](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview).
- Everything stays at least 60 pixels from each edge, since some sites crop.

## What is on it

| Element | Start of the baseline (x, y) | Type | Colour |
| --- | --- | --- | --- |
| `Exograph` | 80, 110 | 40 px bold sans-serif | `#101010` |
| `The model is` | 76, 290 | 75 px bold sans-serif, tracking −3 | `#101010` |
| `one node.` | 76, 390 | 96 px italic serif, tracking −4 | `#080808` |
| `Open-source memory for people and AI agents` | 80, 550 | 30 px sans-serif | `#101010` |
| The drawing: the last `<g>` of `card.svg` | `translate(700 138) scale(1.07)` | | As in the file |

The background is `#ffffff`.

**Leave out** anything that changes or needs a footnote: version, platforms, stars, benchmark
scores, "private", "secure", "verified". Leave out screenshots too. One of the UI would show
notes, and an invented one would need a label to say so.

**Alt text,** wherever a site asks for it: "Exograph. The model is one node. Open-source memory
for people and AI agents."

## Before uploading

Render the SVG with Chrome, as [the website's README](../../../site/README.md) does for its
card, but with `--window-size=1280,640`. Then check that

- `file` says 1280 x 640 and the size is under 1 MB;
- all four lines can be read when the image is 400 pixels wide;
- no text touches the drawing. Fonts differ between machines, so look at the PNG itself.

## After uploading

Only an admin can upload it: **Settings → General → Social preview → Edit**. Then this prints
`true`:

```sh
gh repo view bigthonk/exograph --json usesCustomOpenGraphImage --jq .usesCustomOpenGraphImage
```

Share the link in a private message to yourself to see the card. Sites keep old cards for a
while, so an old one there does not mean that the upload failed.
