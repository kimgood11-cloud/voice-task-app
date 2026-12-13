import streamlit as st
import streamlit.components.v1 as components
import json
import io
import re
import sys
import wave
import array
import time
import hashlib
import base64
import csv
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import gspread
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import AuthorizedSession, Request
from google import genai
from google.genai import types
import extra_streamlit_components as stx

# =====================================================================
# [사용자 수정 가능 변수 구역 1] 기본 환경 설정
# =====================================================================
APP_TITLE = "개인 맞춤형 음성 변환 자동화 시스템"
APP_SUBTITLE = "AI 실시간 음성 요약 · 구글 시트 자동 누적 · 구글 캘린더 스마트 연동"
AUDIO_CHECKBOX_LABEL = "💾 음성 원본 녹음 여부 (체크를 하게 되면 음성원본이 저장됩니다)"
ANALYZE_BUTTON_LABEL = "🚀 분석실행하기"

REDIRECT_URI = "https://public-voice-task.streamlit.app/"
SHEET_NAME = "Voice_Log_DB"
CONFIG_SHEET_TAB = "_App_Config_"
DRIVE_FOLDER_NAME = "AI_음성녹음_보관함"
VAULT_FILE_NAME = "voice_api_key_vault.json"

GEMINI_MODEL_CANDIDATES = [
    "gemini-3.8-flash",
    "gemini-flash-latest",
    "gemini-3.0-flash",
    "gemini-2.5-flash"
]

MODEL_MAX_OUTPUT_TOKENS = {
    "gemini-3.8-flash": 65536,
    "gemini-flash-latest": 65536,
    "gemini-3.0-flash": 65536,
    "gemini-2.5-flash": 65536,
    "gemini-2.0-flash": 8192
}
DEFAULT_MAX_OUTPUT_TOKENS = 65536

SHORT_AUDIO_TIMEOUT_MS = 45000
LONG_AUDIO_TIMEOUT_MS = 300000
RETRY_DELAY_SECONDS = 0.5

COOKIE_EXPIRY_DAYS = 365
MAX_SINGLE_FREE_MINUTES = 120
DAILY_FREE_LIMIT_MINUTES = 600
DAILY_FREE_LIMIT_REQUESTS = 500
TOKENS_PER_SECOND = 32
INLINE_LIMIT_MB = 12
MAX_SHEET_CELL_CHARS = 45000
MAX_CALENDAR_DESC_CHARS = 7500
WAV_COMPRESS_MIN_BYTES = 8 * 1024 * 1024
WAV_TARGET_SAMPLE_RATE = 16000
DRIVE_SIMPLE_UPLOAD_LIMIT_BYTES = 5 * 1024 * 1024
DRIVE_RESUMABLE_CHUNK_BYTES = 5 * 1024 * 1024
DRIVE_CHUNK_MAX_RETRIES = 3

IMAGE_UPLOAD_TYPES = ["png", "jpg", "jpeg", "webp"]

SHEET_HEADERS = [
    "등록일시", "카테고리", "담당자", "요약(큰타이틀)", 
    "상세내용(주제별정리/전체녹음)", "약속일시", "캘린더등록", "음성링크"
]

DEFAULT_EVENT_HOURS = 1
TIMEZONE = "Asia/Seoul"
KST = ZoneInfo(TIMEZONE)

# =====================================================================
# [사용자 수정 가능 변수 구역 2] AI 프롬프트
# =====================================================================
def build_gemini_prompt(current_time_str, weekday_korean, today_date_str, has_image=False, image_count=0):
    image_instruction = ""
    if has_image:
        img_cnt_str = f"총 {image_count}장의 " if image_count > 1 else ""
        image_instruction = f"""
       - [첨부 사진/이미지 판독 및 사양 기록]: 함께 첨부된 {img_cnt_str}사진이나 이미지(제품 사진, 사양서, 화이트보드 필기, 서류 등)에 나타난 텍스트, 표, 수치, 제품 사양 및 시각적 특징을 빠짐없이 정밀하게 판독하여 음성 내용과 함께 [파트 1]에 상세히 통합 기록해.
        """

    prompt = f"""
    현재 대한민국 기준 시각은 {current_time_str} ({weekday_korean})이야.
    첨부된 음성(30분 이상의 장시간 회의, 상담, 경찰 조사, 여론조사 또는 메모 포함){'과 첨부된 사진/이미지' if has_image else ''}를 끝까지 주의 깊게 확인하고, 아래 규칙에 맞춰 반드시 JSON 형식으로만 출력해 줘.

    [작성 및 분류 상세 규칙]
    1. Category (카테고리 분류):
       - 반드시 '일정', '할일', '아이디어', '기록' 중 딱 하나로만 분류해.
    2. Assignee (담당자/대상자 추출):
       - 음성에서 언급된 담당자 이름, 직급, 업체명, 부서 또는 조사 대상자/응답자를 추출해. 없으면 '미지정'.
    3. Summary (오늘 날짜 + 큰 회의 타이틀):
       - 전체 내용을 대표하는 핵심 제목을 한 줄로 작성하되, 맨 앞에 오늘 날짜([{today_date_str}])를 붙여줘.
    4. Details (장시간 녹음 다중 요약, 조사 문답 Q&A 및 전체 받아쓰기):
       - 녹음 파일이 길 경우(30분 이상), 내용을 시간대별이나 세부 주제별로 나누어 [파트 1], [파트 2] 형태로 체계적으로 다중 요약해.
       - [파트 1: 상세 주제별 다중 요약 및 문답(Q&A) 정리] 논의된 안건들을 시간 흐름 및 주제별로 구분하여 핵심 정리. 특히 경찰 사건 조사나 여론조사/상담처럼 두 사람 이상의 질의응답이 포함된 경우, 누가 어떤 질문(Q)을 했고 어떻게 답변(A)했는지 '질문(Q)과 답변(A)' 구조로 명확히 분리하여 요약할 것. 진술 속 과거 사건 발생 일시는 이곳에 정확히 기록할 것.{image_instruction}
       - [파트 2: 전체 녹음 원본 받아쓰기] 처음부터 끝까지 단 한 문장도 누락 없이 전체 받아쓰기(STT) 기재.
    5. DueDate & EventTime (사건 발생 일시와 실제 스케줄/약속의 명확한 구분):
       - [매우 중요] 과거의 사건 발생 시각이나 진술 속에 등장하는 참고 날짜/시간은 구글 캘린더 등록용 날짜(DueDate, EventTime)에서 철저히 제외할 것!
       - 오직 현재 시각({current_time_str}) 이후로 향후 예정된 출석 요구일, 다음 미팅 약속, 마감 기한 등 실제 미래 스케줄만 날짜(YYYY-MM-DD)와 시간(HH:MM, 24시간제)으로 추출해. 미래 약속이 없으면 반드시 빈칸("")으로 비워둘 것.
    6. Location (약속 장소/업체명/주소 추출 — 내비게이션 길찾기 연동용):
       - 음성이나 첨부 사진에서 실제 방문할 약속 장소, 업체명, 병원/식당/건물명, 지명 또는 도로명·지번 주소가 언급된 경우 내비게이션 검색이 가능하도록 간결하게 추출해(예: '부천 속편한내과', '서울 강남구 테헤란로 123', '여의도 IFC몰').
       - 장소 언급이 없거나 전화·온라인 회의 등 이동 장소가 없는 일정이라면 반드시 빈칸("")으로 비워둘 것.

    [출력 JSON 규격]
    {{
        "Category": "일정, 할일, 아이디어, 기록 중 하나",
        "Assignee": "담당자 이름/업체명 (없으면 '미지정')",
        "Summary": "[{today_date_str}] 전체 내용을 관통하는 큰 타이틀 요약",
        "DueDate": "YYYY-MM-DD (과거 사건일시는 제외하고 실제 미래 약속만 기재, 없으면 빈칸)",
        "EventTime": "HH:MM (실제 미래 약속 시간만 기재, 없으면 빈칸)",
        "Location": "약속 장소/업체명/주소 (내비 검색용, 언급 없으면 빈칸)",
        "Details": "[파트 1: 상세 주제별 다중 요약 및 문답(Q&A) / 이미지 사양 정리]\\n- 핵심 요약: ...\\n- 문답(Q&A): Q. ... / A. ...\\n\\n[파트 2: 전체 녹음 원본 받아쓰기]\\n(전체 받아쓰기 내용 기재)"
    }}
    """
    return prompt

# =====================================================================
# [UI 디자인: 3D 입체 그라데이션 효과가 추가된 최종 CSS]
# =====================================================================
st.set_page_config(page_title=APP_TITLE, page_icon="🎙️", layout="wide")

premium_css = f"""
<style>
    @import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css');
    html, body, [class*="css"] {{ font-family: 'Pretendard', -apple-system, BlinkMacSystemFont, system-ui, sans-serif; }}
    #MainMenu, header, footer, [data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"] {{ visibility: hidden !important; display: none !important; }}
    .block-container {{ padding-top: 1.2rem !important; padding-bottom: 2.5rem !important; padding-left: 1rem !important; padding-right: 1rem !important; max-width: 820px !important; }}
    
    /* 기존 카드 및 배지 디자인 */
    .premium-header {{ background: linear-gradient(135deg, #1e1b4b 0%, #312e81 50%, #4338ca 100%); color: #ffffff; padding: 20px 16px; border-radius: 18px; box-shadow: 0 10px 25px -5px rgba(49, 46, 129, 0.35); margin-bottom: 18px; border: 1px solid rgba(255, 255, 255, 0.12); }}
    .premium-badge {{ display: inline-block; background: rgba(255, 255, 255, 0.18); color: #e0e7ff; font-size: 11px; font-weight: 700; padding: 4px 10px; border-radius: 20px; margin-bottom: 8px; letter-spacing: 0.5px; }}
    .premium-title {{ font-size: clamp(14px, 4.2vw, 22px) !important; font-weight: 800 !important; margin: 0 0 6px 0 !important; line-height: 1.3 !important; white-space: nowrap !important; overflow: hidden !important; text-overflow: ellipsis !important; letter-spacing: -0.5px !important; }}
    .premium-subtitle {{ font-size: clamp(11px, 3.1vw, 13.5px); color: #c7d2fe; margin: 0; font-weight: 400; line-height: 1.45; word-break: keep-all; }}
    .usage-card {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 16px; padding: 16px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.04); margin-bottom: 12px; }}
    .usage-title {{ font-size: 15px; font-weight: 800; color: #1e293b; margin-bottom: 12px; }}
    .usage-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
    .usage-item {{ background: #f8fafc; border-radius: 12px; padding: 12px; border: 1px solid #f1f5f9; }}
    .usage-label {{ font-size: 12px; color: #64748b; font-weight: 600; margin-bottom: 4px; }}
    .usage-value {{ font-size: 16px; font-weight: 800; color: #2563eb; }}
    .mic-guide-card {{ background: #f8fafc; border: 1.5px solid #cbd5e1; border-left: 6px solid #000000; border-radius: 14px; padding: 15px 16px; margin-top: 8px; margin-bottom: 14px; word-break: keep-all; }}
    .inline-mic-icon {{ display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; border-radius: 50%; background-color: #000000; color: #ffffff; vertical-align: middle; margin: 0 2px; }}
    .inline-stop-icon {{ display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; border-radius: 50%; background-color: #ef4444; color: #ffffff; vertical-align: middle; margin: 0 2px; }}
    .login-card {{ background: #ffffff; border: 1.5px solid #cbd5e1; border-radius: 16px; padding: 26px 20px; text-align: center; box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.05); margin-top: 15px; margin-bottom: 14px; word-break: keep-all; }}
    
    [data-testid="stAudioInput"] {{ border: 2px solid #000000 !important; border-radius: 14px !important; padding: 12px !important; background-color: #ffffff !important; }}
    [data-testid="stAudioInput"] button:first-of-type {{ transform: scale(1.35) !important; margin-left: 6px !important; margin-right: 10px !important; }}
    
    /* -------------------------------------------------------------
       [신규 디자인] 3D 그라데이션 입체 버튼 구현 (Primary Button 타겟팅)
       ------------------------------------------------------------- */
    div.stButton > button[kind="primary"] {{
        background: linear-gradient(135deg, #4338ca 0%, #6366f1 50%, #818cf8 100%) !important;
        color: #ffffff !important;
        border: none !important;
        border-radius: 14px !important;
        box-shadow: 0 10px 20px -5px rgba(67, 56, 202, 0.5), 0 4px 6px -2px rgba(0, 0, 0, 0.05) !important;
        transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1) !important;
        font-weight: 800 !important;
        padding: 0.65rem 1.2rem !important;
        letter-spacing: -0.5px !important;
    }}
    /* 마우스를 올렸을 때(호버) 톡 튀어나오는 효과 */
    div.stButton > button[kind="primary"]:hover {{
        transform: translateY(-3px) !important;
        box-shadow: 0 14px 24px -4px rgba(67, 56, 202, 0.6), 0 6px 8px -2px rgba(0, 0, 0, 0.08) !important;
        background: linear-gradient(135deg, #3730a3 0%, #4f46e5 50%, #6366f1 100%) !important;
        color: #ffffff !important;
        border: none !important;
    }}
    /* 클릭했을 때 살짝 눌리는 효과 */
    div.stButton > button[kind="primary"]:active {{
        transform: translateY(1px) !important;
        box-shadow: 0 6px 12px -3px rgba(67, 56, 202, 0.5) !important;
    }}

    /* -------------------------------------------------------------
       [신규 디자인] 상단 API 키 변경 & 로그아웃 1줄 바둑판 배치 + 블루 파스텔 스타일
       ------------------------------------------------------------- */
    div[data-testid="stElementContainer"]:has(.pastel-grid-btn-marker),
    div.element-container:has(.pastel-grid-btn-marker) {{
        display: none !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }}
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) {{
        display: grid !important;
        grid-template-columns: 1fr 1fr !important;
        gap: 10px !important;
        width: 100% !important;
        margin-top: 2px !important;
        margin-bottom: 8px !important;
    }}
    @media (max-width: 768px) {{
        div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) > div[data-testid="stColumn"],
        div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) > div[data-testid="column"] {{
            width: 100% !important;
            min-width: 0 !important;
            max-width: 100% !important;
            flex: 1 1 50% !important;
        }}
    }}
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) > div[data-testid="stColumn"],
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) > div[data-testid="column"] {{
        width: 100% !important;
        min-width: 0 !important;
    }}
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) div.stButton > button {{
        background: linear-gradient(135deg, #e0f2fe 0%, #dbeafe 50%, #bfdbfe 100%) !important;
        color: #1e3a8a !important;
        border: 1.5px solid #93c5fd !important;
        border-radius: 12px !important;
        font-weight: 800 !important;
        font-size: 14px !important;
        padding: 10px 10px !important;
        box-shadow: 0 4px 10px -2px rgba(59, 130, 246, 0.18) !important;
        transition: all 0.2s ease !important;
        width: 100% !important;
        white-space: nowrap !important;
    }}
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) div.stButton > button:hover {{
        background: linear-gradient(135deg, #bae6fd 0%, #bfdbfe 50%, #93c5fd 100%) !important;
        color: #1d4ed8 !important;
        border-color: #60a5fa !important;
        transform: translateY(-2px) !important;
        box-shadow: 0 6px 14px -2px rgba(59, 130, 246, 0.28) !important;
    }}
    div[data-testid="stHorizontalBlock"]:has(.pastel-grid-btn-marker) div.stButton > button:active {{
        transform: translateY(1px) !important;
    }}
</style>

<div class="premium-header">
    <div class="premium-badge">✨ AI SMART VOICE WORKSPACE</div>
    <div class="premium-title">🎙️ {APP_TITLE}</div>
    <div class="premium-subtitle">{APP_SUBTITLE}</div>
</div>
"""
st.markdown(premium_css, unsafe_allow_html=True)

cookie_manager = stx.CookieManager(key="voice_app_cookie_mgr")
all_cookies = cookie_manager.get_all()

# --- 구글 OAuth 2.0 권한 및 시크릿 설정 로드 ---
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/calendar.events"
]

try:
    oauth_secrets = st.secrets["google_oauth"]
    client_config = {
        "web": {
            "client_id": oauth_secrets["client_id"],
            "project_id": oauth_secrets["project_id"],
            "auth_uri": oauth_secrets["auth_uri"],
            "token_uri": oauth_secrets["token_uri"],
            "auth_provider_x509_cert_url": oauth_secrets["auth_provider_x509_cert_url"],
            "client_secret": oauth_secrets["client_secret"],
            "redirect_uris": [REDIRECT_URI]
        }
    }
except Exception:
    st.error("⚠️ `.streamlit/secrets.toml` 설정 파일을 찾을 수 없거나 형식이 올바르지 않습니다.")
    st.stop()

@st.cache_resource
def get_flow_store():
    return {}

flow_store = get_flow_store()

if "credentials" in st.session_state:
    saved_scopes = st.session_state["credentials"].scopes or []
    if "https://www.googleapis.com/auth/calendar.events" not in saved_scopes:
        del st.session_state["credentials"]

if "credentials" not in st.session_state and "code" in st.query_params and "state" in st.query_params:
    auth_code = st.query_params["code"]
    state_key = st.query_params["state"]
    try:
        if state_key in flow_store:
            flow = flow_store.pop(state_key)
            flow.fetch_token(code=auth_code)
            creds = flow.credentials
            st.session_state["credentials"] = creds
            st.session_state["logged_out_flag"] = False
            existing_cookies = all_cookies or {}
            prev_rt_encoded = existing_cookies.get("voice_rt", "") or st.query_params.get("rt", "")
            final_rt = creds.refresh_token
            if not final_rt and prev_rt_encoded:
                try:
                    final_rt = base64.b64decode(prev_rt_encoded.encode()).decode()
                except Exception:
                    final_rt = prev_rt_encoded
            existing_ak = st.query_params.get("ak", "") or existing_cookies.get("voice_ak", "")
            st.query_params.clear()
            if final_rt:
                encoded_rt = base64.b64encode(final_rt.encode()).decode()
                st.session_state["saved_rt_encoded"] = encoded_rt
                st.session_state["oauth_popup_return_rt"] = encoded_rt
                st.query_params["rt"] = encoded_rt
                cookie_manager.set("voice_rt", encoded_rt, expires_at=datetime.now() + timedelta(days=COOKIE_EXPIRY_DAYS), key="set_rt_cookie_init")
            if existing_ak:
                st.query_params["ak"] = existing_ak
        else:
            st.query_params.clear()
            st.rerun()
    except Exception as e:
        st.error(f"인증 처리 중 오류가 발생했습니다: {e}")
        st.query_params.clear()
        st.stop()

if "credentials" not in st.session_state and "rt" in st.query_params:
    st.session_state["logged_out_flag"] = False

if "credentials" not in st.session_state and not st.session_state.get("logged_out_flag"):
    existing_cookies = all_cookies or {}
    raw_rt_cookie = existing_cookies.get("voice_rt", "")
    raw_rt_param = st.query_params.get("rt", "")
    encoded_rt = raw_rt_param or raw_rt_cookie or st.session_state.get("saved_rt_encoded", "")
    if not encoded_rt:
        sync_attempts = st.session_state.get("cookie_sync_attempts", 0)
        if sync_attempts < 2:
            st.session_state["cookie_sync_attempts"] = sync_attempts + 1
            st.markdown(
                """
                <div style="text-align: center; padding-top: 60px;">
                    <div style="font-size: 42px; margin-bottom: 14px;">🔐</div>
                    <div style="font-size: 18px; font-weight: 800; color: #1e293b;">자동 로그인 중입니다...</div>
                    <div style="font-size: 14px; color: #64748b; margin-top: 6px;">저장된 구글 계정 정보를 확인하고 있습니다. 잠시만 기다려 주세요.</div>
                </div>
                """,
                unsafe_allow_html=True
            )
            time.sleep(0.8 if sync_attempts == 0 else 1.2)
            st.rerun()
    if encoded_rt:
        try:
            try:
                decoded_rt = base64.b64decode(encoded_rt.encode()).decode()
            except Exception:
                decoded_rt = encoded_rt
            auto_creds = Credentials(token=None, refresh_token=decoded_rt, token_uri=oauth_secrets["token_uri"], client_id=oauth_secrets["client_id"], client_secret=oauth_secrets["client_secret"], scopes=SCOPES)
            auto_creds.refresh(Request())
            st.session_state["credentials"] = auto_creds
            st.session_state["saved_rt_encoded"] = encoded_rt
            st.session_state["session_expired_notice"] = False
            if "rt" not in st.query_params:
                st.query_params["rt"] = encoded_rt
        except Exception:
            st.session_state["saved_rt_encoded"] = ""
            st.session_state["session_expired_notice"] = True
            if "rt" in st.query_params:
                del st.query_params["rt"]
            try:
                cookie_manager.delete("voice_rt", key="del_expired_rt_cookie")
            except Exception:
                pass
            st.rerun()

def get_valid_credentials():
    creds = st.session_state["credentials"]
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            st.session_state["credentials"] = creds
        except Exception:
            pass
    return creds

def get_or_create_drive_folder(creds, folder_name=DRIVE_FOLDER_NAME):
    if "drive_audio_folder_id" in st.session_state and st.session_state["drive_audio_folder_id"]:
        return st.session_state["drive_audio_folder_id"]
    authed_session = AuthorizedSession(creds)
    query = f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    try:
        res = authed_session.get("https://www.googleapis.com/drive/v3/files", params={"q": query, "fields": "files(id, name)", "pageSize": 1})
        if res.status_code == 200:
            files = res.json().get("files", [])
            if files:
                folder_id = files[0]["id"]
                st.session_state["drive_audio_folder_id"] = folder_id
                return folder_id
        folder_metadata = {"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}
        create_res = authed_session.post("https://www.googleapis.com/drive/v3/files", json=folder_metadata)
        if create_res.status_code in [200, 201]:
            folder_id = create_res.json().get("id")
            st.session_state["drive_audio_folder_id"] = folder_id
            return folder_id
    except Exception:
        pass
    return None

# =====================================================================
# [무결점 4중 금고 로직 보존]
# =====================================================================
def save_api_key_to_cloud_vault(creds, encoded_key):
    try:
        client_gspread = gspread.authorize(creds)
        try:
            spreadsheet = client_gspread.open(SHEET_NAME)
            sheet1 = spreadsheet.sheet1
        except gspread.exceptions.SpreadsheetNotFound:
            spreadsheet = client_gspread.create(SHEET_NAME)
            sheet1 = spreadsheet.sheet1
            
        try:
            sheet1.update(range_name="A1:I1", values=[SHEET_HEADERS + [encoded_key]])
        except Exception:
            try:
                sheet1.update(range_name="I1", values=[[encoded_key]])
            except Exception:
                pass
            
        try:
            ws = spreadsheet.worksheet(CONFIG_SHEET_TAB)
        except gspread.exceptions.WorksheetNotFound:
            ws = spreadsheet.add_worksheet(title=CONFIG_SHEET_TAB, rows=10, cols=2)
            try:
                ws.hide()
            except Exception:
                pass
        ws.update(range_name="A1:B1", values=[["GEMINI_API_KEY", encoded_key]])
    except Exception:
        pass

    try:
        authed_session = AuthorizedSession(creds)
        folder_id = get_or_create_drive_folder(creds, DRIVE_FOLDER_NAME)
        q_str = f"name = '{VAULT_FILE_NAME}' and trashed = false"
        if folder_id:
            q_str = f"'{folder_id}' in parents and name = '{VAULT_FILE_NAME}' and trashed = false"
        res = authed_session.get("https://www.googleapis.com/drive/v3/files", params={"q": q_str, "fields": "files(id)", "pageSize": 5})
        if res.status_code == 200:
            for f in res.json().get("files", []):
                authed_session.delete(f"https://www.googleapis.com/drive/v3/files/{f['id']}")
        if encoded_key:
            metadata = {"name": VAULT_FILE_NAME, "mimeType": "application/json"}
            if folder_id:
                metadata["parents"] = [folder_id]
            vault_payload = json.dumps({"ak": encoded_key, "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")})
            files = {
                "data": ("metadata", json.dumps(metadata), "application/json"),
                "file": ("vault", vault_payload.encode("utf-8"), "application/json")
            }
            authed_session.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", files=files)
    except Exception:
        pass

def load_api_key_from_cloud_vault(creds):
    try:
        client_gspread = gspread.authorize(creds)
        spreadsheet = client_gspread.open(SHEET_NAME)
        
        try:
            sheet1 = spreadsheet.sheet1
            row1 = sheet1.row_values(1)
            if len(row1) >= 9 and len(row1[8].strip()) > 10:
                return row1[8].strip()
        except Exception:
            pass
            
        try:
            ws = spreadsheet.worksheet(CONFIG_SHEET_TAB)
            val_b1 = ws.acell("B1").value
            if val_b1 and len(val_b1.strip()) > 10:
                try:
                    spreadsheet.sheet1.update(range_name="I1", values=[[val_b1.strip()]])
                except Exception:
                    pass
                return val_b1.strip()
        except Exception:
            pass
    except Exception:
        pass

    try:
        authed_session = AuthorizedSession(creds)
        folder_id = get_or_create_drive_folder(creds, DRIVE_FOLDER_NAME)
        for q_str in [
            f"'{folder_id}' in parents and name = '{VAULT_FILE_NAME}' and trashed = false" if folder_id else "",
            f"name = '{VAULT_FILE_NAME}' and trashed = false",
            "name = '_voice_api_key_vault.json' and trashed = false"
        ]:
            if not q_str:
                continue
            res = authed_session.get("https://www.googleapis.com/drive/v3/files", params={"q": q_str, "fields": "files(id)", "pageSize": 1})
            if res.status_code == 200:
                files = res.json().get("files", [])
                if files:
                    file_id = files[0]["id"]
                    content_res = authed_session.get(f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media")
                    if content_res.status_code == 200:
                        data = content_res.json()
                        ak_val = data.get("ak", "").strip()
                        if ak_val:
                            return ak_val
    except Exception:
        pass

    return ""

if "credentials" not in st.session_state:
    if "code" in st.query_params or "rt" in st.query_params:
        st.query_params.clear()
        st.rerun()

    if len(flow_store) > 100:
        flow_store.clear()
    flow = Flow.from_client_config(client_config, scopes=SCOPES, redirect_uri=REDIRECT_URI)
    auth_url, state_key = flow.authorization_url(prompt="consent", access_type="offline", include_granted_scopes="true")
    flow_store[state_key] = flow

    if st.session_state.get("session_expired_notice"):
        login_notice_html = "<div style='background:#fef3c7; border:1px solid #f59e0b; color:#92400e; padding:10px 14px; border-radius:10px; font-size:13.5px; font-weight:700; margin-bottom:16px;'>⚠️ 기존 보안 로그인 기간이 만료되었습니다. 아래 버튼을 눌러 다시 로그인해 주세요.</div>"
    elif st.session_state.get("logged_out_flag"):
        login_notice_html = "<div style='background:#eff6ff; border:1px solid #93c5fd; color:#1e40af; padding:10px 14px; border-radius:10px; font-size:13.5px; font-weight:700; margin-bottom:16px;'>🔒 로그아웃되었습니다. 다시 이용하시려면 아래 버튼으로 로그인해 주세요.</div>"
    else:
        login_notice_html = "<div style='background:#f1f5f9; border:1px solid #cbd5e1; color:#334155; padding:10px 14px; border-radius:10px; font-size:13px; font-weight:600; margin-bottom:16px;'>💡 기존 로그인 정보가 남아 있다면 잠시 후 자동 로그인됩니다.<br>처음 이용하시거나 자동 로그인이 되지 않으면 아래 버튼을 눌러 다시 로그인해 주세요.</div>"

    st.markdown(f"""
        <div class="login-card">
            <div style="font-size: 42px; margin-bottom: 10px;">🔐</div>
            <h3 style="margin: 0 0 12px 0; color: #1e293b; font-weight: 800;">구글 워크스페이스 안전 연동</h3>
            {login_notice_html}
            <p style="color: #475569; font-size: 14px; margin-bottom: 20px; line-height: 1.7;">
                한 번 로그인하면 <b>앱을 닫아도 로그아웃 전까지 계정이 영구 유지</b>되며,<br>
                모든 데이터는 <b>본인의 구글 시트와 캘린더에만 독립적으로 저장</b>됩니다.
            </p>
            <a href="{auth_url}" target="_blank" style="display: block; background-color: #ffffff; border: 2.5px solid #2563eb; color: #2563eb !important; padding: 15px 20px; text-decoration: none !important; border-radius: 12px; font-size: 16px; font-weight: 800; box-shadow: 0 4px 12px rgba(37, 99, 235, 0.15);">
                🚀 내 Google 계정으로 로그인 시작하기
            </a>
        </div>
    """, unsafe_allow_html=True)
    st.stop()

if st.session_state.get("oauth_popup_return_rt"):
    ret_rt = st.session_state.pop("oauth_popup_return_rt")
    ret_ak = st.query_params.get("ak", "")
    target_return_url = f"{REDIRECT_URI}?rt={ret_rt}" + (f"&ak={ret_ak}" if ret_ak else "")
    components.html(
        f"""
        <script>
        (function() {{
            try {{
                var topWin = window.top || window;
                if (topWin.opener && !topWin.opener.closed) {{
                    topWin.opener.location.replace({json.dumps(target_return_url)});
                    setTimeout(function() {{ topWin.close(); }}, 150);
                }}
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0
    )

if "credentials" in st.session_state and st.session_state.get("saved_rt_encoded"):
    existing_cookies = all_cookies or {}
    if not existing_cookies.get("voice_rt"):
        cookie_manager.set("voice_rt", st.session_state["saved_rt_encoded"], expires_at=datetime.now() + timedelta(days=COOKIE_EXPIRY_DAYS), key="reinforce_rt_cookie")

def sync_today_usage_from_sheet(today_date_str):
    try:
        creds = get_valid_credentials()
        client_gspread = gspread.authorize(creds)
        sheet = client_gspread.open(SHEET_NAME).sheet1
        all_rows = sheet.get_all_values()
        if not all_rows:
            return 0, 0.0
            
        if len(all_rows[0]) >= 9 and all_rows[0][8].strip() and not st.session_state.get("key_cleared_flag"):
            if not st.session_state.get("saved_api_key"):
                try:
                    raw_encoded_ak = all_rows[0][8].strip()
                    decoded_ak = base64.b64decode(raw_encoded_ak.encode()).decode()
                    if decoded_ak.startswith("AIza"):
                        st.session_state["saved_api_key"] = decoded_ak
                        st.query_params["ak"] = raw_encoded_ak
                except Exception:
                    pass

        if len(all_rows) <= 1:
            return 0, 0.0
        today_count = 0
        total_chars = 0
        for row in all_rows[1:]:
            if row and row[0].startswith(today_date_str):
                today_count += 1
                if len(row) >= 5:
                    total_chars += len(row[4])
        est_mins = max(today_count * 0.5, round(total_chars / 350.0, 1)) if today_count > 0 else 0.0
        return today_count, est_mins
    except Exception:
        return 0, 0.0

now_kst = datetime.now(KST)
today_str = now_kst.strftime("%Y-%m-%d")

if "saved_api_key" not in st.session_state:
    st.session_state["saved_api_key"] = ""

if "sheet_synced_flag" not in st.session_state or st.session_state.get("usage_date") != today_str:
    st.session_state["usage_date"] = today_str
    s_count, s_mins = sync_today_usage_from_sheet(today_str)
    st.session_state["daily_request_count"] = s_count
    st.session_state["daily_used_seconds"] = s_mins * 60.0
    st.session_state["sheet_synced_flag"] = True

if not st.session_state["saved_api_key"] and not st.session_state.get("key_cleared_flag"):
    existing_cookies = all_cookies or {}
    encoded_ak = existing_cookies.get("voice_ak", "") or st.query_params.get("ak", "")
    
    if not encoded_ak and "credentials" in st.session_state:
        creds = get_valid_credentials()
        encoded_ak = load_api_key_from_cloud_vault(creds)
    elif encoded_ak and "credentials" in st.session_state and not st.session_state.get("vault_synced_once"):
        st.session_state["vault_synced_once"] = True
        creds = get_valid_credentials()
        save_api_key_to_cloud_vault(creds, encoded_ak)
        
    if encoded_ak:
        try:
            decoded_key = base64.b64decode(encoded_ak.encode()).decode()
            st.session_state["saved_api_key"] = decoded_key
            st.session_state["vault_synced_once"] = True
            if "ak" not in st.query_params:
                st.query_params["ak"] = encoded_ak
            if not existing_cookies.get("voice_ak"):
                cookie_manager.set("voice_ak", encoded_ak, expires_at=datetime.now() + timedelta(days=COOKIE_EXPIRY_DAYS), key="restore_ak_cookie")
        except Exception:
            pass

def upload_audio_to_drive(creds, audio_bytes, mime_type, file_title="Voice_Record"):
    if not audio_bytes:
        return ""
    authed_session = AuthorizedSession(creds)
    folder_id = get_or_create_drive_folder(creds, DRIVE_FOLDER_NAME)
    ext = "mp3" if "mp3" in mime_type else ("m4a" if "mp4" in mime_type else ("ogg" if "ogg" in mime_type else "wav"))
    metadata = {"name": f"{file_title}_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}.{ext}"}
    if folder_id:
        metadata["parents"] = [folder_id]

    total_size = len(audio_bytes)

    # 5MB 이하 소용량: 기존 multipart 업로드 유지
    if total_size <= DRIVE_SIMPLE_UPLOAD_LIMIT_BYTES:
        files = {"data": ("metadata", json.dumps(metadata), "application/json"), "file": ("audio", audio_bytes, mime_type)}
        try:
            res = authed_session.post(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                files=files,
                timeout=120
            )
            if res.status_code in [200, 201]:
                file_id = res.json().get("id")
                return f"https://drive.google.com/file/d/{file_id}/view" if file_id else ""
            return ""
        except Exception:
            return ""

    # 5MB 초과 대용량: Google Drive API v3 Resumable 청크 이어올리기
    try:
        init_headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(total_size),
        }
        init_res = authed_session.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
            data=json.dumps(metadata).encode("utf-8"),
            headers=init_headers,
            timeout=60,
        )
        if init_res.status_code not in (200, 201):
            return ""

        upload_url = init_res.headers.get("Location")
        if not upload_url:
            return ""

        offset = 0
        while offset < total_size:
            end = min(offset + DRIVE_RESUMABLE_CHUNK_BYTES, total_size)
            chunk = audio_bytes[offset:end]
            chunk_headers = {
                "Content-Length": str(len(chunk)),
                "Content-Type": mime_type,
                "Content-Range": f"bytes {offset}-{end - 1}/{total_size}",
            }

            put_res = None
            for attempt in range(DRIVE_CHUNK_MAX_RETRIES):
                put_res = authed_session.put(
                    upload_url,
                    data=chunk,
                    headers=chunk_headers,
                    timeout=180,
                )
                if put_res.status_code in (200, 201, 308):
                    break
                if put_res.status_code in (429, 500, 502, 503, 504) and attempt < DRIVE_CHUNK_MAX_RETRIES - 1:
                    time.sleep(2 ** attempt)
                    continue
                return ""

            if put_res is None:
                return ""

            if put_res.status_code in (200, 201):
                file_id = put_res.json().get("id")
                return f"https://drive.google.com/file/d/{file_id}/view" if file_id else ""

            if put_res.status_code == 308:
                range_header = put_res.headers.get("Range")
                if range_header and "-" in range_header:
                    try:
                        last_byte = int(range_header.split("-")[-1])
                        offset = last_byte + 1
                    except ValueError:
                        offset = end
                else:
                    offset = end
            else:
                return ""

        return ""
    except Exception:
        return ""

def upload_image_to_drive(creds, img_bytes, mime_type, file_title="Voice_Photo"):
    authed_session = AuthorizedSession(creds)
    folder_id = get_or_create_drive_folder(creds, DRIVE_FOLDER_NAME)
    ext = "png" if "png" in mime_type else ("webp" if "webp" in mime_type else "jpg")
    metadata = {"name": f"{file_title}_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}.{ext}"}
    if folder_id:
        metadata["parents"] = [folder_id]
    files = {"data": ("metadata", json.dumps(metadata), "application/json"), "file": ("image", img_bytes, mime_type)}
    try:
        res = authed_session.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", files=files)
        if res.status_code in [200, 201]:
            file_id = res.json().get("id")
            return f"https://drive.google.com/file/d/{file_id}/view"
        return ""
    except Exception:
        return ""

def upload_text_to_drive(creds, text_content, file_name):
    authed_session = AuthorizedSession(creds)
    folder_id = get_or_create_drive_folder(creds, DRIVE_FOLDER_NAME)
    metadata = {"name": file_name, "mimeType": "text/plain"}
    if folder_id:
        metadata["parents"] = [folder_id]
    files = {"data": ("metadata", json.dumps(metadata), "application/json"), "file": ("text", text_content.encode("utf-8") if isinstance(text_content, str) else text_content, "text/plain; charset=utf-8")}
    try:
        res = authed_session.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", files=files)
        if res.status_code in [200, 201]:
            file_id = res.json().get("id")
            return f"https://drive.google.com/file/d/{file_id}/view"
        return ""
    except Exception:
        return ""

def detect_audio_mime_type(audio_bytes):
    if not audio_bytes or len(audio_bytes) < 12:
        return "audio/wav"
    header = audio_bytes[:16]
    if header.startswith(b"ID3") or header[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
        return "audio/mp3"
    if b"ftyp" in header:
        return "audio/mp4"
    if header.startswith(b"OggS"):
        return "audio/ogg"
    return "audio/wav"

def compress_wav_for_speech(audio_bytes, min_bytes=WAV_COMPRESS_MIN_BYTES, target_rate=WAV_TARGET_SAMPLE_RATE):
    """외부 패키지 없이 표준 라이브러리(wave, array, io)만으로 대용량 16-bit WAV를 16kHz 이하 모노로 고속 경량화합니다."""
    try:
        if not isinstance(audio_bytes, (bytes, bytearray, memoryview)):
            return audio_bytes
        orig_len = len(audio_bytes)
        if orig_len < min_bytes or orig_len < 44:
            return audio_bytes
        if audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
            return audio_bytes

        with wave.open(io.BytesIO(audio_bytes), "rb") as wf_in:
            nchannels = wf_in.getnchannels()
            sampwidth = wf_in.getsampwidth()
            framerate = wf_in.getframerate()
            comptype = wf_in.getcomptype()

            if sampwidth != 2 or comptype != "NONE" or nchannels < 1 or framerate <= 0:
                return audio_bytes
            if nchannels == 1 and framerate <= target_rate:
                return audio_bytes

            step = max(1, round(framerate / target_rate)) if framerate > target_rate else 1
            out_rate = framerate // step
            if nchannels == 1 and step == 1:
                return audio_bytes

            stride = nchannels * step
            frame_size = nchannels * sampwidth
            chunk_frames = step * 32768
            need_byteswap = sys.byteorder != "little"

            out_buf = io.BytesIO()
            with wave.open(out_buf, "wb") as wf_out:
                wf_out.setnchannels(1)
                wf_out.setsampwidth(2)
                wf_out.setframerate(out_rate)

                channel_offset = 0
                channel_checked = (nchannels == 1)

                while True:
                    raw = wf_in.readframes(chunk_frames)
                    if not raw:
                        break
                    rem = len(raw) % frame_size
                    if rem:
                        raw = raw[:-rem]
                        if not raw:
                            break

                    samples = array.array("h")
                    samples.frombytes(raw)
                    if need_byteswap:
                        samples.byteswap()

                    if not channel_checked:
                        probe_l = samples[0::stride]
                        if probe_l and not any(probe_l):
                            probe_r = samples[1::stride]
                            if any(probe_r):
                                channel_offset = 1
                        channel_checked = True

                    reduced = samples[channel_offset::stride]
                    if need_byteswap:
                        reduced.byteswap()
                    wf_out.writeframesraw(reduced.tobytes())

            compressed_bytes = out_buf.getvalue()
            if not compressed_bytes or len(compressed_bytes) >= orig_len:
                return audio_bytes
            return compressed_bytes
    except Exception:
        return audio_bytes

ALLOWED_CATEGORIES = {"일정", "할일", "아이디어", "기록"}
EXPECTED_JSON_KEYS = ("Category", "Assignee", "Summary", "DueDate", "EventTime", "Location", "Details")
EMPTY_PLACEHOLDERS = {"없음", "해당없음", "해당 없음", "미지정", "null", "none", "n/a", "-"}

def _strip_code_fences(text):
    cleaned = text.lstrip("\ufeff").strip()
    cleaned = re.sub(r"^```(?:json|JSON)?\s*\r?\n?", "", cleaned)
    cleaned = re.sub(r"\r?\n?```\s*$", "", cleaned)
    return cleaned.strip()

def _trim_incomplete_trailing_escape(s):
    s = re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", s)
    bs_count = len(s) - len(s.rstrip("\\"))
    if bs_count % 2 == 1:
        s = s[:-1]
    return s

def _repair_truncated_json(text):
    start_idx = text.find("{")
    if start_idx == -1:
        return None
    s = text[start_idx:]

    in_string = False
    escape = False
    for ch in s:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True

    repaired = s
    if in_string:
        repaired = _trim_incomplete_trailing_escape(repaired) + '"'

    def _close_and_parse(candidate):
        c = candidate.rstrip()
        if c.endswith(":"):
            c += ' ""'
        c = re.sub(r",\s*$", "", c)
        in_str = False
        esc = False
        stk = []
        for ch in c:
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch in "{[":
                    stk.append(ch)
                elif ch == "}" and stk and stk[-1] == "{":
                    stk.pop()
                elif ch == "]" and stk and stk[-1] == "[":
                    stk.pop()
        closing = "".join("}" if b == "{" else "]" for b in reversed(stk))
        try:
            obj = json.loads(c + closing, strict=False)
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    parsed = _close_and_parse(repaired)
    if parsed is not None:
        return parsed

    trimmed = re.sub(r',\s*"[^"]*"\s*:?\s*$', "", repaired.rstrip())
    if trimmed != repaired.rstrip():
        return _close_and_parse(trimmed)
    return None

def _unescape_json_fragment(val):
    val = _trim_incomplete_trailing_escape(val)
    try:
        return json.loads(f'"{val}"', strict=False)
    except Exception:
        def _decode_u(match):
            try:
                return chr(int(match.group(1), 16))
            except Exception:
                return match.group(0)
        val = re.sub(r"\\u([0-9a-fA-F]{4})", _decode_u, val)
        return (
            val.replace("\\n", "\n")
               .replace("\\r", "\r")
               .replace("\\t", "\t")
               .replace('\\"', '"')
               .replace("\\\\", "\\")
        )

def _extract_fields_by_key_boundaries(text):
    key_pattern = re.compile(r'"(?P<key>' + "|".join(EXPECTED_JSON_KEYS) + r')"\s*:\s*"')
    matches = list(key_pattern.finditer(text))
    if not matches:
        return {}
    extracted = {}
    for idx, match in enumerate(matches):
        key = match.group("key")
        val_start = match.end()
        if idx + 1 < len(matches):
            raw_slice = text[val_start:matches[idx + 1].start()]
            raw_slice = re.sub(r'"\s*,\s*$', "", raw_slice.rstrip())
        else:
            raw_slice = text[val_start:]
            raw_slice = re.sub(r'"\s*,?\s*\}?\s*$', "", raw_slice.rstrip())
        extracted[key] = _unescape_json_fragment(raw_slice)
    return extracted

def _to_clean_str(val):
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        return "\n".join(str(x) for x in val if x is not None)
    return str(val)

def _normalize_gemini_result(data, today_date_str):
    category = _to_clean_str(data.get("Category")).strip()
    if category not in ALLOWED_CATEGORIES:
        category = "기록"
    assignee = _to_clean_str(data.get("Assignee")).strip()
    if not assignee or assignee.lower() in EMPTY_PLACEHOLDERS:
        assignee = "미지정"
    summary = _to_clean_str(data.get("Summary")).strip()
    if not summary:
        summary = f"[{today_date_str}] 음성 분석 기록"
    details = _to_clean_str(data.get("Details")).strip()
    due_date = _to_clean_str(data.get("DueDate")).strip()
    if due_date.lower() in EMPTY_PLACEHOLDERS:
        due_date = ""
    event_time = _to_clean_str(data.get("EventTime")).strip()
    if event_time.lower() in EMPTY_PLACEHOLDERS:
        event_time = ""
    location = _to_clean_str(data.get("Location")).strip()
    if location.lower() in EMPTY_PLACEHOLDERS:
        location = ""
    return {
        "Category": category,
        "Assignee": assignee,
        "Summary": summary,
        "Details": details,
        "DueDate": due_date,
        "EventTime": event_time,
        "Location": location,
    }

def safe_parse_gemini_json(raw_text, today_date_str):
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        return _normalize_gemini_result({}, today_date_str)
    cleaned = _strip_code_fences(raw_text)
    for strict_mode in (True, False):
        try:
            parsed = json.loads(cleaned, strict=strict_mode)
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                parsed = parsed[0]
            if isinstance(parsed, dict):
                return _normalize_gemini_result(parsed, today_date_str)
        except Exception:
            pass
    repaired = _repair_truncated_json(cleaned)
    if isinstance(repaired, dict):
        return _normalize_gemini_result(repaired, today_date_str)
    regex_extracted = _extract_fields_by_key_boundaries(cleaned)
    if regex_extracted:
        return _normalize_gemini_result(regex_extracted, today_date_str)
    return _normalize_gemini_result({"Details": cleaned}, today_date_str)

def extract_response_text(response):
    if response is None:
        return "", "EMPTY_RESPONSE_OBJECT"
    finish_reason_str = ""
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        fr = getattr(candidates[0], "finish_reason", None)
        if fr is not None:
            finish_reason_str = str(fr)
    try:
        direct_text = response.text
        if isinstance(direct_text, str) and direct_text.strip():
            return direct_text, finish_reason_str
    except Exception:
        pass
    collected_parts = []
    for cand in candidates:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            if getattr(part, "thought", False):
                continue
            p_text = getattr(part, "text", None)
            if isinstance(p_text, str) and p_text:
                collected_parts.append(p_text)
        if collected_parts:
            break
    if collected_parts:
        joined = "".join(collected_parts)
        if joined.strip():
            return joined, finish_reason_str
    reasons = []
    prompt_fb = getattr(response, "prompt_feedback", None)
    block_reason = getattr(prompt_fb, "block_reason", None)
    if block_reason:
        reasons.append(f"block_reason={block_reason}")
    if finish_reason_str:
        reasons.append(f"finish_reason={finish_reason_str}")
    return "", (", ".join(reasons) if reasons else "EMPTY_TEXT")

def build_model_gen_config(model_name, json_schema, include_thinking_config=True):
    max_tokens = MODEL_MAX_OUTPUT_TOKENS.get(model_name, DEFAULT_MAX_OUTPUT_TOKENS)
    config_kwargs = {
        "response_mime_type": "application/json",
        "response_schema": json_schema,
        "temperature": 0.1,
        "max_output_tokens": max_tokens,
    }
    if include_thinking_config and ("2.5" in model_name or "3." in model_name or "latest" in model_name) and hasattr(types, "ThinkingConfig"):
        try:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass
    return types.GenerateContentConfig(**config_kwargs)

def discover_available_flash_models(client_gemini, exclude_models):
    discovered = []
    try:
        for m in client_gemini.models.list():
            m_name = getattr(m, "name", "") or ""
            short_name = m_name.replace("models/", "").strip()
            if not short_name or short_name in exclude_models:
                continue
            low = short_name.lower()
            if "flash" not in low or any(skip in low for skip in ("image", "tts", "audio-only", "live", "embedding")):
                continue
            actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or []
            if actions and not any("generateContent" in str(a) for a in actions):
                continue
            discovered.append(short_name)
    except Exception:
        pass
    discovered.sort(reverse=True)
    return discovered[:5]

if "last_processed_hash" not in st.session_state:
    st.session_state["last_processed_hash"] = None

def generate_with_model_fallback(client_gemini, contents_payload, json_schema):
    last_error = None
    candidate_models = list(GEMINI_MODEL_CANDIDATES)
    discovered_checked = False

    for attempt in range(2):
        idx = 0
        while idx < len(candidate_models):
            model_name = candidate_models[idx]
            idx += 1
            for use_thinking in (True, False):
                try:
                    model_config = build_model_gen_config(model_name, json_schema, include_thinking_config=use_thinking)
                    response = client_gemini.models.generate_content(
                        model=model_name,
                        contents=contents_payload,
                        config=model_config
                    )
                    raw_text, finish_reason_str = extract_response_text(response)
                    if not raw_text.strip():
                        last_error = RuntimeError(f"AI 응답 본문이 비어 있습니다 (모델: {model_name}, 사유: {finish_reason_str})")
                        time.sleep(RETRY_DELAY_SECONDS)
                        break
                    return raw_text, model_name, finish_reason_str
                except Exception as err:
                    err_str = str(err)
                    err_lower = err_str.lower()
                    last_error = err
                    if use_thinking and ("400" in err_str or "invalid_argument" in err_lower or "thinking" in err_lower):
                        continue
                    if "404" in err_str or "not_found" in err_lower or "no longer available" in err_lower or "not found" in err_lower or "timeout" in err_lower or "timed out" in err_lower or "deadline" in err_lower:
                        break
                    if "503" in err_str or "unavailable" in err_lower or "high demand" in err_lower or "overloaded" in err_lower or "429" in err_str or "resource_exhausted" in err_lower:
                        time.sleep(RETRY_DELAY_SECONDS)
                        break
                    raise err
        if not discovered_checked:
            discovered_checked = True
            extra_models = discover_available_flash_models(client_gemini, set(candidate_models))
            if extra_models:
                candidate_models = extra_models
                continue
    raise last_error if last_error else RuntimeError("모든 Gemini 모델 호출에 실패했습니다.")

def save_api_key_permanently(raw_key):
    clean_key = raw_key.strip()
    encoded_val = base64.b64encode(clean_key.encode()).decode()
    st.session_state["saved_api_key"] = clean_key
    st.session_state["key_cleared_flag"] = False
    st.session_state["vault_synced_once"] = True
    st.query_params["ak"] = encoded_val
    cookie_manager.set("voice_ak", encoded_val, expires_at=datetime.now() + timedelta(days=COOKIE_EXPIRY_DAYS), key="set_ak_cookie")
    if "credentials" in st.session_state:
        creds = get_valid_credentials()
        save_api_key_to_cloud_vault(creds, encoded_val)
    time.sleep(0.5)

@st.dialog("🔑 무료 Gemini API 키 1분 발급 절차 안내", width="large")
def show_api_guide_modal():
    st.markdown("""
        <div style="margin-bottom: 14px; font-size: 14px; color: #475569; line-height: 1.6; word-break: keep-all;">
            AI 음성 변환 기능을 무료로 이용하기 위해 본인의 <b>구글 AI 열쇠(API 키)</b>를 발급받는 절차입니다.<br>
            <b>(녹음을 하지 않고 키만 먼저 등록해 두어도 내 구글 시트 & 드라이브 안전 금고에 즉시 보관되어 평생 유지됩니다 / 평생 무료)</b>
        </div>
        <div style="margin-bottom: 14px;">
            <a href="https://aistudio.google.com/app/apikey" target="_blank" rel="noopener noreferrer" style="display: block; text-align: center; background: #ffffff; border: 2px solid #2563eb; color: #2563eb !important; padding: 12px 16px; border-radius: 10px; font-weight: 800; text-decoration: none !important; font-size: 14px;">
                👉 1. 여기를 눌러 Google AI Studio 열기 (새 창)
            </a>
        </div>
    """, unsafe_allow_html=True)
    modal_key = st.text_input("👇 발급받아 복사한 API 키를 여기에 바로 붙여넣으세요:", type="password", key="modal_api_input")
    if st.button("✅ API 키 영구 저장 및 시작하기", type="primary", use_container_width=True):
        if modal_key.strip():
            with st.spinner("🔒 녹음 전이라도 내 구글 시트(Voice_Log_DB)를 즉시 생성하여 API 키를 영구 각인 중입니다..."):
                save_api_key_permanently(modal_key)
            st.rerun()

def add_to_google_calendar(creds, summary, assignee, details, due_date, event_time, location=""):
    if not due_date:
        return "일정 없음 (시트만 저장)"
    authed_session = AuthorizedSession(creds)
    calendar_url = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
    title_prefix = f"[담당: {assignee}] " if assignee and assignee != "미지정" else ""
    event_title = f"{title_prefix}{summary}"
    clean_location = (location or "").strip()

    safe_details = details or ""
    if len(safe_details) > MAX_CALENDAR_DESC_CHARS:
        trunc_notice = "\n\n... [⚠️ 내용이 길어 일부 생략되었습니다. 전체 전문은 구글 시트(Voice_Log_DB)에서 확인하세요.]"
        cut_limit = max(0, MAX_CALENDAR_DESC_CHARS - len(trunc_notice))
        safe_details = safe_details[:cut_limit].rstrip() + trunc_notice

    try:
        if event_time:
            start_dt = datetime.strptime(f"{due_date} {event_time}", "%Y-%m-%d %H:%M")
            end_dt = start_dt + timedelta(hours=DEFAULT_EVENT_HOURS)
            event_body = {"summary": event_title, "description": safe_details, "start": {"dateTime": start_dt.strftime("%Y-%m-%dT%H:%M:00"), "timeZone": TIMEZONE}, "end": {"dateTime": end_dt.strftime("%Y-%m-%dT%H:%M:00"), "timeZone": TIMEZONE}}
        else:
            start_date_obj = datetime.strptime(due_date, "%Y-%m-%d")
            end_date_obj = start_date_obj + timedelta(days=1)
            event_body = {"summary": event_title, "description": safe_details, "start": {"date": start_date_obj.strftime("%Y-%m-%d")}, "end": {"date": end_date_obj.strftime("%Y-%m-%d")}}
        if clean_location:
            event_body["location"] = clean_location
        res = authed_session.post(calendar_url, json=event_body, timeout=60)
        return "✅ 캘린더 등록 완료" if res.status_code in [200, 201] else f"⚠️ 캘린더 오류 ({res.status_code})"
    except Exception as cal_err:
        return f"⚠️ 캘린더 형식 오류 ({cal_err})"

def download_audio_from_drive(creds, drive_url):
    match = re.search(r"/d/([a-zA-Z0-9_-]+)", drive_url)
    if not match:
        return None
    file_id = match.group(1)
    authed_session = AuthorizedSession(creds)
    try:
        res = authed_session.get(f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media")
        if res.status_code == 200:
            return res.content
        return None
    except Exception:
        return None

def save_record_to_sheet(creds, row_data):
    client_gspread = gspread.authorize(creds)
    enc_k = base64.b64encode(st.session_state["saved_api_key"].encode()).decode() if st.session_state.get("saved_api_key") else ""
    try:
        sheet = client_gspread.open(SHEET_NAME).sheet1
        if sheet.row_values(1)[:8] != SHEET_HEADERS:
            sheet.update(range_name="A1:I1", values=[SHEET_HEADERS + [enc_k]])
        elif enc_k:
            sheet.update(range_name="I1", values=[[enc_k]])
    except gspread.exceptions.SpreadsheetNotFound:
        new_spreadsheet = client_gspread.create(SHEET_NAME)
        sheet = new_spreadsheet.sheet1
        sheet.update(range_name="A1:I1", values=[SHEET_HEADERS + [enc_k]])
    sheet.append_row(row_data, value_input_option="RAW")

if st.session_state["saved_api_key"]:
    st.success("✅ 구글 계정 및 AI 키 클라우드 영구 금고 연동 활성화됨")
    col_key_btn, col_logout = st.columns(2)
    with col_key_btn:
        st.markdown('<span class="pastel-grid-btn-marker"></span>', unsafe_allow_html=True)
        if st.button("🔑 API 키 변경", use_container_width=True):
            if "credentials" in st.session_state:
                creds = get_valid_credentials()
                save_api_key_to_cloud_vault(creds, "")
            st.session_state["saved_api_key"] = ""
            st.session_state["key_cleared_flag"] = True
            if "ak" in st.query_params:
                del st.query_params["ak"]
            try:
                cookie_manager.delete("voice_ak", key="del_ak_cookie")
            except Exception:
                pass
            time.sleep(0.3)
            st.rerun()
    with col_logout:
        st.markdown('<span class="pastel-grid-btn-marker"></span>', unsafe_allow_html=True)
        if st.button("🚪 로그아웃", use_container_width=True):
            if "credentials" in st.session_state:
                del st.session_state["credentials"]
            st.session_state["saved_api_key"] = ""
            st.session_state["saved_rt_encoded"] = ""
            st.session_state["logged_out_flag"] = True
            st.session_state["key_cleared_flag"] = True
            st.query_params.clear()
            try:
                cookie_manager.delete("voice_rt", key="del_rt_cookie")
                cookie_manager.delete("voice_ak", key="del_ak_cookie_logout")
            except Exception:
                pass
            time.sleep(0.3)
            st.rerun()
else:
    st.success("✅ 내 구글 계정 연동 완료! (아래에서 AI 키를 1회 등록해 주세요)")
    col_empty_status_pad, col_logout = st.columns(2)
    with col_empty_status_pad:
        st.markdown('<span class="pastel-grid-btn-marker"></span>', unsafe_allow_html=True)
        if st.button("📖 API 키 발급 안내", use_container_width=True):
            show_api_guide_modal()
    with col_logout:
        st.markdown('<span class="pastel-grid-btn-marker"></span>', unsafe_allow_html=True)
        if st.button("🚪 로그아웃", use_container_width=True):
            if "credentials" in st.session_state:
                del st.session_state["credentials"]
            st.session_state["saved_rt_encoded"] = ""
            st.session_state["logged_out_flag"] = True
            st.query_params.clear()
            try:
                cookie_manager.delete("voice_rt", key="del_rt_cookie_no_ak")
            except Exception:
                pass
            time.sleep(0.3)
            st.rerun()

used_mins = st.session_state["daily_used_seconds"] / 60.0
remaining_mins = max(0.0, DAILY_FREE_LIMIT_MINUTES - used_mins)
req_count = st.session_state["daily_request_count"]

st.markdown(f"""
    <div class="usage-card">
        <div class="usage-title">📊 오늘의 무료 AI 음성 사용 현황 ({today_str})</div>
        <div class="usage-grid">
            <div class="usage-item"><div class="usage-label">1회 최대 분석 한도</div><div class="usage-value">최대 {MAX_SINGLE_FREE_MINUTES}분</div></div>
            <div class="usage-item"><div class="usage-label">오늘 누적 사용 시간</div><div class="usage-value">{used_mins:.1f}분 <span style="font-size:12px; color:#64748b; font-weight:500;">/ {DAILY_FREE_LIMIT_MINUTES}분</span></div></div>
            <div class="usage-item"><div class="usage-label">남은 무료 여유 시간</div><div class="usage-value" style="color:#10b981;">약 {remaining_mins:.1f}분</div></div>
            <div class="usage-item"><div class="usage-label">오늘 무료 분석 횟수</div><div class="usage-value">{req_count}회 <span style="font-size:12px; color:#64748b; font-weight:500;">/ {DAILY_FREE_LIMIT_REQUESTS}회</span></div></div>
        </div>
    </div>
""", unsafe_allow_html=True)

if not st.session_state["saved_api_key"]:
    col_guide_btn, col_direct_link = st.columns([1.5, 1.5])
    with col_guide_btn:
        if st.button("📖 처음이신가요? 무료 API 키 발급 절차 보기 (팝업)", type="primary", use_container_width=True):
            show_api_guide_modal()
    with col_direct_link:
        st.markdown('<a href="https://aistudio.google.com/app/apikey" target="_blank" rel="noopener noreferrer" style="display:flex; align-items:center; justify-content:center; background:#ffffff; border:2px solid #2563eb; color:#2563eb !important; padding:9px 14px; border-radius:10px; font-weight:800; font-size:14px; text-decoration:none !important;">🔗 Google AI Studio 바로 열기 (새 창)</a>', unsafe_allow_html=True)
    col_input, col_save_btn = st.columns([3.5, 1.2])
    with col_input:
        key_input = st.text_input("[1단계] 발급받은 무료 Gemini API 키(AIza...로 시작)를 붙여넣으세요:", type="password")
    with col_save_btn:
        st.write("")
        st.write("")
        save_key_clicked = st.button("💾 키 영구 저장", type="primary", use_container_width=True)
    if key_input.strip() or save_key_clicked:
        if key_input.strip():
            with st.spinner("🔒 녹음 전이라도 내 구글 시트(Voice_Log_DB)를 즉시 생성하여 API 키를 영구 각인 중입니다..."):
                save_api_key_permanently(key_input)
            st.rerun()

user_api_key = st.session_state["saved_api_key"]

BLACK_MIC_BADGE = '<span class="inline-mic-icon"><svg width="14" height="14" viewBox="0 0 24 24" fill="white"><path d="M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3zm5.91-3c-.49 0-.9.36-.98.85C16.52 14.2 14.47 16 12 16s-4.52-1.8-4.93-4.15c-.08-.49-.49-.85-.98-.85-.61 0-1.09.54-1 1.14.49 3 2.89 5.35 5.91 5.78V20c0 .55.45 1 1 1s1-.45 1-1v-2.08c3.02-.43 5.42-2.78 5.91-5.78.1-.6-.39-1.14-1-1.14z"/></svg></span>'
RED_STOP_BADGE = '<span class="inline-stop-icon"><svg width="12" height="12" viewBox="0 0 24 24" fill="white"><rect x="6" y="6" width="12" height="12" rx="2"/></svg></span>'

input_method = st.radio("음성 입력 방식을 선택하세요:", ["실시간 녹음", "파일 업로드"], horizontal=True)
save_audio_toggle = st.checkbox(AUDIO_CHECKBOX_LABEL, value=True)

st.markdown("<br>", unsafe_allow_html=True)

with st.expander("📁 내 저장된 녹음 리스트 조회 및 바로 듣기"):
    if st.button("🔄 저장 목록 새로고침"):
        s_count, s_mins = sync_today_usage_from_sheet(today_str)
        st.session_state["daily_request_count"] = s_count
        st.session_state["daily_used_seconds"] = s_mins * 60.0
        st.rerun()
        
    try:
        creds = get_valid_credentials()
        client_gspread = gspread.authorize(creds)
        sheet = client_gspread.open(SHEET_NAME).sheet1
        all_values = sheet.get_all_values()
        
        if len(all_values) <= 1:
            st.info("아직 저장된 녹음 기록이 없습니다. 녹음을 먼저 진행해 보세요!")
        else:
            col_search, col_cat_filter = st.columns([2.2, 1.3])
            with col_search:
                search_keyword = st.text_input("🔍 키워드 검색 (제목 / 담당자 / 상세내용)", value="", placeholder="찾으실 단어를 입력하세요...", key="record_search_kw")
            with col_cat_filter:
                filter_category = st.selectbox("🏷️ 카테고리 필터", ["전체", "일정", "할일", "아이디어", "기록"], key="record_cat_filter")

            data_rows = all_values[1:]
            indexed_rows = list(enumerate(data_rows))
            filtered_rows = []
            kw_lower = search_keyword.strip().lower()
            for orig_idx, r_item in reversed(indexed_rows):
                while len(r_item) < 8:
                    r_item.append("")
                r_cat = r_item[1].strip()
                if filter_category != "전체" and r_cat != filter_category:
                    continue
                if kw_lower:
                    combined_text = " ".join(r_item[:6]).lower()
                    if kw_lower not in combined_text:
                        continue
                filtered_rows.append((orig_idx, r_item))

            st.caption(f"📋 전체 {len(data_rows)}건 중 조건에 맞는 {len(filtered_rows)}건의 기록이 표시됩니다.")

            for display_idx, (orig_idx, row) in enumerate(filtered_rows):
                real_sheet_row = orig_idx + 2
                reg_date, cat, assignee, title, details, sched, cal_status, audio_url = row[:8]
                
                expander_label = f"🗂️ [{cat}] {title} (등록: {reg_date} | 담당: {assignee})"
                with st.expander(expander_label):
                    st.write(f"**⏰ 약속 일시:** {sched if sched else '없음'} | **📅 캘린더 등록 상태:** {cal_status}")
                    st.markdown("**📝 상세 회의 주제별 요약 및 전체 녹음 내용:**")
                    st.text(details)

                    safe_date_prefix = re.sub(r"[^0-9A-Za-z가-힣_-]", "_", reg_date)[:19]
                    txt_export_content = (
                        f"==================================================\n"
                        f"제목: {title}\n"
                        f"등록일시: {reg_date}\n"
                        f"카테고리: {cat} | 담당자: {assignee}\n"
                        f"약속일시: {sched if sched else '없음'} ({cal_status})\n"
                        f"==================================================\n\n"
                        f"{details}\n"
                    )
                    st.download_button(
                        label="📥 이 회의록 텍스트(.txt) 파일로 다운로드",
                        data=txt_export_content.encode("utf-8-sig"),
                        file_name=f"Voice_Record_{safe_date_prefix}.txt",
                        mime="text/plain",
                        key=f"dl_txt_btn_{real_sheet_row}_{display_idx}"
                    )
                    
                    if audio_url and "drive.google.com" in audio_url:
                        st.markdown("---")
                        col1, col2 = st.columns([1, 2])
                        with col1:
                            if st.button("▶️ 앱에서 원본 녹음 바로 듣기", key=f"play_btn_{real_sheet_row}_{display_idx}"):
                                with st.spinner("구글 드라이브에서 음성을 불러오는 중..."):
                                    fetched_audio = download_audio_from_drive(creds, audio_url)
                                    if fetched_audio:
                                        detected_mime = detect_audio_mime_type(fetched_audio)
                                        st.audio(fetched_audio, format=detected_mime)
                                    else:
                                        st.error("음성 파일을 불러오지 못했습니다.")
                        with col2:
                            st.markdown(
                                f'<a href="{audio_url}" target="_blank" rel="noopener noreferrer" style="display:inline-block; background:#ffffff; border:2px solid #2563eb; color:#2563eb !important; padding:8px 14px; border-radius:8px; font-weight:800; text-decoration:none;">🔗 구글 드라이브에서 열기</a>',
                                unsafe_allow_html=True
                            )
                    else:
                        st.caption("🎵 이 기록은 텍스트 요약만 보관되어 있습니다.")

                    photo_urls = re.findall(r"https://drive\.google\.com/file/d/[a-zA-Z0-9_-]+/view", details)
                    if photo_urls:
                        st.markdown("---")
                        st.markdown(f"**📸 첨부된 원본 사진/이미지 ({len(photo_urls)}장):**")
                        for p_idx, p_url in enumerate(photo_urls, start=1):
                            p_col1, p_col2 = st.columns([1, 2])
                            with p_col1:
                                if st.button(f"🖼️ 사진 {p_idx} 앱에서 보기", key=f"view_img_{real_sheet_row}_{p_idx}"):
                                    with st.spinner("구글 드라이브에서 사진을 불러오는 중..."):
                                        fetched_img = download_audio_from_drive(creds, p_url)
                                        if fetched_img:
                                            st.image(fetched_img, caption=f"첨부 사진 {p_idx}", use_container_width=True)
                                        else:
                                            st.error("사진을 불러오지 못했습니다.")
                            with p_col2:
                                st.markdown(
                                    f'<a href="{p_url}" target="_blank" rel="noopener noreferrer" style="display:inline-block; background:#ffffff; border:2px solid #10b981; color:#065f46 !important; padding:6px 12px; border-radius:8px; font-weight:800; text-decoration:none; font-size:13px;">🔗 사진 {p_idx} 구글 드라이브 열기</a>',
                                    unsafe_allow_html=True
                                )

                    st.markdown("---")
                    if st.checkbox("✏️ 이 기록 내용 수정 · 📅 캘린더 수동 연동 · 🗑️ 삭제 메뉴 열기", key=f"edit_chk_{real_sheet_row}"):
                        cat_options = ["일정", "할일", "아이디어", "기록"]
                        default_cat_idx = cat_options.index(cat) if cat in cat_options else 3
                        e_col1, e_col2, e_col3 = st.columns([1.1, 1.3, 1.6])
                        with e_col1:
                            edit_cat = st.selectbox("카테고리 수정", cat_options, index=default_cat_idx, key=f"e_cat_{real_sheet_row}")
                        with e_col2:
                            edit_assignee = st.text_input("담당자 수정", value=assignee, key=f"e_ass_{real_sheet_row}")
                        with e_col3:
                            edit_sched = st.text_input("약속일시 (YYYY-MM-DD HH:MM)", value=sched, placeholder="예: 2026-12-01 14:00", key=f"e_sch_{real_sheet_row}")
                        loc_match = re.search(r"📍\s*약속 장소:\s*(.+)", details or "")
                        default_loc = loc_match.group(1).strip() if loc_match else ""
                        edit_title = st.text_input("요약(큰타이틀) 수정", value=title, key=f"e_tit_{real_sheet_row}")
                        edit_location = st.text_input("약속 장소 (내비 길찾기·캘린더 위치용)", value=default_loc, placeholder="예: 부천 속편한내과, 서울 강남구 테헤란로 123", key=f"e_loc_{real_sheet_row}")
                        edit_details = st.text_area("상세내용 수정", value=details, height=180, key=f"e_det_{real_sheet_row}")

                        b_col1, b_col2, b_col3 = st.columns([1.3, 1.5, 1.0])
                        with b_col1:
                            if st.button("💾 수정 내용 시트 저장", type="primary", use_container_width=True, key=f"save_edit_{real_sheet_row}"):
                                try:
                                    sheet.update(
                                        range_name=f"B{real_sheet_row}:F{real_sheet_row}",
                                        values=[[edit_cat, edit_assignee, edit_title, edit_details, edit_sched.strip()]]
                                    )
                                    st.success("✅ 구글 시트에 수정 사항이 반영되었습니다!")
                                    time.sleep(0.5)
                                    st.rerun()
                                except Exception as up_err:
                                    st.error(f"시트 수정 중 오류: {up_err}")
                        with b_col2:
                            if st.button("📅 이 약속일시로 캘린더 등록", use_container_width=True, key=f"recal_btn_{real_sheet_row}"):
                                clean_sched = edit_sched.strip()
                                if not clean_sched:
                                    st.warning("⚠️ 약속일시(예: 2026-12-01 14:00)를 먼저 입력해 주세요.")
                                else:
                                    parts = clean_sched.split()
                                    d_part = parts[0]
                                    t_part = parts[1] if len(parts) > 1 else ""
                                    new_cal_status = add_to_google_calendar(creds, edit_title, edit_assignee, edit_details, d_part, t_part, location=edit_location.strip())
                                    try:
                                        sheet.update(
                                            range_name=f"B{real_sheet_row}:G{real_sheet_row}",
                                            values=[[edit_cat, edit_assignee, edit_title, edit_details, clean_sched, new_cal_status]]
                                        )
                                        st.success(f"캘린더 처리 결과: {new_cal_status}")
                                        time.sleep(0.6)
                                        st.rerun()
                                    except Exception as cal_up_err:
                                        st.error(f"시트 반영 중 오류: {cal_up_err}")
                        with b_col3:
                            if st.button("🗑️ 이 기록 삭제", use_container_width=True, key=f"del_row_{real_sheet_row}"):
                                try:
                                    sheet.delete_rows(real_sheet_row)
                                    s_count, s_mins = sync_today_usage_from_sheet(today_str)
                                    st.session_state["daily_request_count"] = s_count
                                    st.session_state["daily_used_seconds"] = s_mins * 60.0
                                    st.success("🗑️ 해당 기록이 시트에서 삭제되었습니다.")
                                    time.sleep(0.5)
                                    st.rerun()
                                except Exception as del_err:
                                    st.error(f"삭제 중 오류: {del_err}")
    except gspread.exceptions.SpreadsheetNotFound:
        st.info(f"아직 구글 드라이브에 스프레드시트(`{SHEET_NAME}`)가 없습니다.")
    except Exception as list_err:
        st.warning(f"목록을 불러오는 중 오류 발생: {list_err}")

with st.expander("📊 주간 요약 보고서 및 구글 시트 전용 페이지 추가"):
    st.markdown('<div style="font-size: 15px; font-weight: 800; color: #1e293b; line-height: 1.4; margin-bottom: 8px;">📊 최근 7일간 주간 요약 보고서 및<br>구글 시트 전용 페이지 자동 추가</div>', unsafe_allow_html=True)
    st.markdown("<div style='font-size: 13.5px; color: #475569; margin-bottom: 12px; word-break: keep-all;'>지인 공유 및 실무 활용을 위해 최근 7일 동안 시트에 누적된 회의/일정 데이터를 자동 집계하고, 파일 다운로드 및 구글 시트에 요약 전용 페이지를 자동 추가하여 보관합니다.</div>", unsafe_allow_html=True)
    
    # 이 버튼도 Primary 버튼이므로 3D 그라데이션이 동일하게 적용됩니다.
    if st.button("📈 이번 주간 보고서 데이터 집계 및 생성하기", type="primary"):
        try:
            creds = get_valid_credentials()
            client_gspread = gspread.authorize(creds)
            spreadsheet = client_gspread.open(SHEET_NAME)
            sheet = spreadsheet.sheet1
            all_rows = sheet.get_all_values()
            
            if len(all_rows) <= 1:
                st.warning("⚠️ 시트에 누적된 데이터가 없습니다.")
            else:
                headers = all_rows[0][:8]
                rows = [r[:8] for r in all_rows[1:]]
                
                seven_days_ago = datetime.now(KST) - timedelta(days=7)
                recent_rows = []
                cat_counts = {"일정": 0, "할일": 0, "아이디어": 0, "기록": 0}
                
                for r in rows:
                    if r and len(r) > 0:
                        try:
                            row_dt = datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
                            if row_dt >= seven_days_ago:
                                recent_rows.append(r)
                                c = r[1] if len(r) > 1 and r[1] in cat_counts else "기록"
                                cat_counts[c] = cat_counts.get(c, 0) + 1
                        except Exception:
                            pass
                
                st.success(f"✅ 최근 7일간 총 {len(recent_rows)}건의 기록이 집계되었습니다!")
                
                col1, col2, col3, col4 = st.columns(4)
                col1.metric("📅 총 건수", f"{len(recent_rows)}건")
                col2.metric("📌 일정", f"{cat_counts['일정']}건")
                col3.metric("✅ 할일", f"{cat_counts['할일']}건")
                col4.metric("💡 아이디어/기록", f"{cat_counts['아이디어'] + cat_counts['기록']}건")
                
                report_md = f"# [주간 요약 보고서] ({seven_days_ago.strftime('%Y-%m-%d')} ~ {datetime.now(KST).strftime('%Y-%m-%d')})\n\n"
                report_md += f"- 총 기록 건수: {len(recent_rows)}건\n"
                report_md += f"- 카테고리별 통계: 일정({cat_counts['일정']}), 할일({cat_counts['할일']}), 아이디어({cat_counts['아이디어']}), 기록({cat_counts['기록']})\n\n"
                report_md += "## [세부 항목 리스트]\n"
                for r in recent_rows:
                    report_md += f"- [{r[1]}] {r[3]} (담당자: {r[2]} | 일시: {r[0]})\n"
                
                st.text_area("📄 생성된 주간 요약 보고서 미리보기", value=report_md, height=200)
                
                csv_buffer = io.StringIO()
                writer = csv.writer(csv_buffer)
                writer.writerow(headers)
                writer.writerows(recent_rows)
                
                st.download_button(
                    label="📥 주간 보고서 엑셀(CSV) 파일로 다운로드",
                    data=csv_buffer.getvalue().encode('utf-8-sig'),
                    file_name=f"Weekly_Report_{datetime.now(KST).strftime('%Y%m%d')}.csv",
                    mime="text/csv"
                )
                
                with st.spinner("💾 구글 시트 내 주간 요약 전용 페이지 자동 추가/갱신 및 드라이브 저장 중..."):
                    try:
                        report_sheet_name = f"주간보고서_{datetime.now(KST).strftime('%m월%d일')}"
                        try:
                            ws = spreadsheet.worksheet(report_sheet_name)
                            ws.clear()
                        except gspread.exceptions.WorksheetNotFound:
                            ws = spreadsheet.add_worksheet(title=report_sheet_name, rows=max(100, len(recent_rows) + 20), cols=10)
                        
                        report_sheet_rows = [
                            ["구분", "내용"],
                            ["보고서 기간", f"{seven_days_ago.strftime('%Y-%m-%d')} ~ {datetime.now(KST).strftime('%Y-%m-%d')}"],
                            ["총 건수", str(len(recent_rows))],
                            ["카테고리 통계", str(cat_counts)],
                            [],
                            headers
                        ] + recent_rows
                        try:
                            ws.update(range_name="A1", values=report_sheet_rows)
                        except Exception:
                            for r_line in report_sheet_rows:
                                ws.append_row(r_line)
                        
                        drive_file_url = upload_text_to_drive(creds, report_md, f"Weekly_Report_{datetime.now(KST).strftime('%Y%m%d')}.txt")
                        
                        st.success(f"✨ 구글 시트 내 주간 요약 전용 페이지({report_sheet_name}) 최신 집계 반영 및 구글 드라이브 저장 완료!")
                        if drive_file_url:
                            st.markdown(f"🔗 [구글 드라이브 보관함에서 주간 보고서 파일 확인하기]({drive_file_url})")
                    except Exception as archive_err:
                        st.warning(f"⚠️ 저장 중 일부 오류 발생: {archive_err}")
                        
        except Exception as e:
            st.error(f"⚠️ 주간 보고서 집계 중 오류가 발생했습니다: {e}")

st.markdown("<hr style='margin: 15px 0;'>", unsafe_allow_html=True)

audio_bytes = None
mime_type = "audio/wav"

if input_method == "실시간 녹음":
    st.markdown(
        f"""
        <div class="mic-guide-card">
            <div style="font-size:15px; font-weight:800; color:#000000; margin-bottom:8px;">🎙️ [1단계] 실시간 녹음 진행 안내 (투스텝 대기 방식)</div>
            <div style="font-size:14px; color:#374151; line-height:1.85;">
                • 아래 녹음 박스 왼쪽의 {BLACK_MIC_BADGE} <b>마이크 아이콘</b>을 클릭하면 ➡️ 즉시 {RED_STOP_BADGE} <b style="color:#ef4444;">빨간색 정지 아이콘(녹음중)</b> 상태로 변합니다.<br>
                • 말씀을 마친 후 {RED_STOP_BADGE} <b style="color:#ef4444;">정지 아이콘</b>을 누르면 녹음본이 안전하게 대기합니다.<br>
                • 사진 첨부가 필요 없으면 바로 아래의 <b>[{ANALYZE_BUTTON_LABEL}]</b> 버튼을 누르시고, 회의/상담 사진이 있다면 사진을 첨부한 뒤 버튼을 눌러주세요!
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )
    
    recorded_file = st.audio_input("👇 아래 왼쪽의 마이크 아이콘(🎙️)을 눌러 녹음을 시작하세요")
    if recorded_file is not None:
        audio_bytes = recorded_file.getvalue()
        mime_type = "audio/wav"
        st.info("✅ 녹음본이 준비되었습니다! 사진을 추가로 첨부하거나 아래의 [🚀 분석실행하기] 버튼을 눌러주세요.")

else:
    st.markdown(
        f"""
        <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:5px solid #3b82f6; border-radius:12px; padding:15px 18px; margin-top:8px; margin-bottom:14px; word-break:keep-all;">
            <div style="font-size:15px; font-weight:800; color:#1e3a8a; margin-bottom:6px;">📂 [1단계] 녹음 파일 업로드 방법 (30분 이상 장시간 녹음 지원)</div>
            <div style="font-size:14px; color:#334155; line-height:1.7;">
                1. 아래 <b>[Browse files]</b> 버튼을 눌러 휴대폰이나 PC에 저장된 대용량 음성 파일(mp3, wav, m4a)을 선택하세요.<br>
                2. 필요 시 아래에서 사진/이미지를 추가 첨부한 뒤 <b>[{ANALYZE_BUTTON_LABEL}]</b> 버튼을 클릭하세요.
            </div>
        </div>
        """,
        unsafe_allow_html=True
    )
    uploaded_file = st.file_uploader("변환할 음성 파일을 선택하세요 (mp3, wav, m4a)", type=["mp3", "wav", "m4a"])
    if uploaded_file:
        audio_bytes = uploaded_file.read()
        ext = uploaded_file.name.split(".")[-1].lower()
        mime_map = {"mp3": "audio/mp3", "m4a": "audio/mp4", "wav": "audio/wav"}
        mime_type = mime_map.get(ext, "audio/wav")
        st.audio(audio_bytes, format=mime_type)
        st.info("✅ 음성 파일이 준비되었습니다! 사진을 추가로 첨부하거나 아래의 [🚀 분석실행하기] 버튼을 눌러주세요.")

image_items = []

st.markdown(
    """
    <div style="background:#f8fafc; border:1px solid #cbd5e1; border-left:5px solid #10b981; border-radius:12px; padding:14px 16px; margin-top:12px; margin-bottom:12px; word-break:keep-all;">
        <div style="font-size:15px; font-weight:800; color:#065f46; margin-bottom:4px;">📸 [2단계] 사진/이미지 추가 첨부 (선택 사항 · 여러 장 동시 첨부 가능)</div>
        <div style="font-size:13.5px; color:#334155; line-height:1.6;">
            회의 중 생성된 자료, 제품 사양서, 화이트보드 필기 등이 있다면 <b>파일 첨부(여러 장 가능)</b> 또는 <b>카메라 촬영</b>을 선택해 추가하세요. 첨부된 사진은 AI 통합 분석 후 구글 드라이브 보관함에도 자동 백업됩니다.
        </div>
    </div>
    """,
    unsafe_allow_html=True
)

img_input_mode = st.radio(
    "사진 첨부 방식을 선택하세요:",
    ["첨부 안 함 (음성만 분석)", "📁 사진/이미지 파일 첨부 (다중 선택 가능)", "📸 카메라로 직접 촬영"],
    horizontal=True
)

if img_input_mode.startswith("📁 사진/이미지 파일 첨부"):
    uploaded_imgs = st.file_uploader(
        "함께 분석할 사진이나 이미지를 선택하세요 (여러 장 동시 선택 가능: png, jpg, jpeg, webp)",
        type=IMAGE_UPLOAD_TYPES,
        accept_multiple_files=True
    )
    if uploaded_imgs:
        img_mime_map = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg", "jpeg": "image/jpeg"}
        preview_cols = st.columns(min(3, len(uploaded_imgs)))
        for idx_img, up_img in enumerate(uploaded_imgs):
            raw_img_bytes = up_img.getvalue()
            img_ext = up_img.name.split(".")[-1].lower()
            detected_img_mime = img_mime_map.get(img_ext, "image/jpeg")
            image_items.append({"bytes": raw_img_bytes, "mime": detected_img_mime, "name": up_img.name})
            with preview_cols[idx_img % len(preview_cols)]:
                st.image(raw_img_bytes, caption=f"✅ 첨부 {idx_img + 1}: {up_img.name}", use_container_width=True)

elif img_input_mode == "📸 카메라로 직접 촬영":
    camera_img = st.camera_input("카메라로 제품 사양이나 회의 자료를 촬영하세요")
    if camera_img is not None:
        raw_cam_bytes = camera_img.getvalue()
        image_items.append({"bytes": raw_cam_bytes, "mime": "image/jpeg", "name": "Camera_Photo.jpg"})
        st.success("✅ 촬영된 사진이 준비되었습니다! 아래 [🚀 분석실행하기] 버튼을 누르면 음성과 함께 통합 분석됩니다.")

force_reanalyze_toggle = st.checkbox("🔄 방금 분석한 동일 음성/사진이라도 강제로 다시 분석하기", value=False)

st.markdown("<div style='margin-top: 10px;'></div>", unsafe_allow_html=True)
# 이 버튼 역시 3D 그라데이션이 동일하게 적용되어 영롱한 입체감을 가집니다!
analyze_clicked = st.button(ANALYZE_BUTTON_LABEL, type="primary", use_container_width=True)

if analyze_clicked:
    if not user_api_key:
        st.warning("⚠️ 상단에 본인의 무료 Gemini API 키를 먼저 등록해 주세요.")
    elif not audio_bytes or len(audio_bytes) < 100:
        st.warning("⚠️ 분석할 음성 데이터가 없습니다. 먼저 1단계에서 실시간 녹음을 완료하거나 음성 파일을 업로드해 주세요.")
    elif used_mins >= DAILY_FREE_LIMIT_MINUTES or req_count >= DAILY_FREE_LIMIT_REQUESTS:
        st.error(f"🛑 오늘의 무료 사용 안전 한도({DAILY_FREE_LIMIT_MINUTES}분 또는 {DAILY_FREE_LIMIT_REQUESTS}회)를 모두 소진했습니다.")
    else:
        combined_hash_bytes = audio_bytes + b"".join([item["bytes"] for item in image_items])
        current_audio_hash = hashlib.md5(combined_hash_bytes).hexdigest()

        if st.session_state.get("last_processed_hash") == current_audio_hash and not force_reanalyze_toggle:
            st.warning("⚠️ 방금 분석 및 시트 저장이 완료된 동일한 음성/사진 데이터입니다. (실수로 인한 중복 저장을 방지했습니다. 같은 파일을 다시 분석하려면 위 '🔄 방금 분석한 동일 음성/사진이라도 강제로 다시 분석하기'에 체크한 뒤 눌러주세요.)")
        else:
            current_stage = "1. 오디오 전처리"
            try:
                orig_size_mb = len(audio_bytes) / (1024 * 1024)
                if mime_type == "audio/wav" and len(audio_bytes) >= WAV_COMPRESS_MIN_BYTES:
                    with st.spinner(f"🗜️ 대용량 녹음({orig_size_mb:.1f}MB)을 고속 경량화 변환 중입니다..."):
                        audio_bytes = compress_wav_for_speech(audio_bytes)

                file_size_mb = len(audio_bytes) / (1024 * 1024)
                total_images_mb = sum(len(item["bytes"]) for item in image_items) / (1024 * 1024)
                total_payload_mb = file_size_mb + total_images_mb
                has_image_flag = len(image_items) > 0

                now = datetime.now(KST)
                current_time_str = now.strftime("%Y-%m-%d %H:%M:%S")
                weekday_korean = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"][now.weekday()]
                
                prompt_text = build_gemini_prompt(
                    current_time_str,
                    weekday_korean,
                    today_str,
                    has_image=has_image_flag,
                    image_count=len(image_items)
                )
                active_timeout_ms = SHORT_AUDIO_TIMEOUT_MS if (file_size_mb <= 2.0 and not has_image_flag) else LONG_AUDIO_TIMEOUT_MS
                client_gemini = genai.Client(
                    api_key=user_api_key.strip(),
                    http_options=types.HttpOptions(timeout=active_timeout_ms)
                )
                
                schema_kwargs = {
                    "type": types.Type.OBJECT,
                    "properties": {
                        "Category": types.Schema(type=types.Type.STRING),
                        "Assignee": types.Schema(type=types.Type.STRING),
                        "Summary": types.Schema(type=types.Type.STRING),
                        "DueDate": types.Schema(type=types.Type.STRING),
                        "EventTime": types.Schema(type=types.Type.STRING),
                        "Location": types.Schema(type=types.Type.STRING),
                        "Details": types.Schema(type=types.Type.STRING),
                    },
                    "required": ["Category", "Assignee", "Summary", "DueDate", "EventTime", "Location", "Details"]
                }
                try:
                    json_schema = types.Schema(
                        **schema_kwargs,
                        property_ordering=["Category", "Assignee", "Summary", "DueDate", "EventTime", "Location", "Details"]
                    )
                except Exception:
                    json_schema = types.Schema(**schema_kwargs)
                
                if has_image_flag:
                    spinner_msg = f"⚡ 최신 Gemini 멀티모달 AI가 음성과 사진({len(image_items)}장)을 동시에 정밀 분석 중입니다..."
                elif file_size_mb > 5.0:
                    spinner_msg = "⚡ 초고속 Gemini AI가 장시간 녹음을 정밀 다중 요약 중입니다..."
                else:
                    spinner_msg = "⚡ 최신 Gemini AI가 음성을 정밀 분석 중입니다..."

                with st.spinner(spinner_msg):
                    if total_payload_mb <= INLINE_LIMIT_MB:
                        payload_list = [types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)]
                        for img_item in image_items:
                            payload_list.append(types.Part.from_bytes(data=img_item["bytes"], mime_type=img_item["mime"]))
                        payload_list.append(prompt_text)
                        
                        current_stage = "3. AI 분석 및 JSON 파싱"
                        raw_text, used_model_name, finish_reason_str = generate_with_model_fallback(
                            client_gemini,
                            payload_list,
                            json_schema
                        )
                    else:
                        uploaded_file_obj = None
                        try:
                            current_stage = "2. AI 파일 업로드"
                            audio_stream = io.BytesIO(audio_bytes)
                            uploaded_file_obj = client_gemini.files.upload(
                                file=audio_stream,
                                config=types.UploadFileConfig(mime_type=mime_type)
                            )
                            is_active = False
                            for _ in range(90):
                                file_info = client_gemini.files.get(name=uploaded_file_obj.name)
                                if file_info.state.name == "ACTIVE":
                                    is_active = True
                                    break
                                if file_info.state.name == "FAILED":
                                    raise RuntimeError("대용량 오디오 파일 처리 중 서버 변환 실패(FAILED)가 발생했습니다.")
                                time.sleep(1)
                            if not is_active:
                                raise TimeoutError("대용량 오디오 파일이 90초 이내에 서버 준비(ACTIVE) 상태가 되지 않았습니다.")
                                
                            payload_list = [uploaded_file_obj]
                            for img_item in image_items:
                                payload_list.append(types.Part.from_bytes(data=img_item["bytes"], mime_type=img_item["mime"]))
                            payload_list.append(prompt_text)
                            
                            current_stage = "3. AI 분석 및 JSON 파싱"
                            raw_text, used_model_name, finish_reason_str = generate_with_model_fallback(
                                client_gemini,
                                payload_list,
                                json_schema
                            )
                        finally:
                            if uploaded_file_obj:
                                try:
                                    client_gemini.files.delete(name=uploaded_file_obj.name)
                                except Exception:
                                    pass
                                
                    current_stage = "3. AI 분석 및 JSON 파싱"
                    result_data = safe_parse_gemini_json(raw_text, today_str)
                    if "MAX_TOKENS" in (finish_reason_str or "").upper():
                        trunc_warn = "\n\n[⚠️ 안내: 장시간 녹음으로 AI 최대 출력 길이에 도달하여 뒷부분 일부가 생략되었을 수 있습니다.]"
                        if trunc_warn.strip() not in result_data["Details"]:
                            result_data["Details"] = (result_data["Details"] + trunc_warn).strip()
                    st.session_state["last_processed_hash"] = current_audio_hash
                
                category = result_data.get("Category", "기록")
                assignee = result_data.get("Assignee", "미지정")
                summary = result_data.get("Summary", "")
                details = result_data.get("Details", "")
                due_date = result_data.get("DueDate", "").strip()
                event_time = result_data.get("EventTime", "").strip()
                location = result_data.get("Location", "").strip()
                if location and f"약속 장소: {location}" not in details:
                    details = f"📍 약속 장소: {location}\n\n" + details
                
                current_stage = "4. 드라이브·시트·캘린더 저장"
                with st.spinner("💾 내 구글 시트 기록, 캘린더 연동 및 드라이브 자동 저장 중..."):
                    current_stage = "4. 드라이브·시트·캘린더 저장 (구글 인증 갱신)"
                    creds = get_valid_credentials()

                    uploaded_photo_links = []
                    if has_image_flag:
                        current_stage = "4. 드라이브·시트·캘린더 저장 (첨부 사진 드라이브 업로드)"
                        for p_i, img_item in enumerate(image_items, start=1):
                            p_link = upload_image_to_drive(creds, img_item["bytes"], img_item["mime"], file_title=f"Voice_Photo_{p_i}")
                            if p_link:
                                uploaded_photo_links.append(p_link)
                        if uploaded_photo_links:
                            photo_section = "\n\n[📸 첨부 사진 구글 드라이브 보관 링크]\n" + "\n".join(
                                [f"- 사진 {idx_p}: {link_p}" for idx_p, link_p in enumerate(uploaded_photo_links, start=1)]
                            )
                            details = details + photo_section

                    if len(details) > MAX_SHEET_CELL_CHARS:
                        current_stage = "4. 드라이브·시트·캘린더 저장 (장문 전문 드라이브 백업)"
                        full_txt_url = upload_text_to_drive(
                            creds,
                            details,
                            f"Full_Transcript_{now.strftime('%Y%m%d_%H%M%S')}.txt"
                        )
                        trunc_notice = f"\n\n... [⚠️ 장시간 녹음 전체 전문(5만 자 초과) 구글 드라이브 자동 백업 링크]: {full_txt_url}"
                        details_for_sheet = details[:MAX_SHEET_CELL_CHARS - len(trunc_notice)] + trunc_notice
                    else:
                        details_for_sheet = details

                    current_stage = "4. 드라이브·시트·캘린더 저장 (구글 캘린더 등록)"
                    calendar_status = add_to_google_calendar(creds, summary, assignee, details_for_sheet, due_date, event_time, location=location)
                    
                    if save_audio_toggle:
                        current_stage = "4. 드라이브·시트·캘린더 저장 (원본 음성 드라이브 업로드)"
                        drive_link = upload_audio_to_drive(creds, audio_bytes, mime_type, file_title="Long_Voice_Record" if file_size_mb > 5.0 else "Voice_Record")
                        if drive_link:
                            backup_msg = f"구글 드라이브 `{DRIVE_FOLDER_NAME}` 폴더 내 원본 저장 완료"
                        else:
                            drive_link = "⚠️ 원본 음성 드라이브 업로드 실패"
                            backup_msg = "⚠️ 원본 음성 드라이브 업로드 실패 (텍스트·시트는 정상 기록)"
                    else:
                        drive_link = "원본 음성 저장 안 함 (텍스트만 기록)"
                        backup_msg = "원본 음성 백업 제외 (텍스트 및 캘린더만 연동)"

                    if uploaded_photo_links:
                        backup_msg += f" (첨부 사진 {len(uploaded_photo_links)}장 드라이브 보관 완료)"
                        
                    current_stage = "4. 드라이브·시트·캘린더 저장 (구글 시트 기록)"
                    schedule_display = f"{due_date} {event_time}".strip()
                    row_to_save = [current_time_str, category, assignee, summary, details_for_sheet, schedule_display, calendar_status, drive_link]
                    save_record_to_sheet(creds, row_to_save)
                    
                    current_stage = "4. 드라이브·시트·캘린더 저장 (사용량 동기화)"
                    s_count, s_mins = sync_today_usage_from_sheet(today_str)
                    st.session_state["daily_request_count"] = s_count
                    st.session_state["daily_used_seconds"] = s_mins * 60.0
                
                st.success(f"✨ AI 분석 및 구글 시트 저장 완료! (적용 모델: `{used_model_name}` | 오늘 누적: {s_count}회)")
                st.markdown(f"### 📌 {summary}")
                loc_display = location if location else "미지정"
                st.write(f"**🏷️ 카테고리:** `{category}` | **👤 담당자:** `{assignee}` | **⏰ 약속일시(미래 일정):** `{due_date} {event_time}` | **📍 약속 장소:** `{loc_display}`")
                st.text_area("📝 상세 주제별 다중 요약 / 문답(Q&A) / 이미지 사양 및 전체 받아쓰기", value=details, height=280)
                st.info(f"✅ 저장 상태: {backup_msg} | 캘린더 연동: {calendar_status}")
                    
            except Exception as e:
                st.error(f"⚠️ [{current_stage}] 단계에서 오류가 발생했습니다: {e}")
