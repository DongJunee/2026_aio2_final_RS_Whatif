"""What-if 팩토리 진입점. 실행: streamlit run app.py"""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent))
st.set_page_config(page_title="What-if 팩토리", layout="wide")
nav = st.navigation([
    st.Page("views/panel.py", title="실험 패널", icon="🧪", default=True),
    st.Page("views/compare.py", title="비교 결과", icon="📊"),
])
nav.run()
