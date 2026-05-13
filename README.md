# Driver Fatigue Detection System

I built this project as a real-time driver monitoring system that detects fatigue-related states from a live camera feed. The system focuses on two safety-critical events: driver drowsiness and yawning. It uses a trained YOLO-based computer vision model, a Streamlit dashboard, audio alarms, Excel logging, and Supabase-backed email registration.

The application is designed to run from a webcam, process frames in real time, draw visual cues directly on the video stream, and keep a daily activity record for every driver email.

## Main Features

- Real-time webcam fatigue detection using a trained Ultralytics YOLO model.
- Detection classes for `Awake`, `Drowsy`, and `Yawn`.
- Green bounding box when the driver is awake.
- Red bounding box when the driver is drowsy.
- Orange bounding box when the driver is yawning.
- Drowsy alarm with `alarm1.mp3`.
- Yawn alarm with `alarm2.mp3`.
- Drowsy event is counted after the driver's eyes stay closed for 3 consecutive seconds.
- Yawn event is counted only when yawn confidence is at least 65%.
- Daily Excel logging in `Driver_Log.xlsx`.
- Automatic daily sheets in the Excel file.
- Maximum Excel log size of 50 MB.
- Driver analytics sidebar with current-day, daily, and weekly charts.
- Supabase email registration and login.
- Streamlit Cloud deployment support.
- Modern Streamlit interface with a clean blue visual identity and soft warm background.

## Project Structure

```text
FT_DFDS/
├── .streamlit/
│   └── config.toml
├── assets/
│   ├── alarm1.mp3
│   └── alarm2.mp3
├── models/
│   └── fatigues.pt
├── alarm1.mp3
├── alarm2.mp3
├── main.py
├── packages.txt
├── README.md
├── requirements.txt
├── requirements_streamlit_driver.txt
├── run_app.bat
├── streamlit_driver_app.py
└── supabase_setup.sql
```

Generated runtime files are intentionally ignored by Git:

```text
Driver_Log.xlsx
recordings/
.venv/
__pycache__/
.streamlit/secrets.toml
```

## How The System Works

The system starts by opening a camera feed and reading frames continuously. Each frame is passed to the trained fatigue model. The model returns detected objects, confidence scores, and bounding boxes. The Streamlit app then selects the most relevant detection and updates the visual status on the video feed.

The main states are:

| State | Meaning | Box Color | Alarm |
|---|---|---|---|
| Awake | Driver appears alert | Green | No alarm |
| Drowsy | Driver appears sleepy or eyes closed | Red | `alarm1.mp3` |
| Yawn | Driver is yawning | Orange | `alarm2.mp3` |

The app does not immediately count every single drowsy frame as an event. Instead, it waits until the driver remains drowsy for 3 consecutive seconds. This avoids false alarms from blinking or short head movements.

For yawning, the app checks confidence before triggering the event. A yawn is counted only when the yawn detection confidence is greater than or equal to 65%.

## Model Training Workflow

The trained model used by this app is saved as:

```text
models/fatigues.pt
```

The model was trained to recognize driver fatigue states from annotated driver images. The training process followed this general workflow:

1. I collected image samples representing normal driving, drowsiness, and yawning.
2. I prepared the dataset by separating images into training, validation, and testing folders.
3. I annotated the important regions in each image, especially the driver's face and fatigue state.
4. I created a YOLO dataset configuration file that defined the class names and dataset paths.
5. I trained a lightweight YOLO model using the Ultralytics training pipeline.
6. I evaluated the model using validation images and adjusted confidence thresholds to reduce false detections.
7. I exported the final trained model as a `.pt` file.
8. I integrated the trained model into the Streamlit app using the `ultralytics.YOLO` Python API.

An example training command for the same type of workflow is:

```bash
yolo detect train data=data.yaml model=yolo11n.pt epochs=100 imgsz=640 batch=16
```

The exact dataset path and training settings can be changed depending on the machine, GPU memory, and dataset size. For deployment, only the final trained file is required inside the repository:

```text
models/fatigues.pt
```

## Streamlit Application

The deployment entry point is:

```text
streamlit_driver_app.py
```

This is the main application file. It handles:

- Streamlit page layout.
- UI styling.
- Supabase email registration/login.
- YOLO model loading.
- Webcam frame processing.
- Detection status rendering.
- Alarm triggering.
- Excel logging.
- Analytics charts.
- Download button for the Excel log.

Do not deploy the old `streamlit_app.py` file. That older file was removed because the current app is `streamlit_driver_app.py`.

## Local Run

On Windows, the easiest way to run the app is:

```text
run_app.bat
```

Manual run:

```bat
cd /d "C:\Users\asus\Downloads\FT_DFDS"
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m streamlit run streamlit_driver_app.py --server.port 8501
```

Then open:

```text
http://localhost:8501
```

## Supabase Setup

The app uses Supabase to store registered driver emails. The current login system is email-only. A driver signs up with an email, and then the same email can be used to access the dashboard.

Run this file in Supabase SQL Editor:

```text
supabase_setup.sql
```

It creates:

```text
public.driver_users
```

with these columns:

| Column | Type | Purpose |
|---|---|---|
| `id` | bigint identity | Primary key |
| `email` | text | Unique driver email |
| `created_at` | timestamptz | Registration timestamp |

The SQL also enables Row Level Security and adds policies that allow the Streamlit app to insert and read emails using the Supabase public key.

For Streamlit Cloud, add these secrets:

```toml
DISABLE_SUPABASE_AUTH = "0"
SUPABASE_URL = "https://YOUR_PROJECT_ID.supabase.co"
SUPABASE_KEY = "YOUR_SUPABASE_PUBLISHABLE_KEY"
SUPABASE_USERS_TABLE = "driver_users"
```

For local testing without Supabase login, the app can run with:

```toml
DISABLE_SUPABASE_AUTH = "1"
LOCAL_DRIVER_EMAIL = "local_driver@example.com"
```

## Excel Logging

The system writes detection events to:

```text
Driver_Log.xlsx
```

Each log row contains:

| Column | Description |
|---|---|
| `timestamp` | Detection time |
| `email` | Logged-in driver email |
| `event_type` | `Drowsy` or `Yawn` |

A new sheet is created automatically each day using the date as the sheet name, for example:

```text
2026-05-13
```

The maximum Excel file size is 50 MB. If the file reaches the limit, the app stops appending new events to protect the deployment storage.

## Analytics

The sidebar reads the Excel file and generates charts for the logged-in driver:

- Current-day pie chart comparing `Drowsy` and `Yawn` events.
- Daily line chart showing detections over time.
- Weekly line chart showing detections from Monday to Sunday.

The charts are filtered by email, so each driver sees only their own analytics.

## Audio Alarms

The app expects these files in the project root:

```text
alarm1.mp3
alarm2.mp3
```

Alarm behavior:

- `alarm1.mp3` plays when the drowsy state is confirmed.
- `alarm2.mp3` plays when a yawn is detected with confidence greater than or equal to 65%.
- The drowsy alarm stops immediately when the driver returns to the awake state.

## Deployment On Streamlit Cloud

Before deployment, make sure the repository contains:

```text
streamlit_driver_app.py
requirements.txt
packages.txt
supabase_setup.sql
models/fatigues.pt
alarm1.mp3
alarm2.mp3
.streamlit/config.toml
```

In Streamlit Cloud:

1. Connect the GitHub repository.
2. Select the branch, usually `main`.
3. Set the main file path to:

```text
streamlit_driver_app.py
```

4. Add the Supabase secrets.
5. Deploy the app.

The `packages.txt` file installs Linux system packages required by OpenCV on Streamlit Cloud.

## GitHub Upload

If I want to upload this project under the organization `driver-fatigue-system`, I can use:

```bat
cd /d "C:\Users\asus\Downloads\FT_DFDS"
git status
git add .
git commit -m "Prepare Streamlit fatigue detection app for deployment"
git remote set-url origin https://github.com/driver-fatigue-system/FT_DFDS.git
git push -u origin main
```

If the repository does not exist yet, I can create it with GitHub CLI:

```bat
cd /d "C:\Users\asus\Downloads\FT_DFDS"
gh repo create driver-fatigue-system/FT_DFDS --public --source . --remote origin --push
```

## Notes

- The model file is about 20 MB, so it can be stored normally in GitHub.
- The Excel log is generated at runtime and should not be committed.
- Recordings are generated at runtime and should not be committed.
- Email-only login is simple and easy for testing. For a stronger production version, I would replace it with Supabase Auth using Google sign-in or email/password authentication.
