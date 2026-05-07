# Driver Fatigue Detection Streamlit App

Deploy entrypoint:

```text
streamlit_app.py
```

Required model and asset files:

```text
models/fatigue.pt
models/yolo26n.pt
assets/alarm1.mp3
assets/alarm2.mp3
```

Run locally:

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
streamlit run streamlit_app.py
```

For Streamlit Community Cloud, connect this GitHub repository and choose `streamlit_app.py` as the app file.
