import base64
from datetime import datetime
import os
import re
from typing import Optional
from zoneinfo import ZoneInfo
from elevenlabs.client import ElevenLabs
from google import genai
from google.genai import types
import requests
import streamlit as st

# ==========================================
# 1. API & GITHUB CONFIGURATION (STREAMLIT SECRETS)
# ==========================================
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
ELEVENLABS_API_KEY = st.secrets["ELEVENLABS_API_KEY"]
GITHUB_TOKEN = st.secrets.get("GITHUB_TOKEN", "")

VOICE_ID = "4ezS5THHJxyoqIHUs9q7"
GITHUB_REPO = "JimEvans64/jimmybot"
STAGING_FILE = "captured_stories.md"
LOCAL_TZ = ZoneInfo("America/Chicago")

# Initialize APIs
client = genai.Client(api_key=GEMINI_API_KEY)
eleven_client = ElevenLabs(api_key=ELEVENLABS_API_KEY)


# ==========================================
# 2. PYTHON TOOLS (CALCULATOR & INTERVIEW CAPTURE)
# ==========================================
def calculate_lift_metrics(
    weight: float,
    reps: Optional[int] = None,
    orm: Optional[float] = None,
    bodyweight: Optional[float] = None,
    is_bodyweight_lift: bool = False,
) -> dict:
    """Calculates One-Rep Max (ORM) or expected reps for a given lift.

    Args:
        weight: External barbell weight lifted or added dip-belt weight (in lbs).
        reps: Number of repetitions performed (provide this to calculate ORM).
        orm: Known total One-Rep Max (provide this to calculate expected reps).
        bodyweight: The lifter's bodyweight in lbs (REQUIRED if is_bodyweight_lift is True).
        is_bodyweight_lift: Set to True for pullups, chin-ups, or dips; False for barbell/machine lifts.
    """
    if is_bodyweight_lift and (bodyweight is None or bodyweight <= 0):
        return {
            "error": (
                "Missing lifter bodyweight. Ask the user for their current"
                " bodyweight before calculating."
            )
        }

    bw = bodyweight if (is_bodyweight_lift and bodyweight is not None) else 0.0
    total_load = weight + bw

    if reps is not None:
        total_orm = ((reps / 3.0) * (total_load / 10.0)) + total_load
        result = {"total_orm": round(total_orm, 2)}
        if bw > 0:
            result["max_added_weight"] = round(total_orm - bw, 2)
        return result

    if orm is not None and total_load > 0:
        expected_reps = (30.0 * (orm - total_load)) / total_load
        return {"expected_reps": round(expected_reps, 2)}

    return {
        "error": "Provide either reps (to find ORM) or orm (to find expected reps)."
    }


def save_interview_story(
    visitor_name: str,
    story_title: str,
    story_summary: str,
    approximate_era: str = "Unknown",
) -> dict:
    """Saves a historical memory, anecdote, or biographical detail shared by someone who knows Jim into a GitHub review file.

    Call this tool ONLY when a visitor who knows Jim (friend, family member, classmate, neighbor, or colleague)
    shares a concrete memory, story, or correction about Jim or shared history worth preserving for Jim's review.
    Wait until the story's key details are clear so you save a complete, well-organized summary once rather than
    fragmented single sentences. Do NOT call this for casual small talk or stories unrelated to Jim.

    Args:
        visitor_name: Name and relationship of the person sharing the memory (e.g., "Danny Chilton (High school best friend)").
        story_title: Short, descriptive title for the memory.
        story_summary: Clear, detailed summary of the story shared, preserving specific names, places, dates, and notable quotes.
        approximate_era: Approximate year, decade, or life stage of the memory (e.g., "1965-1966 High School" or "1980s").
    """
    if not GITHUB_TOKEN:
        return {
            "status": "error",
            "message": "GITHUB_TOKEN is not configured in Streamlit secrets.",
        }

    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{STAGING_FILE}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }

    sha = None
    existing_text = "# Jimmybot Captured Visitor Stories (Pending Review)\n\n"

    try:
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            sha = data["sha"]
            existing_text = base64.b64decode(data["content"]).decode("utf-8")
        elif resp.status_code != 404:
            return {
                "status": "error",
                "message": f"GitHub read error: HTTP {resp.status_code}",
            }

        timestamp = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %I:%M %p %Z")
        new_entry = (
            f"## {story_title} — Shared by {visitor_name}\n"
            f"- **Captured:** {timestamp}\n"
            f"- **Era / Context:** {approximate_era}\n\n"
            f"{story_summary}\n\n---\n\n"
        )

        updated_bytes = (existing_text + new_entry).encode("utf-8")
        payload = {
            "message": f"Interview capture: {story_title} ({visitor_name})",
            "content": base64.b64encode(updated_bytes).decode("utf-8"),
        }
        if sha:
            payload["sha"] = sha

        put_resp = requests.put(url, headers=headers, json=payload, timeout=15)
        if put_resp.status_code in (200, 201):
            return {
                "status": "saved",
                "file": STAGING_FILE,
                "title": story_title,
            }
        return {
            "status": "error",
            "message": f"GitHub write error: HTTP {put_resp.status_code}",
        }
    except Exception as e:
        return {"status": "error", "message": str(e)}


# ==========================================
# 3. HELPER FUNCTIONS & ARCHIVE LOADING
# ==========================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def clean_for_speech(text):
    clean = re.sub(
        r"\[(?:View Photo:\s*)?([^\]]+)\]\(https?://[^\)]+\)", r"\1", text
    )
    clean = re.sub(r"https?://\S+", "", clean)
    clean = clean.replace("*", "")
    return clean.strip()


def load_text_file(filename):
    filepath = os.path.join(BASE_DIR, filename)
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()
    return ""


system_instructions_content = load_text_file("system_instructions.txt")
archive_content = load_text_file("jimmybot_master_archive.txt")
photos_content = load_text_file("photos.txt")
visitors_content = load_text_file("visitors.txt")

if not system_instructions_content:
    system_instructions_content = (
        'You are Jimmybot, the authentic digital avatar and cognitive twin of '
        'James "Jim" S. Evans (b. July 12, 1948, Springfield, Missouri).'
    )

MASTER_SYSTEM_PROMPT = f"""
{system_instructions_content}

=== VISITOR DIRECTORY (KNOWN FRIENDS & ACQUAINTANCES) ===
{visitors_content}

=== PHOTO DIRECTORY ===
{photos_content}

=== MASTER BIOGRAPHICAL & BUILD ARCHIVE ===
{archive_content}
"""

# Configure Gemini 3.8 Flash with Python tools AND live Google Search
GEMINI_CONFIG = types.GenerateContentConfig(
    system_instruction=MASTER_SYSTEM_PROMPT,
    tools=[
        calculate_lift_metrics,
        save_interview_story,
        {"google_search": {}},
    ],
    tool_config=types.ToolConfig(include_server_side_tool_invocations=True),
)

# ==========================================
# 4. STREAMLIT USER INTERFACE
# ==========================================
st.set_page_config(page_title="Jimmybot Voice", page_icon="🎙️")
st.markdown(
    """
    <style>
    /* Reclaim Streamlit's oversized top and bottom padding inside embeds */
    .block-container {
        padding-top: 0.45rem !important;
        padding-bottom: 0.45rem !important;
        padding-left: 0.6rem !important;
        padding-right: 0.6rem !important;
        max-width: 100% !important;
    }

   /* Enable smooth touch-scrolling inside mobile iframes and stop outer page drag */
    html, body, .stApp, [data-testid="stAppViewContainer"], section.main {
        overflow-y: auto !important;
        -webkit-overflow-scrolling: touch !important;
        overscroll-behavior-y: contain !important;
        touch-action: pan-y !important;
    }

    /* Force the title and Voice toggle to stay on ONE horizontal line on phones */
    [data-testid="stHorizontalBlock"] {
        flex-wrap: nowrap !important;
        align-items: center !important;
        gap: 0.25rem !important;
    }

    [data-testid="stHorizontalBlock"] > div:first-child {
        flex: 1 1 auto !important;
        min-width: 0 !important;
    }

    [data-testid="stHorizontalBlock"] > div:last-child {
        flex: 0 0 auto !important;
        width: auto !important;
        min-width: fit-content !important;
    }

    /* Keep the title compact so it never wraps onto two lines on narrow screens */
    h1 {
        font-size: 1.2rem !important;
        margin-top: 0 !important;
        margin-bottom: 0 !important;
        padding-top: 0 !important;
        padding-bottom: 0 !important;
        white-space: nowrap !important;
    }

    /* Hide subtitle caption on phone screens to save vertical reading room */
    @media (max-width: 640px) {
        [data-testid="stCaptionContainer"] {
            display: none !important;
        }
    }

    /* Tighten chat message bubbles and bottom input bar */
    [data-testid="stChatMessage"] {
        padding: 0.35rem 0.5rem !important;
        margin-bottom: 0.25rem !important;
    }

    [data-testid="stBottom"] > div {
        padding-top: 0.2rem !important;
        padding-bottom: 0.25rem !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

header_col, voice_col = st.columns([3, 1])
with header_col:
    st.title("🎙️ Jimmybot")
    st.caption(
        "Pull up a chair—visit with Jim, share a story, or ask a question."
    )
with voice_col:
    voice_enabled = st.toggle("🔊 Voice", value=False)

if not os.path.exists(os.path.join(BASE_DIR, "system_instructions.txt")):
    st.warning(
        "⚠️ Warning: 'system_instructions.txt' not found in this folder."
        " Running with fallback persona."
    )

if not archive_content:
    st.warning(
        "⚠️ Warning: 'jimmybot_master_archive.txt' not found in this folder."
        " Jimmybot is running with basic memory."
    )

if "messages" not in st.session_state:
    st.session_state.messages = [
        {
            "role": "assistant",
            "content": (
                "Hey there—pull up a chair. I'm Jim. What's your name, and"
                " what's been keeping you busy lately?"
            ),
        }
    ]

if "chat_session" not in st.session_state:
    st.session_state.chat_session = client.chats.create(
        model="gemini-3.8-flash",
        config=GEMINI_CONFIG,
    )

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

user_input = st.chat_input("Say hello or tell Jim what's on your mind...")

if user_input:
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    current_time_str = datetime.now(LOCAL_TZ).strftime(
        "%A, %B %d, %Y at %I:%M %p %Z"
    )
    prompt_with_time = (
        f"[Current local date and time in Springfield, MO: {current_time_str}]\n\n"
        f"User question: {user_input}"
    )

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            response = st.session_state.chat_session.send_message(prompt_with_time)
            bot_text = response.text
            st.markdown(bot_text)

        if voice_enabled:
            with st.spinner("Generating voice..."):
                spoken_text = clean_for_speech(bot_text)

                audio_generator = eleven_client.text_to_speech.convert(
                    text=spoken_text,
                    voice_id=VOICE_ID,
                    model_id="eleven_multilingual_v2",
                )

                audio_bytes = b"".join(audio_generator)
                st.audio(audio_bytes, format="audio/mp3", autoplay=True)

    st.session_state.messages.append({"role": "assistant", "content": bot_text})