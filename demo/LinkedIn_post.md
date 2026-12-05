# LinkedIn post: Tessera 1.5

Describe it. Tessera finds it.

I just shipped Tessera 1.5, my offline auto-annotation workbench for computer-vision datasets. You type what you're looking for ("car", "boat", "solar panel", "apple, orange") and every match comes back as an editable box or polygon. There's no fixed class list, no training run, and no cloud.

What's new in 1.5:
🔹 Two detection engines: OWLv2 for accuracy and YOLO-World for speed.
🔹 Bird's-eye and drone views: aerial mAP50 went from 0.003 to 0.208, and drone shots from 0.151 to 0.333.
🔹 Learn from your boxes: draw two examples and it finds the rest, then sets the confidence threshold for that class from your own labels. On a pill-counting set, F1 went from 0.00 to 0.83.
🔹 Small-objects mode reads a photo tile by tile, for crowded or high-altitude shots.
🔹 Pixel-tight polygons traced by SAM 2.1.
🔹 A real Windows desktop app with an installer. It runs fully offline, so there's no API key and no per-image bill.

Everything in the video runs on a laptop CPU. Detection waits are sped up and labelled with the real time.

What would you annotate with it? 👇

#ComputerVision #MachineLearning #DeepLearning #ObjectDetection #DataAnnotation #OpenVocabulary #AI #Python

---

Photos (Unsplash License): Ivana Cajina, Gowtham AGM, Mehdi Sepehri, Willian Justen de Vasconcellos, Anders J, Hal Gatewood, m, Ruth Leong.

Full photo credits:
- Parking lot (aerial): Ivana Cajina, https://unsplash.com/photos/WPVtT0MEM00
- Apples and oranges: Gowtham AGM, https://unsplash.com/photos/KQOE-ZnM-Vg
- Birds: Mehdi Sepehri, https://unsplash.com/photos/cX0Yxw38cx8
- Boats from a drone: Willian Justen de Vasconcellos, https://unsplash.com/photos/7qNJJOkJDH8
- Solar farm: Anders J, https://unsplash.com/photos/hxUcl0nUsIY
- Pills: Hal Gatewood, https://unsplash.com/photos/iPl3q-gEGzY
- Car park: m, https://unsplash.com/photos/vMneecAwo34
- Crosswalk: Ruth Leong, https://unsplash.com/photos/MEEnNYnbmPE
