import base64
import io
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import av
import cv2
import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st
from openpyxl import Workbook, load_workbook
from streamlit_webrtc import VideoProcessorBase, WebRtcMode, webrtc_streamer

import main
import phone_detector


st.set_page_config(
    page_title="Driver Fatigue Detection",
    layout="wide",
    initial_sidebar_state="expanded",
)


ROOT_DIR = Path(__file__).resolve().parent
LOG_FILE = ROOT_DIR / "Driver_Log.xlsx"
MAX_LOG_BYTES = 50 * 1024 * 1024
LOG_COLUMNS = ["timestamp", "email", "event_type"]
EVENT_TYPES = ["Drowsy", "Yawn"]
LOG_LOCK = threading.Lock()
MESSAGE_LOCK = threading.Lock()
LAST_EVENT_MESSAGE = ""
LAST_EVENT_TYPE = ""
PROCESSOR_CONFIG = {
    "email": "local_driver@example.com",
    "confidence": 0.5,
    "enable_phone_detection": False,
}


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
            --text: #10213f;
            --muted: #58708f;
        }

        .stApp {
            background:
                radial-gradient(circle at top left, rgba(57, 189, 248, 0.14), transparent 30rem),
                linear-gradient(180deg, #f7fbff 0%, #ffffff 40%, #f9fcff 100%);
            color: var(--text);
        }

        .block-container {
            padding-top: 2rem;
            padding-bottom: 2rem;
            max-width: 1240px;
        }

        [data-testid="stSidebar"] {
            background: #f4f9ff;
            border-right: 1px solid var(--line-blue);
        }

        h1, h2, h3 {
            color: var(--deep-blue);
            letter-spacing: 0;
        }

        p, label, span, div {
            letter-spacing: 0;
        }

        .hero-panel {
            background: linear-gradient(135deg, #103f91 0%, #1f7ae0 55%, #49c4f8 100%);
            border-radius: 28px;
            padding: 2rem;
            color: white;
            box-shadow: 0 18px 48px rgba(21, 94, 239, 0.22);
        }

        .hero-panel h1, .hero-panel p {
            color: white;
        }

        .status-pill {
            display: inline-flex;
            align-items: center;
            border-radius: 999px;
            padding: 0.4rem 0.8rem;
            background: rgba(255,255,255,0.18);
            border: 1px solid rgba(255,255,255,0.35);
            color: white;
            font-weight: 700;
        }

        .app-card {
            background: rgba(255, 255, 255, 0.94);
            border: 1px solid var(--line-blue);
            border-radius: 22px;
            padding: 1.15rem 1.25rem;
            box-shadow: 0 14px 42px rgba(28, 86, 150, 0.08);
        }

        div[data-testid="stMetric"] {
            background: white;
            border: 1px solid var(--line-blue);
            border-radius: 18px;
            padding: 1rem;
            box-shadow: 0 10px 28px rgba(28, 86, 150, 0.06);
        }

        .stButton > button,
        .stDownloadButton > button {
            border-radius: 16px !important;
            border: 0 !important;
            background: linear-gradient(135deg, var(--primary-blue), var(--accent-cyan)) !important;
            color: white !important;
            font-weight: 700 !important;
            min-height: 2.8rem;
            box-shadow: 0 10px 24px rgba(21, 94, 239, 0.18);
        }

        .stTextInput input,
        .stSlider,
        [data-testid="stAlert"] {
            border-radius: 16px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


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


def workbook_bytes_after_append(email, event_type, timestamp):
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


def set_last_event_message(message, event_type=""):
    global LAST_EVENT_MESSAGE, LAST_EVENT_TYPE
    with MESSAGE_LOCK:
        LAST_EVENT_MESSAGE = message
        LAST_EVENT_TYPE = event_type


def get_last_event_message():
    with MESSAGE_LOCK:
        return LAST_EVENT_MESSAGE


def get_last_event_info():
    with MESSAGE_LOCK:
        return LAST_EVENT_MESSAGE, LAST_EVENT_TYPE


@st.cache_data(show_spinner=False)
def alarm_data_uri(event_type):
    filename = "alarm1.mp3" if event_type == "Drowsy" else "alarm2.mp3"
    path = ROOT_DIR / "assets" / filename
    if not path.exists():
        return ""
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:audio/mpeg;base64,{data}"


@st.fragment(run_every="1s")
def render_browser_alarm():
    message, event_type = get_last_event_info()
    if not message or event_type not in EVENT_TYPES:
        return
    if st.session_state.get("last_played_alarm_message") == message:
        return

    uri = alarm_data_uri(event_type)
    if not uri:
        return

    st.session_state.last_played_alarm_message = message
    st.markdown(
        f"""
        <audio autoplay>
            <source src="{uri}" type="audio/mpeg">
        </audio>
        """,
        unsafe_allow_html=True,
    )


def log_detection(email, event_type):
    if event_type not in EVENT_TYPES:
        return

    timestamp = datetime.now()
    with LOG_LOCK:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size >= MAX_LOG_BYTES:
            set_last_event_message("Driver_Log.xlsx has reached the 50MB limit.")
            return

        data = workbook_bytes_after_append(email, event_type, timestamp)
        if len(data) > MAX_LOG_BYTES:
            set_last_event_message("This event would exceed the 50MB Excel log limit.")
            return

        LOG_FILE.write_bytes(data)

    set_last_event_message(f"{event_type} logged at {timestamp:%H:%M:%S}.", event_type)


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

    return prepare_log_dataframe(pd.concat(frames, ignore_index=True))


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
            wedgeprops={"linewidth": 2, "edgecolor": "white"},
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


class FatigueVideoProcessor(VideoProcessorBase):
    def __init__(self):
        self.email = PROCESSOR_CONFIG["email"]
        self.confidence = PROCESSOR_CONFIG["confidence"]
        self.enable_phone_detection = PROCESSOR_CONFIG["enable_phone_detection"]
        self.drowsy_started_at = None
        self.drowsy_event_open = False
        self.yawn_active = False

    def recv(self, frame):
        image = frame.to_ndarray(format="bgr24")
        annotated, status, _ = main.detect_fatigue(image, confidence=self.confidence)

        if self.enable_phone_detection:
            annotated = phone_detector.detect_phones(annotated)

        self.update_event_state(status)
        return av.VideoFrame.from_ndarray(annotated, format="bgr24")

    def update_event_state(self, status):
        now = time.time()

        if status == "Yawn":
            if not self.yawn_active:
                log_detection(self.email, "Yawn")
            self.yawn_active = True
        else:
            self.yawn_active = False

        if status == "Drowsy":
            if self.drowsy_started_at is None:
                self.drowsy_started_at = now
            elif now - self.drowsy_started_at >= 3 and not self.drowsy_event_open:
                log_detection(self.email, "Drowsy")
                self.drowsy_event_open = True
        else:
            self.drowsy_started_at = None
            self.drowsy_event_open = False


def render_sidebar(email):
    df = read_log_dataframe()
    st.sidebar.title("Driver Analytics")
    st.sidebar.caption(email)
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


def main_app():
    inject_css()
    render_browser_alarm()

    st.markdown(
        """
        <div class="hero-panel">
            <span class="status-pill">Live Streamlit inference</span>
            <h1>Drowsy Driver and Yawn Detection</h1>
            <p>YOLO fatigue detection with in-browser camera streaming, daily Excel logs, and driver analytics.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.write("")
    controls_col, video_col = st.columns([0.9, 2.1], gap="large")

    with controls_col:
        st.markdown('<div class="app-card">', unsafe_allow_html=True)
        st.subheader("Detection Controls")
        email = st.text_input("Driver email", value=PROCESSOR_CONFIG["email"])
        confidence = st.slider("YOLO confidence", 0.10, 0.90, PROCESSOR_CONFIG["confidence"], 0.05)
        enable_phone_detection = st.checkbox("Overlay phone detections", value=False)

        PROCESSOR_CONFIG["email"] = email.strip().lower() or "local_driver@example.com"
        PROCESSOR_CONFIG["confidence"] = float(confidence)
        PROCESSOR_CONFIG["enable_phone_detection"] = bool(enable_phone_detection)

        st.caption("Use the video control on the right to start or stop the camera.")
        st.markdown("</div>", unsafe_allow_html=True)

        last_message = get_last_event_message()
        if last_message:
            st.info(last_message)

    render_sidebar(PROCESSOR_CONFIG["email"])

    df = read_log_dataframe()
    user_df = df[df["email"] == PROCESSOR_CONFIG["email"]]
    today = datetime.now().date()
    today_df = user_df[user_df["timestamp"].dt.date == today] if not user_df.empty else user_df
    drowsy_today = int((today_df["event_type"] == "Drowsy").sum()) if not today_df.empty else 0
    yawn_today = int((today_df["event_type"] == "Yawn").sum()) if not today_df.empty else 0

    metric_col1, metric_col2, metric_col3 = st.columns(3)
    metric_col1.metric("Drowsy events today", drowsy_today)
    metric_col2.metric("Yawn events today", yawn_today)
    metric_col3.metric("Excel log size", f"{LOG_FILE.stat().st_size / (1024 * 1024):.2f} MB" if LOG_FILE.exists() else "0 MB")

    with video_col:
        st.markdown('<div class="app-card">', unsafe_allow_html=True)
        st.subheader("Live Video Feed")

        if not main.MODEL_PATH.exists():
            st.error(f"Missing model file: {main.MODEL_PATH}")
        else:
            webrtc_streamer(
                key="driver-fatigue-stream",
                mode=WebRtcMode.SENDRECV,
                video_processor_factory=FatigueVideoProcessor,
                media_stream_constraints={"video": True, "audio": False},
                rtc_configuration={"iceServers": [{"urls": ["stun:stun.l.google.com:19302"]}]},
                async_processing=True,
            )
        st.markdown("</div>", unsafe_allow_html=True)

    st.caption(
        "Cloud note: Streamlit Cloud runs on a remote server, so all required models and assets must be committed in this repository."
    )


if __name__ == "__main__":
    main_app()
