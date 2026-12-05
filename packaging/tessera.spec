# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for the Tessera desktop app (Windows and macOS).

    pyinstaller packaging/tessera.spec --noconfirm

Environment:
    TESSERA_BUNDLE_MODELS   folder whose weights are copied into the app so it
                            works fully offline on first launch (optional)
"""
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

HERE = Path(SPECPATH).resolve()
SRC = HERE.parent / "tessera"
sys.path.insert(0, str(SRC))
import config  # noqa: E402

datas = []
# the web UI, plus the source the in-app assistant is allowed to READ
for sub in ("core",):
    for p in (SRC / sub).rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            datas.append((str(p), str(p.parent.relative_to(SRC))))
datas.append((str(SRC / "config.py"), "."))
datas.append((str(SRC / "README.md"), "."))
datas.append((str(SRC / "models" / "README.txt"), "models"))

datas += collect_data_files("ultralytics")              # model yamls, trackers
datas += collect_data_files("clip")                     # BPE vocabulary
datas += collect_data_files("webview")
datas += collect_data_files("transformers", includes=["**/*.json"])
datas += collect_data_files("kernels")                  # transformers 5 reads its json at import
# transformers checks installed versions through importlib.metadata
for _dist in ("transformers", "tokenizers", "safetensors", "huggingface_hub", "torch",
              "numpy", "tqdm", "regex", "requests", "packaging", "filelock", "pyyaml",
              "kernels", "ultralytics", "opencv-python", "pillow"):
    try:
        datas += copy_metadata(_dist)
    except Exception:
        pass

hidden = ["core." + p.stem for p in (SRC / "core").glob("*.py") if p.stem != "__init__"]
hidden += ["llm." + p.stem for p in (SRC / "llm").glob("*.py") if p.stem != "__init__"]
hidden += collect_submodules("transformers.models.owlv2")
hidden += collect_submodules("transformers.models.owlvit")
hidden += ["clip", "openpyxl", "cryptography", "pillow_heif", "run"]

# Optional: bundle weights so the app runs with no download at all
bundle = os.environ.get("TESSERA_BUNDLE_MODELS")
if bundle:
    for p in Path(bundle).rglob("*"):
        if p.is_file() and not p.name.endswith(".part"):
            datas.append((str(p), str(Path("models") / p.parent.relative_to(bundle))))

excludes = ["tensorflow", "tensorboard", "jax", "IPython", "jupyter", "notebook",
            "pytest", "tkinter", "sphinx", "torch.utils.tensorboard"]

# torchvision loads its compiled ops (_C_stable.pyd: nms, roi_align …) by file
# path at runtime, so the import scan never sees them. Without them both
# engines fail with "operator torchvision::nms does not exist".
import importlib.util as _ilu
binaries = []
_tv = Path(_ilu.find_spec("torchvision").origin).parent
for _p in list(_tv.glob("*.pyd")) + list(_tv.glob("*.dll")) + list(_tv.glob("*.so")) + list(_tv.glob("*.dylib")):
    binaries.append((str(_p), "torchvision"))

a = Analysis(
    [str(SRC / "app.py")],
    pathex=[str(SRC)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

icon = str(HERE / ("tessera.icns" if sys.platform == "darwin" else "tessera.ico"))
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Tessera",
    console=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Tessera", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Tessera.app",
        icon=icon,
        bundle_identifier="app.tessera.workbench",
        version=config.VERSION,
        info_plist={
            "CFBundleShortVersionString": config.VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
