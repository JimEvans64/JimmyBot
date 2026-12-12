import base64
from datetime import datetime
import json
import os
import re
from typing import Optional
from zoneinfo import ZoneInfo
from elevenlabs.client import ElevenLabs
from google import genai
from google.genai import types
import requests
import streamlit as st
import streamlit.components.v1 as components

# ==========================================
# 1. API & GITHUB CONFIGURATION (STREAMLIT SECRETS)
# ==========================================
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
ELEVENLABS_API_KEY = st.secrets["ELEVENLABS_API_KEY"]
GITHUB_TOKEN = st.secrets.get("GITHUB_TOKEN", "")
SIMLI_API_KEY = st.secrets.get("SIMLI_API_KEY", "")
SIMLI_FACE_ID = st.secrets.get("SIMLI_FACE_ID", "9fcd5739-bf66-49a5-b525-d02d7f0bc2fc")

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


def clean_for_speech(text: str) -> str:
    clean = re.sub(
        r"\[(?:View Photo:\s*)?([^\]]+)\]\(https?://[^\)]+\)", r"\1", text
    )
    clean = re.sub(r"https?://\S+", "", clean)
    clean = clean.replace("*", "")
    return clean.strip()


@st.cache_data
def load_text_file(filename: str) -> str:
    filepath = os.path.join(BASE_DIR, filename)
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def create_simli_session_token() -> str:
    resp = requests.post(
        "https://api.simli.ai/compose/token",
        headers={
            "x-simli-api-key": SIMLI_API_KEY,
            "Content-Type": "application/json",
        },
        json={
            "faceId": SIMLI_FACE_ID,
            "handleSilence": True,
            "maxSessionLength": 180,
            "maxIdleTime": 60,
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()["session_token"]


def render_pinned_avatar(session_token: str, pcm_bytes: Optional[bytes] = None) -> None:
    audio_b64 = base64.b64encode(pcm_bytes).decode("utf-8") if pcm_bytes else ""
    html_code = f"""
    <div style="display:flex; flex-direction:column; align-items:center; font-family:sans-serif; background:#0e1117; padding:6px; border-radius:12px;">
      <video id="simli_video" autoplay playsinline style="width:100%; max-width:340px; max-height:240px; object-fit:cover; border-radius:10px; background:#111;"></video>
      <audio id="simli_audio" autoplay></audio>
      <div style="display:flex; align-items:center; gap:10px; margin-top:4px;">
        <span id="status" style="font-size:0.8rem; color:#aaa;">Hank ready</span>
        <button id="stop_btn" style="padding:3px 10px; border-radius:6px; border:none; background:#d9534f; color:white; font-size:0.75rem; cursor:pointer;">
          End Avatar
        </button>
      </div>
    </div>

    <script type="module">
      import {{ SimliClient, LogLevel }} from "https://esm.sh/simli-client@latest";

      const statusEl = document.getElementById("status");
      const videoEl = document.getElementById("simli_video");
      const audioEl = document.getElementById("simli_audio");
      const stopBtn = document.getElementById("stop_btn");

      const client = new SimliClient(
        {json.dumps(session_token)},
        videoEl,
        audioEl,
        null,
        LogLevel.ERROR
      );

      stopBtn.onclick = async () => {{
        await client.stop();
        statusEl.textContent = "Avatar stopped.";
      }};

      client.on("stop", () => {{
        statusEl.textContent = "Session ended.";
      }});

      client.on("error", (err) => {{
        statusEl.textContent = "Avatar error: " + err;
      }});

      async function run() {{
        try {{
          await client.start();
          const b64 = "{audio_b64}";
          if (b64.length > 0) {{
            statusEl.textContent = "Speaking...";
            const binaryStr = atob(b64);
            const bytes = new Uint8Array(binaryStr.length);
            for (let i = 0; i < binaryStr.length; i++) {{
              bytes[i] = binaryStr.charCodeAt(i);
            }}
            client.sendAudioData(bytes);
          }} else {{
            statusEl.textContent = "Listening — click mic below to talk";
          }}
        }} catch (e) {{
          statusEl.textContent = "Failed to connect: " + e;
        }}
      }}

      run();
    </script>
    """
    components.html(html_code, height=285)
