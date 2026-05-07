import os
import time
from functools import lru_cache
from pathlib import Path

import cv2
from ultralytics import YOLO


ROOT_DIR = Path(__file__).resolve().parent
MODEL_PATH = Path(os.getenv("FATIGUE_MODEL_PATH", ROOT_DIR / "models" / "fatigue.pt"))

COLORS = {
    "Awake": (0, 255, 0),
    "Drowsy": (0, 0, 255),
    "Yawn": (0, 165, 255),
    "No Detection": (148, 163, 184),
}


@lru_cache(maxsize=1)
def load_model(model_path=str(MODEL_PATH)):
    return YOLO(model_path)


def class_name(model, class_id):
    names = getattr(model, "names", {})
    if isinstance(names, dict):
        return names.get(class_id, str(class_id))
    try:
        return names[class_id]
    except Exception:
        return str(class_id)


def normalize_status(label):
    text = str(label).strip().lower()
    if "yawn" in text:
        return "Yawn"
    if "drows" in text or "sleep" in text or "closed" in text:
        return "Drowsy"
    if "awake" in text or "open" in text or "alert" in text:
        return "Awake"
    return "No Detection"


def choose_status(statuses):
    if "Yawn" in statuses:
        return "Yawn"
    if "Drowsy" in statuses:
        return "Drowsy"
    if "Awake" in statuses:
        return "Awake"
    return "No Detection"


def draw_status_banner(frame, status):
    color = COLORS.get(status, COLORS["No Detection"])
    height, width = frame.shape[:2]
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (width, 66), (12, 38, 85), -1)
    cv2.addWeighted(overlay, 0.68, frame, 0.32, 0, frame)
    cv2.circle(frame, (28, 34), 10, color, -1, cv2.LINE_AA)
    cv2.putText(
        frame,
        f"Status: {status}",
        (48, 42),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.85,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        time.strftime("%Y-%m-%d %H:%M:%S"),
        (max(width - 285, 48), 42),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        (219, 234, 254),
        2,
        cv2.LINE_AA,
    )


def detect_fatigue(frame, confidence=0.5):
    model = load_model()
    results = model(frame, conf=confidence, verbose=False)
    result = results[0]
    annotated = frame.copy()
    statuses = []
    detections = []

    for box in result.boxes:
        class_id = int(box.cls[0])
        raw_label = class_name(model, class_id)
        status = normalize_status(raw_label)
        statuses.append(status)

        x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().astype(int)
        conf = float(box.conf[0])
        color = COLORS.get(status, (255, 255, 255))
        label = f"{status} {conf:.2f}"

        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 3)
        cv2.putText(
            annotated,
            label,
            (x1, max(y1 - 12, 24)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            color,
            2,
            cv2.LINE_AA,
        )
        detections.append(
            {
                "status": status,
                "raw_label": str(raw_label),
                "confidence": conf,
                "box": (x1, y1, x2, y2),
            }
        )

    current_status = choose_status(statuses)
    draw_status_banner(annotated, current_status)
    return annotated, current_status, detections


def run_camera(camera_index=0, confidence=0.5):
    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera index {camera_index}.")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            annotated, _, _ = detect_fatigue(frame, confidence=confidence)
            cv2.imshow("YOLO Fatigue Detection", annotated)
            if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    run_camera()
