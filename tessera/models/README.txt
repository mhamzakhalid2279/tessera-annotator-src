Optional models. Tessera works without any of these.

────────────────────────────────────────────────────────────────────────────
0. The easy way (1.5+): Settings → Models
────────────────────────────────────────────────────────────────────────────

Settings → Models lists every model Tessera can use, says which are installed,
and downloads the ones you pick — once, from the publisher's own URL — into the
models folder shown there. From a terminal the same thing is:

    python -m core.models status
    python -m core.models fetch            (the recommended set)
    python -m core.models fetch owlv2 sam2

Files are looked for in, first match wins:
    $TESSERA_MODELS, <data home>/models, this folder, the app folder.

  world-l   yolov8l-worldv2.pt            fast engine, any word          94 MB
  clip-b32  clip/ViT-B-32.pt              text encoder for the above    354 MB
  owlv2     owlv2-base-patch16-ensemble/  accurate engine + examples    620 MB
  sam2      sam2.1_s.pt                   polygon outlines from boxes    92 MB
  world-x   yolov8x-worldv2.pt            optional larger fast engine

────────────────────────────────────────────────────────────────────────────
1. Object detector  — the single biggest quality win
────────────────────────────────────────────────────────────────────────────

Gives the refiner a tight box before it decides where the edge is. This is what
stops an object being merged with the shadow it sits on, which colour alone
cannot separate. Measured on exactly that case: 0.75 -> 0.98 IoU.

It also powers auto-annotation: type a class name and it finds every instance
across your images.

Easiest route:

    pip install ultralytics

It fetches a small YOLO checkpoint on first use and Tessera picks it up. If you
already do CV work you probably have this installed.

Or drop a YOLO-family ONNX file in this folder. Any of these names is found
automatically, and any other *.onnx here is tried as a fallback:

    yolov8n.onnx  yolov8s.onnx  yolo11n.onnx  yolov5n.onnx  yolov5s.onnx
    detector.onnx

Both common output layouts are handled, so an export from v5, v8 or v11 all
work: [1, 4+classes, anchors] and [1, anchors, 5+classes]. Class names assume
the 80 COCO classes. You also need:

    pip install onnxruntime

For arbitrary class names rather than the 80 COCO nouns, Tessera uses an
open-vocabulary checkpoint (YOLO-World / YOLOE) automatically when ultralytics
is installed. The name is in config.DETECT["world_model"]; ultralytics fetches
it on first use.

If your objects are not COCO classes and you would rather not download a
world model, train a detector and export it here, or leave this layer off —
snapping still works from colour alone.

────────────────────────────────────────────────────────────────────────────
2. SAM  — strongest edge quality
────────────────────────────────────────────────────────────────────────────

Drop a matching encoder and decoder pair here:

    encoder: mobile_sam_encoder.onnx  sam_encoder.onnx
             efficient_sam_encoder.onnx  encoder.onnx
    decoder: mobile_sam_decoder.onnx  sam_decoder.onnx
             efficient_sam_decoder.onnx  decoder.onnx

Plus  pip install onnxruntime.

────────────────────────────────────────────────────────────────────────────

Restart Tessera after adding anything. Settings > Drawing > Edge snapping shows
what was found. If a model fails at runtime Tessera falls back to the next
method rather than losing your stroke, so a bad file cannot cost you work.
