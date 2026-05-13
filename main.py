import os
import time
from collections import deque
from datetime import datetime
from functools import lru_cache
import io
from pathlib import Path
import threading

import cv2
from ultralytics import YOLO

try:
    from openpyxl import Workbook, load_workbook
except Exception:
    Workbook = None
    load_workbook = None


ROOT_DIR = Path(__file__).resolve().parent
MODEL_PATH = Path(os.getenv("FATIGUE_MODEL_PATH", ROOT_DIR / "models" / "fatigues.pt"))
LOG_FILE = Path(os.getenv("FATIGUE_LOG_FILE", ROOT_DIR / "Driver_Log.xlsx"))
MAX_LOG_BYTES = int(os.getenv("FATIGUE_MAX_LOG_BYTES", 50 * 1024 * 1024))
LOG_COLUMNS = ["timestamp", "email", "event_type"]
DEFAULT_DRIVER_EMAIL = os.getenv("LOCAL_DRIVER_EMAIL", "local_driver@example.com").strip().lower()
DROWSY_ALARM_PATH = Path(os.getenv("DROWSY_ALARM_PATH", ROOT_DIR / "alarm1.mp3"))
YAWN_ALARM_PATH = Path(os.getenv("YAWN_ALARM_PATH", ROOT_DIR / "alarm2.mp3"))
YAWN_CONFIDENCE_THRESHOLD = float(os.getenv("FATIGUE_YAWN_CONFIDENCE_THRESHOLD", 0.65))
RECORDINGS_DIR = Path(os.getenv("FATIGUE_RECORDINGS_DIR", ROOT_DIR / "recordings"))
RECORDINGS_MAX_BYTES = int(os.getenv("FATIGUE_RECORDINGS_MAX_BYTES", 1024 * 1024 * 1024))
DROWSY_TRIGGER_SECONDS = float(os.getenv("FATIGUE_DROWSY_TRIGGER_SECONDS", 3.0))
RECORDING_PRE_SECONDS = float(os.getenv("FATIGUE_RECORDING_PRE_SECONDS", 3.0))
RECORDING_TOTAL_SECONDS = float(os.getenv("FATIGUE_RECORDING_TOTAL_SECONDS", 15.0))
LOG_LOCK = threading.Lock()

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


class AlarmPlayer:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_played = {"Drowsy": 0.0, "Yawn": 0.0}
        self.cooldown_seconds = 2.0
        self.mixer = None
        self.sounds = {}
        self._load_sounds()

    def _load_sounds(self):
        try:
            import pygame

            pygame.mixer.init()
            self.mixer = pygame.mixer
            paths = {
                "Drowsy": DROWSY_ALARM_PATH,
                "Yawn": YAWN_ALARM_PATH,
            }
            for event_type, path in paths.items():
                if path.exists():
                    self.sounds[event_type] = pygame.mixer.Sound(str(path))
        except Exception as exc:
            self.mixer = None
            self.sounds = {}
            print(f"MP3 alarm playback is unavailable: {exc}")

    def play(self, event_type):
        now = time.time()
        with self.lock:
            if now - self.last_played.get(event_type, 0.0) < self.cooldown_seconds:
                return
            self.last_played[event_type] = now
        threading.Thread(target=self._play_background, args=(event_type,), daemon=True).start()

    def stop(self, event_type):
        try:
            if self.mixer and event_type in self.sounds:
                self.sounds[event_type].stop()
        except Exception:
            pass

    def _play_background(self, event_type):
        try:
            if self.mixer and event_type in self.sounds:
                self.sounds[event_type].play()
                return
        except Exception:
            pass

        try:
            import winsound

            frequency = 1400 if event_type == "Drowsy" else 1000
            winsound.Beep(frequency, 650)
        except Exception:
            pass


ALARM_PLAYER = AlarmPlayer()


def highest_confidence(detections, status):
    return max(
        (float(item.get("confidence", 0.0)) for item in detections if item.get("status") == status),
        default=0.0,
    )


def workbook_bytes_after_append(email, event_type, timestamp):
    if Workbook is None or load_workbook is None:
        raise RuntimeError("openpyxl is required for Driver_Log.xlsx logging.")

    if LOG_FILE.exists():
        workbook = load_workbook(LOG_FILE)
    else:
        workbook = Workbook()
        workbook.remove(workbook.active)

    sheet_name = timestamp.strftime("%Y-%m-%d")
    if sheet_name not in workbook.sheetnames:
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(LOG_COLUMNS)
    else:
        sheet = workbook[sheet_name]
        if sheet.max_row == 0:
            sheet.append(LOG_COLUMNS)

    sheet.append([timestamp.strftime("%Y-%m-%d %H:%M:%S"), email, event_type])
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def log_detection(email, event_type):
    if event_type not in {"Drowsy", "Yawn"}:
        return False, "Unsupported event type."

    email = (email or DEFAULT_DRIVER_EMAIL).strip().lower()
    timestamp = datetime.now()

    with LOG_LOCK:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size >= MAX_LOG_BYTES:
            return False, "Driver_Log.xlsx has reached the 50MB limit."

        try:
            data = workbook_bytes_after_append(email, event_type, timestamp)
            if len(data) > MAX_LOG_BYTES:
                return False, "This event would exceed the 50MB Excel log limit."
            LOG_FILE.write_bytes(data)
        except Exception as exc:
            return False, f"Could not write Driver_Log.xlsx: {exc}"

    return True, f"{event_type} logged at {timestamp:%H:%M:%S}."


class FatigueEventHandler:
    def __init__(
        self,
        email=DEFAULT_DRIVER_EMAIL,
        drowsy_seconds=DROWSY_TRIGGER_SECONDS,
        yawn_confidence_threshold=YAWN_CONFIDENCE_THRESHOLD,
    ):
        self.email = email
        self.drowsy_seconds = float(drowsy_seconds)
        self.yawn_confidence_threshold = float(yawn_confidence_threshold)
        self.drowsy_started_at = None
        self.drowsy_event_open = False
        self.yawn_active = False

    def update(self, status, detections):
        now = time.time()
        events = []
        yawn_confidence = highest_confidence(detections, "Yawn")

        if status == "Yawn" and yawn_confidence >= self.yawn_confidence_threshold:
            if not self.yawn_active:
                events.append("Yawn")
            self.yawn_active = True
        else:
            self.yawn_active = False

        if status == "Drowsy":
            if self.drowsy_started_at is None:
                self.drowsy_started_at = now
            elif now - self.drowsy_started_at >= self.drowsy_seconds and not self.drowsy_event_open:
                events.append("Drowsy")
                self.drowsy_event_open = True
        else:
            ALARM_PLAYER.stop("Drowsy")
            self.drowsy_started_at = None
            self.drowsy_event_open = False

        for event_type in events:
            ok, message = log_detection(self.email, event_type)
            print(message)
            if ok:
                ALARM_PLAYER.play(event_type)

        return events


class DrowsyEventRecorder:
    def __init__(
        self,
        output_dir=RECORDINGS_DIR,
        max_bytes=RECORDINGS_MAX_BYTES,
        trigger_seconds=DROWSY_TRIGGER_SECONDS,
        pre_seconds=RECORDING_PRE_SECONDS,
        total_seconds=RECORDING_TOTAL_SECONDS,
    ):
        self.output_dir = Path(output_dir)
        self.max_bytes = int(max_bytes)
        self.trigger_seconds = float(trigger_seconds)
        self.pre_seconds = float(pre_seconds)
        self.total_seconds = float(total_seconds)
        self.post_seconds = max(self.total_seconds - self.pre_seconds, 0.0)

        self.frame_buffer = deque()
        self.drowsy_started_at = None
        self.drowsy_event_latched = False
        self.writer = None
        self.recording_until = None
        self.recording_path = None
        self.recording_fps = 10.0
        self.last_written_timestamp = None

    def update(self, frame, status, fallback_fps=10.0):
        now = time.time()
        self._buffer_frame(now, frame)

        if status == "Drowsy":
            if self.drowsy_started_at is None:
                self.drowsy_started_at = now
            if (
                not self.drowsy_event_latched
                and self.writer is None
                and now - self.drowsy_started_at >= self.trigger_seconds
            ):
                self._start_recording(now, frame, fallback_fps)
        else:
            self.drowsy_started_at = None
            if self.writer is None:
                self.drowsy_event_latched = False

        self._write_active_recording(now, frame)

    def close(self):
        self._stop_recording()

    def _buffer_frame(self, timestamp, frame):
        self.frame_buffer.append((timestamp, frame.copy()))
        cutoff = timestamp - self.pre_seconds
        while self.frame_buffer and self.frame_buffer[0][0] < cutoff:
            self.frame_buffer.popleft()

    def _start_recording(self, trigger_timestamp, frame, fallback_fps):
        self.output_dir.mkdir(parents=True, exist_ok=True)
        height, width = frame.shape[:2]
        self.recording_fps = self._estimate_fps(fallback_fps)

        filename = time.strftime("drowsy_%Y%m%d_%H%M%S") + ".mp4"
        self.recording_path = self.output_dir / filename
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self.writer = cv2.VideoWriter(
            str(self.recording_path),
            fourcc,
            self.recording_fps,
            (width, height),
        )

        if not self.writer.isOpened():
            self.writer = None
            self.recording_path = None
            print("Recording skipped: OpenCV could not open the video writer.")
            return

        self.drowsy_event_latched = True
        self.recording_until = trigger_timestamp + self.post_seconds
        self.last_written_timestamp = None

        for timestamp, buffered_frame in self.frame_buffer:
            if buffered_frame.shape[:2] != (height, width):
                buffered_frame = cv2.resize(buffered_frame, (width, height))
            self.writer.write(buffered_frame)
            self.last_written_timestamp = timestamp

        print(f"Started drowsy recording: {self.recording_path}")

    def _write_active_recording(self, timestamp, frame):
        if self.writer is None:
            return

        if self.last_written_timestamp is None or timestamp > self.last_written_timestamp:
            self.writer.write(frame)
            self.last_written_timestamp = timestamp

        if timestamp >= self.recording_until:
            self._stop_recording()

    def _stop_recording(self):
        if self.writer is None:
            return

        completed_path = self.recording_path
        self.writer.release()
        self.writer = None
        self.recording_until = None
        self.recording_path = None
        self.last_written_timestamp = None

        if completed_path:
            print(f"Saved drowsy recording: {completed_path}")
        self._trim_old_recordings()

    def _estimate_fps(self, fallback_fps):
        timestamps = [timestamp for timestamp, _ in self.frame_buffer]
        if len(timestamps) >= 2 and timestamps[-1] > timestamps[0]:
            estimated = (len(timestamps) - 1) / (timestamps[-1] - timestamps[0])
        else:
            estimated = fallback_fps
        return max(1.0, min(float(estimated or 10.0), 30.0))

    def _trim_old_recordings(self):
        if self.max_bytes <= 0 or not self.output_dir.exists():
            return

        videos = [
            path
            for path in self.output_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".mp4", ".avi", ".mov", ".mkv"}
        ]
        total_size = sum(path.stat().st_size for path in videos)
        if total_size <= self.max_bytes:
            return

        for path in sorted(videos, key=lambda item: item.stat().st_mtime):
            if total_size <= self.max_bytes:
                break
            try:
                file_size = path.stat().st_size
                path.unlink()
                total_size -= file_size
                print(f"Removed old recording to keep storage under 1 GB: {path}")
            except OSError as exc:
                print(f"Could not remove old recording {path}: {exc}")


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

    camera_fps = cap.get(cv2.CAP_PROP_FPS)
    recorder = DrowsyEventRecorder()
    event_handler = FatigueEventHandler()

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            annotated, status, detections = detect_fatigue(frame, confidence=confidence)
            event_handler.update(status, detections)
            recorder.update(annotated, status, fallback_fps=camera_fps)
            cv2.imshow("YOLO Fatigue Detection", annotated)
            if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                break
    finally:
        recorder.close()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    run_camera()
