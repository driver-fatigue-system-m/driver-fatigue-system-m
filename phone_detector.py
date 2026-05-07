import os
from functools import lru_cache
from pathlib import Path

from ultralytics import YOLO


ROOT_DIR = Path(__file__).resolve().parent
PHONE_MODEL_PATH = Path(os.getenv("PHONE_MODEL_PATH", ROOT_DIR / "models" / "yolo26n.pt"))


@lru_cache(maxsize=1)
def load_phone_model(model_path=str(PHONE_MODEL_PATH)):
    return YOLO(model_path)


def _find_cell_phone_class_ids(model):
    names = getattr(model, "names", {})
    if isinstance(names, dict):
        items = names.items()
    else:
        items = enumerate(names)

    return [
        int(class_id)
        for class_id, class_name in items
        if str(class_name).strip().lower() == "cell phone"
    ]


@lru_cache(maxsize=1)
def cell_phone_class_ids():
    model = load_phone_model()
    return _find_cell_phone_class_ids(model)


def detect_phones(frame):
    model = load_phone_model()
    class_ids = cell_phone_class_ids()
    if not class_ids:
        return frame

    results = model(frame, classes=class_ids, verbose=False)
    return results[0].plot()
