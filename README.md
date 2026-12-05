# Tessera

**Describe it. Tessera finds it.** An offline annotation workbench for computer-vision
datasets. Type what you're looking for ("car", "boat", "solar panel",
"apple, orange") and every match comes back as an editable box or polygon. There's
no fixed class list, no training run and no cloud.

![Tessera 1.5](demo/Tessera_1.5_cover.png)

▶ **[Watch the 2-minute demo](demo/Tessera_1.5_showcase.mp4)**

## Download

Get the latest build from **[Releases](../../releases/latest)**:

| Platform | File |
|---|---|
| Windows 10/11 (x64) | `Tessera-1.5.0-setup.exe` (installer) or `Tessera-1.5.0-windows.zip` (portable) |
| macOS, Apple Silicon | `Tessera-1.5.0-macos-arm64.dmg` |
| macOS, Intel | `Tessera-1.5.0-macos-x86_64.dmg` |

Detection models aren't bundled. They download once from **Settings → Models** (about
1 GB), and after that everything runs offline.

The builds aren't code-signed yet. On Windows, click *More info → Run anyway* at the
SmartScreen prompt. On macOS, right-click the app and choose *Open* the first time.

## What's new in 1.5

- **Two engines:** OWLv2 for accuracy (aerial views, unusual objects, find-by-example)
  and YOLO-World for speed.
- **Bird's-eye and drone views:** aerial mAP50 went from 0.003 to 0.208, and drone shots
  from 0.151 to 0.333.
- **Learn from your boxes:** draw a couple of examples and it finds the rest, picking
  the confidence threshold for that class from your own labels.
- **Small-objects mode:** reads the photo tile by tile, for crowded or high-altitude
  shots.
- **Pixel-tight polygons** traced by SAM 2.1.
- **A desktop app** for Windows and macOS.

## Run from source

```bash
cd tessera
python run.py
```

The full guide (features, export formats, the engines, measured results, and the
assistant's security model) is in **[tessera/README.md](tessera/README.md)**. Build
scripts are in [`packaging/`](packaging/).

## Privacy

Your images are read where they sit and are never uploaded. Projects, annotations,
settings and keys stay in a local data folder that is never part of this repository.
The optional in-app assistant can read the annotator's code, but it can't change it,
and it can never read your data.

---

Demo photos are from [Unsplash](https://unsplash.com), credited in
[demo/LinkedIn_post.md](demo/LinkedIn_post.md).
