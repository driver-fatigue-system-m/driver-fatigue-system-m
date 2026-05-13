import io
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st
import supabase
from openpyxl import Workbook, load_workbook
from supabase import create_client

APP_DIR = Path(__file__).resolve().parent
DFDS_PROJECT_DIR = Path(
    os.getenv("DFDS_PROJECT_DIR", str(APP_DIR))
)

# Explicitly import the original project files requested by the user.
# The Streamlit app points at DFDS_PROJECT_DIR so model/audio files stay in one parent project.
DETECTOR_PROJECT_DIR = Path(
    os.getenv(
        "DETECTOR_PROJECT_DIR",
        str(DFDS_PROJECT_DIR),
    )
)
if str(DETECTOR_PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(DETECTOR_PROJECT_DIR))

MAIN_PY_PATH = DETECTOR_PROJECT_DIR / "main.py"
try:
    main_source = MAIN_PY_PATH.read_text(encoding="utf-8", errors="ignore")
    if 'model.predict(source="0"' in main_source or "cv2.imshow" in main_source:
        raise RuntimeError(
            "main.py contains a top-level webcam/OpenCV loop, so the Streamlit app "
            "keeps that logic inside streamlit_driver_app.py instead of executing it on import."
        )
    import main as legacy_main

    LEGACY_MAIN_IMPORT_ERROR = None
except Exception as exc:
    legacy_main = None
    LEGACY_MAIN_IMPORT_ERROR = exc

try:
    import av
    from streamlit_webrtc import VideoProcessorBase, WebRtcMode, webrtc_streamer

    WEBRTC_AVAILABLE = True
except Exception:
    av = None
    VideoProcessorBase = object
    WebRtcMode = None
    webrtc_streamer = None
    WEBRTC_AVAILABLE = False


st.set_page_config(
    page_title="Driver Drowsiness Monitor",
    layout="wide",
    initial_sidebar_state="expanded",
)


YOLO_PROJECT_DIR = Path(os.getenv("YOLO_PROJECT_DIR", str(APP_DIR)))
FATIGUE_MODEL_PATH = Path(
    os.getenv("FATIGUE_MODEL_PATH", str(YOLO_PROJECT_DIR / "models" / "fatigues.pt"))
)
if not FATIGUE_MODEL_PATH.exists():
    for fallback_model in (YOLO_PROJECT_DIR / "fatigues.pt",):
        if fallback_model.exists():
            FATIGUE_MODEL_PATH = fallback_model
            break
DROWSY_ALARM_PATH = Path(
    os.getenv("DROWSY_ALARM_PATH", str(APP_DIR / "alarm1.mp3"))
)
YAWN_ALARM_PATH = Path(os.getenv("YAWN_ALARM_PATH", str(APP_DIR / "alarm2.mp3")))
FALLBACK_ALARM_PATH = DETECTOR_PROJECT_DIR / "alarm.wav"
LOG_FILE = APP_DIR / "Driver_Log.xlsx"
MAX_LOG_BYTES = 50 * 1024 * 1024
USERS_TABLE = os.getenv("SUPABASE_USERS_TABLE", "driver_users")
DISABLE_SUPABASE_AUTH = os.getenv("DISABLE_SUPABASE_AUTH", "1").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
LOCAL_DRIVER_EMAIL = os.getenv("LOCAL_DRIVER_EMAIL", "local_driver@example.com").strip().lower()
LOG_COLUMNS = ["timestamp", "email", "event_type"]
EVENT_TYPES = ["Drowsy", "Yawn"]
YAWN_CONFIDENCE_THRESHOLD = float(os.getenv("FATIGUE_YAWN_CONFIDENCE_THRESHOLD", "0.65"))
LOG_LOCK = threading.Lock()
EVENT_MESSAGE_LOCK = threading.Lock()
LAST_EVENT_MESSAGE = ""
PROCESSOR_CONFIG = {
    "email": "",
    "confidence": 0.5,
}


def read_config(name, default=""):
    env_value = os.getenv(name)
    if env_value:
        return env_value
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


def normalize_supabase_url(url):
    url = (url or "").strip()
    if "/rest/v1" in url:
        url = url.split("/rest/v1")[0]
    return url.rstrip("/")


SUPABASE_URL = normalize_supabase_url(
    read_config("SUPABASE_URL", "https://hntxnotecdnckscwkkah.supabase.co/rest/v1/")
)
SUPABASE_KEY = read_config(
    "SUPABASE_KEY",
    "sb_publishable_OIWcRz0nEp_OBoC5RqXraA_zwt174l0",
)


def inject_css():
    st.markdown(
        """
        <style>
        :root {
            --primary-blue: #155eef;
            --deep-blue: #0f2f6f;
            --soft-blue: #eaf4ff;
            --line-blue: #cfe4ff;
            --accent-cyan: #39bdf8;
            --accent-orange: #f59e0b;
            --accent-green: #16a34a;
            --surface: #fffdf7;
            --surface-soft: #fff8e8;
            --warm-line: #f2e8d8;
            --text: #10213f;
            --muted: #58708f;
        }

        .stApp {
            background:
                radial-gradient(circle at top left, rgba(57, 189, 248, 0.18), transparent 30rem),
                radial-gradient(circle at 90% 10%, rgba(245, 158, 11, 0.10), transparent 24rem),
                linear-gradient(180deg, var(--surface) 0%, #f5fbff 42%, var(--surface) 100%);
            color: var(--text);
        }

        .block-container {
            padding-top: 2rem;
            padding-bottom: 2rem;
            max-width: 1240px;
        }

        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, var(--surface) 0%, #eef7ff 100%);
            border-right: 1px solid var(--line-blue);
        }

        [data-testid="stSidebar"] > div:first-child {
            padding-top: 2rem;
        }

        h1, h2, h3 {
            color: var(--deep-blue);
            letter-spacing: 0;
        }

        p, label, span, div {
            letter-spacing: 0;
        }

        .app-card {
            background: rgba(255, 253, 247, 0.96);
            border: 1px solid color-mix(in srgb, var(--line-blue), var(--warm-line) 35%);
            border-radius: 22px;
            padding: 1.15rem 1.25rem;
            box-shadow: 0 14px 42px rgba(28, 86, 150, 0.08);
            backdrop-filter: blur(12px);
            animation: cardRise 0.55s ease both;
            transition: transform 0.22s ease, box-shadow 0.22s ease, border-color 0.22s ease;
        }

        .app-card:hover {
            transform: translateY(-2px);
            border-color: #a9d3ff;
            box-shadow: 0 18px 50px rgba(28, 86, 150, 0.12);
        }

        .hero-panel {
            background: linear-gradient(135deg, #103f91 0%, #1f7ae0 52%, #49c4f8 100%);
            border-radius: 28px;
            padding: 2rem;
            color: var(--surface);
            box-shadow: 0 18px 48px rgba(21, 94, 239, 0.22);
            position: relative;
            overflow: hidden;
            animation: cardRise 0.6s ease both;
        }

        .hero-panel::before {
            content: "";
            position: absolute;
            width: 18rem;
            height: 18rem;
            right: -7rem;
            top: -9rem;
            background: radial-gradient(circle, rgba(255, 253, 247, 0.35), rgba(255, 253, 247, 0));
            animation: heroPulse 5s ease-in-out infinite;
        }

        .hero-panel::after {
            content: "";
            position: absolute;
            inset: 0;
            background: linear-gradient(100deg, transparent 0%, rgba(255, 253, 247, 0.14) 45%, transparent 75%);
            transform: translateX(-110%);
            animation: heroSheen 6.5s ease-in-out infinite;
        }

        .hero-panel h1, .hero-panel p {
            color: var(--surface);
            position: relative;
            z-index: 1;
        }

        .hero-headline-row {
            display: flex;
            align-items: center;
            gap: 0.75rem;
            position: relative;
            z-index: 1;
            margin-bottom: 0.85rem;
        }

        .animated-monitor-icon {
            width: 46px;
            height: 46px;
            border-radius: 16px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            background: rgba(255, 253, 247, 0.18);
            border: 1px solid rgba(255, 253, 247, 0.45);
            box-shadow: inset 0 0 0 1px rgba(255, 253, 247, 0.10);
            animation: floatIcon 2.8s ease-in-out infinite;
            position: relative;
        }

        .animated-monitor-icon::before {
            content: "";
            position: absolute;
            inset: -5px;
            border-radius: 19px;
            border: 1px solid rgba(255, 253, 247, 0.38);
            animation: ringPulse 1.8s ease-out infinite;
        }

        .animated-monitor-icon::after {
            content: "";
            width: 16px;
            height: 16px;
            border-radius: 50%;
            background: #86efac;
            box-shadow: 0 0 0 7px rgba(134, 239, 172, 0.16);
        }

        .animated-monitor-icon span {
            position: absolute;
            width: 21px;
            height: 13px;
            border: 2px solid rgba(255, 253, 247, 0.9);
            border-radius: 4px;
            bottom: 8px;
            left: 12px;
        }

        .status-pill {
            display: inline-flex;
            align-items: center;
            border-radius: 999px;
            padding: 0.4rem 0.8rem;
            background: rgba(255, 253, 247, 0.18);
            border: 1px solid rgba(255, 253, 247, 0.35);
            color: var(--surface);
            font-weight: 700;
            position: relative;
            z-index: 1;
        }

        div[data-testid="stMetric"] {
            background: var(--surface);
            border: 1px solid var(--line-blue);
            border-radius: 18px;
            padding: 1rem;
            box-shadow: 0 10px 28px rgba(28, 86, 150, 0.06);
            animation: cardRise 0.58s ease both;
        }

        .stButton > button,
        .stDownloadButton > button,
        button[kind="primary"],
        button[kind="secondary"] {
            border-radius: 16px !important;
            border: 0 !important;
            background: linear-gradient(135deg, var(--primary-blue), var(--accent-cyan)) !important;
            color: var(--surface) !important;
            font-weight: 700 !important;
            min-height: 2.8rem;
            box-shadow: 0 10px 24px rgba(21, 94, 239, 0.18);
            transition: transform 0.18s ease, box-shadow 0.18s ease, filter 0.18s ease;
        }

        .stButton > button:hover,
        .stDownloadButton > button:hover {
            transform: translateY(-1px);
            filter: brightness(0.98);
            box-shadow: 0 12px 30px rgba(21, 94, 239, 0.24);
        }

        .stTextInput input,
        .stNumberInput input,
        .stSelectbox [data-baseweb="select"],
        .stTextArea textarea {
            border-radius: 15px !important;
            border-color: var(--line-blue) !important;
            background: var(--surface) !important;
        }

        .stTabs [data-baseweb="tab-list"] {
            gap: 0.5rem;
        }

        .stTabs [data-baseweb="tab"] {
            border-radius: 999px;
            background: #eaf4ff;
            color: var(--deep-blue);
            padding: 0.55rem 1rem;
        }

        [data-testid="stAlert"] {
            border-radius: 18px;
        }

        .soft-note {
            border-radius: 18px;
            padding: 0.85rem 1rem;
            background: linear-gradient(135deg, var(--surface-soft), #eef7ff);
            border: 1px solid var(--warm-line);
            color: var(--deep-blue);
            font-weight: 700;
            box-shadow: 0 10px 24px rgba(28, 86, 150, 0.07);
        }

        @keyframes cardRise {
            from {
                opacity: 0;
                transform: translateY(10px);
            }
            to {
                opacity: 1;
                transform: translateY(0);
            }
        }

        @keyframes heroPulse {
            0%, 100% {
                transform: scale(1);
                opacity: 0.78;
            }
            50% {
                transform: scale(1.08);
                opacity: 1;
            }
        }

        @keyframes heroSheen {
            0%, 55% {
                transform: translateX(-110%);
            }
            82%, 100% {
                transform: translateX(110%);
            }
        }

        @keyframes floatIcon {
            0%, 100% {
                transform: translateY(0);
            }
            50% {
                transform: translateY(-5px);
            }
        }

        @keyframes ringPulse {
            0% {
                opacity: 0.9;
                transform: scale(0.9);
            }
            100% {
                opacity: 0;
                transform: scale(1.35);
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.cache_resource(show_spinner=False)
def get_supabase_client():
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("Supabase URL and API key are required.")
    return create_client(SUPABASE_URL, SUPABASE_KEY)


@st.cache_resource(show_spinner="Loading YOLO fatigue model...")
def get_fatigue_model(model_path):
    from ultralytics import YOLO

    return YOLO(str(model_path))


class AlarmPlayer:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_played = {"Drowsy": 0.0, "Yawn": 0.0}
        self.cooldown_seconds = 2.0
        self.mixer = None
        self.sounds = {}
        self._init_pygame()

    def _init_pygame(self):
        try:
            from pygame import mixer

            mixer.init()
            self.mixer = mixer
            paths = {
                "Drowsy": DROWSY_ALARM_PATH if DROWSY_ALARM_PATH.exists() else FALLBACK_ALARM_PATH,
                "Yawn": YAWN_ALARM_PATH if YAWN_ALARM_PATH.exists() else FALLBACK_ALARM_PATH,
            }
            for event_type, path in paths.items():
                if path.exists():
                    self.sounds[event_type] = mixer.Sound(str(path))
        except Exception:
            self.mixer = None
            self.sounds = {}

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
                if not self.mixer.get_busy():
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


def workbook_bytes_after_append(email, event_type, timestamp):
    if LOG_FILE.exists():
        workbook = load_workbook(LOG_FILE)
    else:
        workbook = Workbook()
        default_sheet = workbook.active
        workbook.remove(default_sheet)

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
    if event_type not in EVENT_TYPES:
        return False, "Unsupported event type."

    timestamp = datetime.now()
    with LOG_LOCK:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size >= MAX_LOG_BYTES:
            return False, "Driver_Log.xlsx has reached the 50MB limit."

        data = workbook_bytes_after_append(email, event_type, timestamp)
        if len(data) > MAX_LOG_BYTES:
            return False, "This event would exceed the 50MB Excel log limit."

        LOG_FILE.write_bytes(data)

    return True, f"{event_type} logged at {timestamp:%H:%M:%S}."


def empty_log_dataframe():
    return pd.DataFrame(
        {
            "timestamp": pd.Series(dtype="datetime64[ns]"),
            "email": pd.Series(dtype="str"),
            "event_type": pd.Series(dtype="str"),
        }
    )


def prepare_log_dataframe(df):
    if df is None or df.empty:
        return empty_log_dataframe()

    df = df.copy()
    for column in LOG_COLUMNS:
        if column not in df.columns:
            df[column] = pd.Series(dtype="str")

    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df["email"] = df["email"].fillna("").astype(str).str.lower().str.strip()
    df["event_type"] = df["event_type"].fillna("").astype(str).str.title()
    df = df.dropna(subset=["timestamp"])
    df = df[df["email"] != ""]
    df = df[df["event_type"].isin(EVENT_TYPES)]
    return df[LOG_COLUMNS]


def set_last_event_message(message):
    global LAST_EVENT_MESSAGE
    with EVENT_MESSAGE_LOCK:
        LAST_EVENT_MESSAGE = message


def get_last_event_message():
    with EVENT_MESSAGE_LOCK:
        return LAST_EVENT_MESSAGE


def read_log_dataframe():
    with LOG_LOCK:
        if not LOG_FILE.exists():
            return empty_log_dataframe()
        try:
            sheets = pd.read_excel(LOG_FILE, sheet_name=None, engine="openpyxl")
        except Exception:
            return empty_log_dataframe()

    frames = []
    for sheet_df in sheets.values():
        if all(column in sheet_df.columns for column in LOG_COLUMNS):
            frames.append(sheet_df[LOG_COLUMNS])

    if not frames:
        return empty_log_dataframe()

    df = pd.concat(frames, ignore_index=True)
    return prepare_log_dataframe(df)


def normalize_email(email):
    return email.strip().lower()


def signup_user(email):
    client = get_supabase_client()
    email = normalize_email(email)

    existing = (
        client.table(USERS_TABLE)
        .select("email")
        .eq("email", email)
        .limit(1)
        .execute()
    )
    if existing.data:
        return False, None, "This email is already registered. Please log in."

    payload = {
        "email": email,
        "created_at": datetime.utcnow().isoformat(),
    }
    client.table(USERS_TABLE).insert(payload).execute()
    return True, "Account created successfully."


def login_user(email):
    client = get_supabase_client()
    email = normalize_email(email)
    response = (
        client.table(USERS_TABLE)
        .select("email")
        .eq("email", email)
        .limit(1)
        .execute()
    )
    return bool(response.data)


def init_session_state():
    defaults = {
        "authenticated": DISABLE_SUPABASE_AUTH,
        "user_email": LOCAL_DRIVER_EMAIL if DISABLE_SUPABASE_AUTH else "",
        "account_notice": "",
        "camera_running": False,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def render_auth():
    st.markdown(
        """
        <div class="hero-panel">
            <div class="hero-headline-row">
                <span class="animated-monitor-icon" aria-hidden="true"><span></span></span>
                <span class="status-pill">Secure driver monitoring</span>
            </div>
            <h1>Driver Drowsiness Monitor</h1>
            <p>Sign in with your email to start live fatigue and yawn detection.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.write("")

    tab_login, tab_signup = st.tabs(["Login", "Sign up"])

    with tab_login:
        with st.form("login_form", clear_on_submit=False):
            email = st.text_input("Email", placeholder="driver@example.com")
            submitted = st.form_submit_button("Login", use_container_width=True)

        if submitted:
            if not email:
                st.error("Enter your email address.")
            else:
                try:
                    if login_user(email):
                        st.session_state.authenticated = True
                        st.session_state.user_email = normalize_email(email)
                        st.session_state.account_notice = ""
                        st.success("Login successful.")
                        st.rerun()
                    else:
                        st.error("This email is not registered. Please sign up first.")
                except Exception as exc:
                    st.error(f"Supabase login failed: {exc}")

    with tab_signup:
        with st.form("signup_form", clear_on_submit=False):
            signup_email = st.text_input("Email for signup", placeholder="driver@example.com")
            signup_submitted = st.form_submit_button("Create account", use_container_width=True)

        if signup_submitted:
            if not signup_email:
                st.error("Enter an email address to create an account.")
            else:
                try:
                    created, message = signup_user(signup_email)
                    if created:
                        st.session_state.authenticated = True
                        st.session_state.user_email = normalize_email(signup_email)
                        st.session_state.account_notice = message
                        st.success(message)
                        st.rerun()
                    else:
                        st.warning(message)
                except Exception as exc:
                    st.error(f"Supabase signup failed: {exc}")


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


STATUS_COLORS = {
    "Awake": (34, 197, 94),
    "Drowsy": (31, 41, 245),
    "Yawn": (0, 165, 255),
    "No Detection": (148, 163, 184),
}


class FatigueFrameProcessor:
    def __init__(self, email, confidence=0.5):
        self.email = email
        self.confidence = confidence
        self.model = get_fatigue_model(str(FATIGUE_MODEL_PATH))
        self.drowsy_started_at = None
        self.drowsy_event_open = False
        self.yawn_active = False
        self.last_status = "No Detection"

    def process(self, frame):
        results = self.model(frame, conf=self.confidence, verbose=False)
        result = results[0]
        annotated = frame.copy()
        statuses = []
        yawn_confidence = 0.0

        for box in result.boxes:
            cls_id = int(box.cls[0])
            raw_label = class_name(self.model, cls_id)
            status = normalize_status(raw_label)
            statuses.append(status)
            color = STATUS_COLORS.get(status, (255, 255, 255))
            x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().astype(int)
            confidence = float(box.conf[0])
            if status == "Yawn":
                yawn_confidence = max(yawn_confidence, confidence)
            cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 3)
            label = f"{status} {confidence:.2f}" if status != "No Detection" else str(raw_label)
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

        current_status = self.pick_current_status(statuses)
        events = self.update_event_state(current_status, yawn_confidence)
        self.last_status = current_status
        self.draw_status_banner(annotated, current_status)

        return annotated, current_status, events

    @staticmethod
    def pick_current_status(statuses):
        if "Yawn" in statuses:
            return "Yawn"
        if "Drowsy" in statuses:
            return "Drowsy"
        if "Awake" in statuses:
            return "Awake"
        return "No Detection"

    def update_event_state(self, current_status, yawn_confidence=0.0):
        events = []
        now = time.time()

        if current_status == "Yawn" and yawn_confidence >= YAWN_CONFIDENCE_THRESHOLD:
            if not self.yawn_active:
                events.append("Yawn")
                ALARM_PLAYER.play("Yawn")
            self.yawn_active = True
        else:
            self.yawn_active = False

        if current_status == "Drowsy":
            if self.drowsy_started_at is None:
                self.drowsy_started_at = now
            elif now - self.drowsy_started_at >= 3 and not self.drowsy_event_open:
                events.append("Drowsy")
                ALARM_PLAYER.play("Drowsy")
                self.drowsy_event_open = True
        else:
            ALARM_PLAYER.stop("Drowsy")
            self.drowsy_started_at = None
            self.drowsy_event_open = False

        for event_type in events:
            ok, message = log_detection(self.email, event_type)
            set_last_event_message(message if ok else message)

        return events

    def draw_status_banner(self, frame, current_status):
        color = STATUS_COLORS.get(current_status, STATUS_COLORS["No Detection"])
        h, w = frame.shape[:2]
        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (w, 68), (12, 38, 85), -1)
        cv2.addWeighted(overlay, 0.68, frame, 0.32, 0, frame)
        cv2.circle(frame, (28, 34), 10, color, -1, cv2.LINE_AA)
        cv2.putText(
            frame,
            f"Status: {current_status}",
            (48, 42),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            (max(w - 285, 48), 42),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (219, 234, 254),
            2,
            cv2.LINE_AA,
        )


class WebRTCFatigueProcessor(VideoProcessorBase):
    def __init__(self):
        self.processor = FatigueFrameProcessor(
            PROCESSOR_CONFIG["email"],
            PROCESSOR_CONFIG["confidence"],
        )

    def recv(self, frame):
        img = frame.to_ndarray(format="bgr24")
        annotated, _, _ = self.processor.process(img)
        return av.VideoFrame.from_ndarray(annotated, format="bgr24")


def run_opencv_loop(email, confidence):
    if "opencv_processor" not in st.session_state:
        st.session_state.opencv_processor = FatigueFrameProcessor(
            email,
            confidence=confidence,
        )

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        st.error("Could not open the webcam.")
        return

    video_placeholder = st.empty()
    status_placeholder = st.empty()
    stop_clicked = st.button("Stop camera", use_container_width=True)

    while st.session_state.camera_running and not stop_clicked:
        ok, frame = cap.read()
        if not ok:
            status_placeholder.error("Could not read a frame from the webcam.")
            break
        annotated, current_status, _ = st.session_state.opencv_processor.process(frame)
        rgb_frame = cv2.cvtColor(annotated, cv2.COLOR_BGR2RGB)
        video_placeholder.image(rgb_frame, channels="RGB", use_container_width=True)
        status_placeholder.info(f"Current status: {current_status}")
        time.sleep(0.03)

    cap.release()
    st.session_state.camera_running = False


def make_pie_chart(df, email):
    df = prepare_log_dataframe(df)
    today = datetime.now().date()
    user_df = df[(df["email"] == email) & (df["timestamp"].dt.date == today)]
    counts = user_df["event_type"].value_counts().reindex(EVENT_TYPES, fill_value=0)

    fig, ax = plt.subplots(figsize=(4.8, 3.6), dpi=120)
    if counts.sum() == 0:
        ax.text(0.5, 0.5, "No events today", ha="center", va="center", color="#58708f")
        ax.axis("off")
    else:
        ax.pie(
            counts.values,
            labels=counts.index,
            autopct="%1.0f%%",
            startangle=90,
            colors=["#ef4444", "#f59e0b"],
            wedgeprops={"linewidth": 2, "edgecolor": "#fffdf7"},
        )
        ax.set_title("Today by Event")
    fig.tight_layout()
    return fig


def make_line_chart(df, email, period):
    df = prepare_log_dataframe(df)
    user_df = df[df["email"] == email].copy()
    fig, ax = plt.subplots(figsize=(5.2, 3.2), dpi=120)

    if user_df.empty:
        ax.text(0.5, 0.5, "No logged events yet", ha="center", va="center", color="#58708f")
        ax.axis("off")
        fig.tight_layout()
        return fig

    if period == "daily":
        user_df["period"] = user_df["timestamp"].dt.date
        title = "Daily Detections"
        xlabel = "Day"
    else:
        dates = user_df["timestamp"].dt.date
        user_df["period"] = [d - timedelta(days=d.weekday()) for d in dates]
        title = "Weekly Detections"
        xlabel = "Week starting Monday"

    grouped = (
        user_df.groupby(["period", "event_type"])
        .size()
        .unstack(fill_value=0)
        .reindex(columns=EVENT_TYPES, fill_value=0)
        .sort_index()
    )

    for event_type, color in {"Drowsy": "#ef4444", "Yawn": "#f59e0b"}.items():
        ax.plot(
            grouped.index.astype(str),
            grouped[event_type],
            marker="o",
            linewidth=2.2,
            color=color,
            label=event_type,
        )

    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Events")
    ax.grid(True, alpha=0.22)
    ax.legend(frameon=False)
    ax.tick_params(axis="x", rotation=35)
    fig.tight_layout()
    return fig


def render_sidebar(email):
    st.sidebar.title("Driver Analytics")
    st.sidebar.caption(email)

    df = read_log_dataframe()
    st.sidebar.pyplot(make_pie_chart(df, email), use_container_width=True)
    st.sidebar.pyplot(make_line_chart(df, email, "daily"), use_container_width=True)
    st.sidebar.pyplot(make_line_chart(df, email, "weekly"), use_container_width=True)

    st.sidebar.divider()
    if LOG_FILE.exists():
        st.sidebar.download_button(
            "Download Driver_Log.xlsx",
            data=LOG_FILE.read_bytes(),
            file_name="Driver_Log.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    else:
        st.sidebar.info("Driver_Log.xlsx will appear after the first detection.")

    if DISABLE_SUPABASE_AUTH:
        st.sidebar.caption("Supabase auth is disabled for local Streamlit testing.")
    elif st.sidebar.button("Log out", use_container_width=True):
        st.session_state.authenticated = False
        st.session_state.user_email = ""
        st.session_state.camera_running = False
        st.rerun()


def render_authenticated_app():
    email = st.session_state.user_email
    render_sidebar(email)

    st.markdown(
        """
        <div class="hero-panel">
            <div class="hero-headline-row">
                <span class="animated-monitor-icon" aria-hidden="true"><span></span></span>
                <span class="status-pill">Live Streamlit inference</span>
            </div>
            <h1>Drowsy Driver and Yawn Detection</h1>
            <p>YOLO fatigue detection, event alarms, Excel logging, and per-user charts in one clean dashboard.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.get("account_notice"):
        st.success(st.session_state.account_notice)
        st.session_state.account_notice = ""

    last_event_message = get_last_event_message()
    if last_event_message:
        st.info(last_event_message)

    df = read_log_dataframe()
    user_df = df[df["email"] == email]
    today = datetime.now().date()
    today_df = user_df[user_df["timestamp"].dt.date == today] if not user_df.empty else user_df
    drowsy_today = int((today_df["event_type"] == "Drowsy").sum()) if not today_df.empty else 0
    yawn_today = int((today_df["event_type"] == "Yawn").sum()) if not today_df.empty else 0

    st.write("")
    metric_col1, metric_col2, metric_col3 = st.columns(3)
    metric_col1.metric("Drowsy events today", drowsy_today)
    metric_col2.metric("Yawn events today", yawn_today)
    metric_col3.metric("Excel log size", f"{LOG_FILE.stat().st_size / (1024 * 1024):.2f} MB" if LOG_FILE.exists() else "0 MB")

    st.write("")
    controls_col, video_col = st.columns([0.95, 2.05], gap="large")

    with controls_col:
        st.markdown('<div class="app-card">', unsafe_allow_html=True)
        st.subheader("Detection Controls")
        st.session_state.model_confidence = st.slider(
            "YOLO confidence",
            min_value=0.10,
            max_value=0.90,
            value=float(st.session_state.get("model_confidence", 0.50)),
            step=0.05,
        )
        if not FATIGUE_MODEL_PATH.exists():
            st.error(f"Fatigue model not found at {FATIGUE_MODEL_PATH}")

        if WEBRTC_AVAILABLE:
            st.markdown('<div class="soft-note">Camera controls are available in the live feed.</div>', unsafe_allow_html=True)
        elif st.button("Start camera", use_container_width=True):
            st.session_state.camera_running = True
        st.markdown("</div>", unsafe_allow_html=True)

    with video_col:
        st.markdown('<div class="app-card">', unsafe_allow_html=True)
        st.subheader("Live Video Feed")
        if not FATIGUE_MODEL_PATH.exists():
            st.info("Add the YOLO fatigue model file before starting detection.")
        elif WEBRTC_AVAILABLE:
            PROCESSOR_CONFIG["email"] = email
            PROCESSOR_CONFIG["confidence"] = st.session_state.model_confidence
            webrtc_streamer(
                key="driver-fatigue-stream",
                mode=WebRtcMode.SENDRECV,
                video_processor_factory=WebRTCFatigueProcessor,
                media_stream_constraints={"video": True, "audio": False},
                async_processing=True,
            )
        elif st.session_state.camera_running:
            run_opencv_loop(
                email,
                st.session_state.model_confidence,
            )
        else:
            st.info("Press Start camera to begin detection.")
        st.markdown("</div>", unsafe_allow_html=True)


def main():
    inject_css()
    init_session_state()

    if DISABLE_SUPABASE_AUTH:
        st.session_state.authenticated = True
        st.session_state.user_email = LOCAL_DRIVER_EMAIL

    if st.session_state.authenticated:
        render_authenticated_app()
    else:
        render_auth()


if __name__ == "__main__":
    main()
