import base64
from datetime import datetime
import json
import os
import re
import time
from typing import Optional
from zoneinfo import ZoneInfo
from elevenlabs import VoiceSettings
from elevenlabs.client import ElevenLabs
from google import genai
from google.genai import types
import requests
import streamlit as st
import streamlit.components.v1 as components

# ==========================================
# 1. PAGE CONFIG (MUST BE FIRST STREAMLIT CALL)
# ==========================================
st.set_page_config(page_title="Jimmybot Voice", page_icon="🎙️", layout="wide")

# ==========================================
# 2. API & GITHUB CONFIGURATION (STREAMLIT SECRETS)
# ==========================================
GEMINI_API_KEY = st.secrets["GEMINI_API_KEY"]
ELEVENLABS_API_KEY = st.secrets["ELEVENLABS_API_KEY"]
GITHUB_TOKEN = st.secrets.get("GITHUB_TOKEN", "")
SIMLI_API_KEY = st.secrets.get("SIMLI_API_KEY", "").strip()
SIMLI_FACE_ID = st.secrets.get("SIMLI_FACE_ID", "").strip()
SIMLI_BACKGROUND_ID = st.secrets.get("SIMLI_BACKGROUND_ID", "").strip()

VOICE_ID = "4ezS5THHJxyoqIHUs9q7"
GITHUB_REPO = "JimEvans64/jimmybot"
STAGING_FILE = "captured_stories.md"
LOCAL_TZ = ZoneInfo("America/Chicago")
MAX_TURNS_PER_SESSION = 40

WELCOME_TEXT = (
    "Hey there—pull up a chair. I'm Jim. What's your name, and"
    " what's been keeping you busy lately?\n\n"
    "*(Tip: Switch modes in the top-right corner for Voice or Avatar, "
    "and if you use the mic, tap once to start talking and tap stop to send. "
    "On a phone, scroll down slightly after the video loads to bring the mic bar into view.)*"
)

AVATAR_GREETING_INITIAL = (
    "Well, there we go—picture's up and I'm right here with you. "
    "Pull up a chair and go ahead whenever you're ready."
)

# Locked-in vocal tuning for Jim's cloned voice
JIM_VOICE_SETTINGS = VoiceSettings(
    stability=0.35,
    similarity_boost=0.75,
    style=0.45,
    use_speaker_boost=True,
)

client = genai.Client(api_key=GEMINI_API_KEY)
eleven_client = ElevenLabs(api_key=ELEVENLABS_API_KEY)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# ==========================================
# 3. FILE LOADERS & CACHING (TTL=300)
# ==========================================
@st.cache_data(ttl=300)
def load_text_file(filename: str) -> str:
    filepath = os.path.join(BASE_DIR, filename)
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()
    return ""


@st.cache_data(ttl=300)
def load_photo_dict(filename: str = "photos.txt") -> dict[str, str]:
    """Parses '* Title: https://...' into {title: url} in memory."""
    raw = load_text_file(filename)
    photo_map: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("* ") and ":http" in line.replace(": http", ":http"):
            title_part, url_part = re.split(r":\s*(?=https?://)", line[2:], maxsplit=1)
            photo_map[title_part.strip()] = url_part.strip()
    return photo_map


@st.cache_data(ttl=300)
def parse_archive_sections(filename: str = "jimmybot_master_archive.txt") -> dict[str, str]:
    """Splits the master archive by '### Story ...' or '### Framework ...' headers."""
    text = load_text_file(filename)
    sections: dict[str, str] = {}
    parts = re.split(r"(?m)^(?=###\s+(?:Story|Framework)\s+)", text)
    for part in parts:
        part = part.strip()
        if not part.startswith("### "):
            continue
        first_line = part.splitlines()[0]
        m = re.search(r"(?:Story|Framework)\s+([\dA-Za-z.]+)", first_line)
        key = m.group(1).rstrip(":") if m else first_line
        sections[key] = part
    return sections


PHOTO_MAP = load_photo_dict("photos.txt")


# ==========================================
# 4. PYTHON TOOLS (CALCULATOR, CAPTURE, ARCHIVE & PHOTO LOOKUP)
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


def lookup_archive_entry(query: str) -> dict:
    """Fetches the full text of a specific Story or Framework from Jim's Master Archive.

    Call this tool whenever a visitor asks about a specific story, person, event,
    or framework listed in the Catalog Index (e.g., query="1.6", query="7.F2", or query="Kitty Clover").
    """
    sections = parse_archive_sections()
    q = query.strip().lower()

    # Exact ID match first (e.g., "1.6", "8.16", "7.F2")
    for key, body in sections.items():
        if key.lower() == q:
            return {"found": True, "id": key, "content": body}

    # Keyword / title search fallback (returns up to 2 best matches to keep tokens low)
    matches = []
    for key, body in sections.items():
        if q in body.lower():
            matches.append({"id": key, "content": body[:3500]})
            if len(matches) >= 2:
                break

    if matches:
        return {"found": True, "matches": matches}
    return {"found": False, "message": f"No archive entry matched '{query}'."}


def lookup_photo_titles(keyword: str) -> dict:
    """Searches the photo directory by keyword and returns exact matching photo titles."""
    kw = keyword.strip().lower()
    matches = [title for title in PHOTO_MAP.keys() if kw in title.lower()]
    return {"count": len(matches), "titles": matches[:25]}


# ==========================================
# 5. HELPER FUNCTIONS (SPEECH, PHOTOS, AVATAR)
# ==========================================
def clean_for_speech(text: str) -> str:
    # Remove [View Photo: ...] links (with or without URL) so TTS never reads them aloud
    clean = re.sub(r"\[View Photo:[^\]]*\](?:\([^\)]+\))?", "", text)
    # Keep normal markdown link text for non-photo links
    clean = re.sub(r"\[([^\]]+)\]\(https?://[^\)]+\)", r"\1", clean)
    clean = re.sub(r"https?://\S+", "", clean)
    clean = re.sub(r"^\s*[-*•]\s+", "", clean, flags=re.MULTILINE)
    clean = clean.replace("*", "").replace("#", "")
    clean = clean.replace("—", ", ")
    clean = re.sub(r"\s+([.,!?])", r"\1", clean)
    clean = re.sub(r"\n{2,}", ". ", clean)
    clean = re.sub(r"\s+", " ", clean)
    return clean.strip()


@st.cache_data(ttl=3600)
def fetch_photo_bytes(url: str) -> Optional[bytes]:
    """Fetches and caches image bytes server-side to avoid browser Referer 503 blocks."""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.ok and resp.content:
            return resp.content
    except Exception:
        pass
    return None


def render_inline_photos(text: str) -> None:
    """Finds [View Photo: Title](url) OR [View Photo: Title] and displays them inline."""
    # Case 1: Model included full markdown link
    for caption, url in re.findall(r"\[View Photo:\s*([^\]]+)\]\((https?://[^\)]+)\)", text):
        img_bytes = fetch_photo_bytes(url)
        if img_bytes:
            st.image(img_bytes, caption=caption.strip(), width=260)

    # Case 2: Model wrote [View Photo: Title] (resolved locally via PHOTO_MAP)
    for caption in re.findall(r"\[View Photo:\s*([^\]]+)\](?!\()", text):
        title = caption.strip()
        url = PHOTO_MAP.get(title)
        if not url:
            for k, v in PHOTO_MAP.items():
                if k.lower() == title.lower():
                    url = v
                    break
        if url:
            img_bytes = fetch_photo_bytes(url)
            if img_bytes:
                st.image(img_bytes, caption=title, width=260)


def generate_elevenlabs_audio(
    text: str,
    output_format: str = "mp3_44100_128",
) -> bytes:
    spoken_text = clean_for_speech(text)
    audio_generator = eleven_client.text_to_speech.convert(
        text=spoken_text,
        voice_id=VOICE_ID,
        model_id="eleven_multilingual_v2",
        output_format=output_format,
        voice_settings=JIM_VOICE_SETTINGS,
    )
    return b"".join(audio_generator)


def create_simli_session_token() -> str:
    headers = {
        "x-simli-api-key": SIMLI_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "faceId": SIMLI_FACE_ID,
        "handleSilence": True,
        "maxSessionLength": 180,
        "maxIdleTime": 180,
        "model": "trinity-2",
    }
    if SIMLI_BACKGROUND_ID:
        payload["background_id"] = SIMLI_BACKGROUND_ID
    resp = requests.post(
        "https://api.simli.ai/compose/token",
        headers=headers,
        json=payload,
        timeout=15,
    )
    if resp.status_code in (400, 422):
        payload.pop("model", None)
        resp = requests.post(
            "https://api.simli.ai/compose/token",
            headers=headers,
            json=payload,
            timeout=15,
        )
    resp.raise_for_status()
    return resp.json()["session_token"]


def render_pinned_avatar(session_token: str, pcm_bytes: Optional[bytes] = None) -> None:
    """Mounts the persistent Simli WebRTC stage. Called with identical args on every rerun so Streamlit never unmounts it."""
    audio_b64 = base64.b64encode(pcm_bytes).decode("utf-8") if pcm_bytes else ""
    html_code = f"""
    <div id="jimmybot-simli-root" style="display:flex; flex-direction:column; align-items:center; font-family:sans-serif; background:#0e1117; padding:8px; border-radius:12px;">
      <video id="simli_video" autoplay playsinline style="width:100%; max-width:340px; height:240px; object-fit:cover; border-radius:10px; background:#111;"></video>
      <audio id="simli_audio" autoplay></audio>
      <div style="display:flex; align-items:center; gap:10px; margin-top:6px;">
        <span id="status" style="font-size:0.82rem; color:#aaa;">Connecting...</span>
        <button id="stop_btn" style="padding:3px 10px; border-radius:6px; border:none; background:#d9534f; color:white; font-size:0.75rem; cursor:pointer;">
          End Avatar
        </button>
      </div>
    </div>

    <script type="module">
      import {{ SimliClient, LogLevel }} from "https://esm.sh/simli-client@latest";

      if (window.frameElement) {{
        window.frameElement.id = "jimmybot-simli-iframe";
      }}

      const statusEl = document.getElementById("status");
      const videoEl = document.getElementById("simli_video");
      const audioEl = document.getElementById("simli_audio");
      const stopBtn = document.getElementById("stop_btn");

      const TOKEN = {json.dumps(session_token)};
      const client = new SimliClient(
        TOKEN,
        videoEl,
        audioEl,
        null,
        LogLevel.ERROR
      );

      let isReady = false;
      const pendingQueue = [];

      function pushPcmBase64(b64) {{
        if (!b64) return;
        const binaryStr = atob(b64);
        const bytes = new Uint8Array(binaryStr.length);
        for (let i = 0; i < binaryStr.length; i++) {{
          bytes[i] = binaryStr.charCodeAt(i);
        }}
        statusEl.textContent = "Speaking...";

        const CHUNK_SIZE = 4096;
        for (let offset = 0; offset < bytes.length; offset += CHUNK_SIZE) {{
          const chunk = bytes.slice(offset, offset + CHUNK_SIZE);
          client.sendAudioData(chunk);
        }}
      }}

      window.addEventListener("message", (event) => {{
        if (event.data && event.data.type === "JIMMYBOT_SPEAK") {{
          if (isReady) {{
            pushPcmBase64(event.data.audioB64);
          }} else {{
            pendingQueue.push(event.data.audioB64);
          }}
        }}
      }});

      stopBtn.onclick = async () => {{
        await client.stop();
        isReady = false;
        statusEl.textContent = "Avatar stopped.";
      }};

      client.on("stop", () => {{
        isReady = false;
        statusEl.textContent = "Session ended.";
      }});

      client.on("error", (err) => {{
        statusEl.textContent = "Avatar error: " + err;
      }});

      async function run() {{
        try {{
          await client.start();
          isReady = true;
          const welcomeKey = "simli_welcomed_" + TOKEN;
          const initialB64 = "{audio_b64}";
          if (initialB64.length > 0 && !sessionStorage.getItem(welcomeKey)) {{
            sessionStorage.setItem(welcomeKey, "1");
            pushPcmBase64(initialB64);
          }} else {{
            statusEl.textContent = "Listening — type or use mic below";
          }}
          while (pendingQueue.length > 0) {{
            pushPcmBase64(pendingQueue.shift());
          }}
        }} catch (e) {{
          statusEl.textContent = "Failed to connect: " + e;
        }}
      }}

      run();
    </script>
    """
    components.html(html_code, height=290)


def send_audio_to_avatar(pcm_bytes: bytes, turn_id: int) -> None:
    """Sends new PCM audio to the already-mounted Simli iframe without reloading it."""
    audio_b64 = base64.b64encode(pcm_bytes).decode("utf-8")
    bridge_script = f"""
    <script>
      // Turn {turn_id} trigger
      const targetFrame = window.parent.document.getElementById("jimmybot-simli-iframe");
      if (targetFrame && targetFrame.contentWindow) {{
        targetFrame.contentWindow.postMessage(
          {{ type: "JIMMYBOT_SPEAK", audioB64: "{audio_b64}" }},
          "*"
        );
      }}
    </script>
    """
    components.html(bridge_script, height=0)


# ==========================================
# 6. BUILD LEAN SYSTEM PROMPT & GEMINI CONFIG
# ==========================================
system_instructions_content = load_text_file("system_instructions.txt")
archive_full = load_text_file("jimmybot_master_archive.txt")
visitors_content = load_text_file("visitors.txt")

# Extract compact catalog (everything before the first "### Story " or "### Framework " full-text section)
split_match = re.search(r"(?m)^###\s+(?:Story|Framework)\s+", archive_full)
archive_catalog = archive_full[: split_match.start()].strip() if split_match else archive_full[:12000]

# Titles only (removes repeated raw.githubusercontent.com URLs from every prompt)
photo_titles_list = "\n".join(f"* {title}" for title in PHOTO_MAP.keys())

if not system_instructions_content:
    system_instructions_content = (
        'You are Jimmybot, the authentic digital avatar and cognitive twin of '
        'James "Jim" S. Evans (b. July 12, 1948, Springfield, Missouri).'
    )

MASTER_SYSTEM_PROMPT = f"""
{system_instructions_content}

IMPORTANT TOOL RULE:
- The section below contains your compact Archive Catalog Index. Whenever you need the full narrative details of a Story or Framework, call `lookup_archive_entry(query)` using its ID (e.g., "1.6", "7.F2") or a keyword.
- When showing photos to the visitor, output ONLY `[View Photo: Exact Title]` (do NOT output raw GitHub URLs; the app attaches the URLs automatically).

=== VISITOR DIRECTORY (KNOWN FRIENDS & ACQUAINTANCES) ===
{visitors_content}

=== PHOTO DIRECTORY (TITLES ONLY) ===
{photo_titles_list}

=== MASTER ARCHIVE CATALOG INDEX ===
{archive_catalog}
"""

GEMINI_CONFIG = types.GenerateContentConfig(
    system_instruction=MASTER_SYSTEM_PROMPT,
    tools=[
        calculate_lift_metrics,
        save_interview_story,
        lookup_archive_entry,
        lookup_photo_titles,
        {"google_search": {}},
    ],
    tool_config=types.ToolConfig(include_server_side_tool_invocations=True),
)

# ==========================================
# 7. STREAMLIT USER INTERFACE
# ==========================================
st.markdown(
    """
   <style>
header[data-testid="stHeader"] {
    display: none !important;
}

.block-container {
    padding-top: 0.35rem !important;
    padding-bottom: 0.35rem !important;
    padding-left: 0.8rem !important;
    padding-right: 0.8rem !important;
    max-width: 100% !important;
}

h1 {
    font-size: 1.3rem !important;
    margin-top: 0 !important;
    margin-bottom: 0 !important;
    padding-top: 0 !important;
    padding-bottom: 0 !important;
    white-space: nowrap !important;
}

[data-testid="stChatMessage"] {
    padding: 0.35rem 0.55rem !important;
    margin-bottom: 0.25rem !important;
}
</style>
    """,
    unsafe_allow_html=True,
)

# --- SESSION STATE INIT ---
if "pending_voice_mp3" not in st.session_state:
    st.session_state.pending_voice_mp3 = None

if "pending_avatar_pcm" not in st.session_state:
    st.session_state.pending_avatar_pcm = None

if "messages" not in st.session_state:
    st.session_state.messages = [
        {"role": "assistant", "content": WELCOME_TEXT}
    ]

if "chat_session" not in st.session_state:
    st.session_state.chat_session = client.chats.create(
        model="gemini-3.8-flash",
        config=GEMINI_CONFIG,
    )

if "last_audio_hash" not in st.session_state:
    st.session_state.last_audio_hash = None

if "mic_key_counter" not in st.session_state:
    st.session_state.mic_key_counter = 0

if "simli_token" not in st.session_state:
    st.session_state.simli_token = None

if "simli_welcome_pcm" not in st.session_state:
    st.session_state.simli_welcome_pcm = None

if "simli_started_at" not in st.session_state:
    st.session_state.simli_started_at = 0.0

if "simli_turn_counter" not in st.session_state:
    st.session_state.simli_turn_counter = 0

# --- TOP HEADER BAR ---
header_col, mode_col = st.columns([3, 1], gap="small")
with header_col:
    st.title("🎙️ Jimmybot")
    st.caption(
        "Pull up a chair—visit with Jim, share a story, or ask a question."
    )
with mode_col:
    output_mode = st.selectbox(
        "Output Mode",
        options=["Text Only", "🔊 Voice", "🧑 Avatar"],
        index=0,
        label_visibility="collapsed",
    )

if output_mode != "🧑 Avatar":
    st.session_state.simli_token = None
    st.session_state.simli_welcome_pcm = None

# --- AVATAR STAGE (ONLY SHOWN IN AVATAR MODE) ---
if output_mode == "🧑 Avatar":
    left_col, right_col = st.columns([1.05, 1.45], gap="medium")
    with left_col:
        now = time.time()
        session_expired = (
            st.session_state.simli_token is not None
            and (now - st.session_state.simli_started_at > 165)
        )

        if not SIMLI_API_KEY:
            st.error("SIMLI_API_KEY is missing from Streamlit Secrets.")
        else:
            if st.session_state.simli_token is None or session_expired:
                with st.spinner("Waking up Jim..."):
                    try:
                        if st.session_state.simli_token is None:
                            if len(st.session_state.messages) > 1:
                                recent_turns = "\n".join(
                                    f"{m['role']}: {m['content'][:250]}"
                                    for m in st.session_state.messages[-3:]
                                )
                                try:
                                    transition_resp = client.models.generate_content(
                                        model="gemini-2.5-flash-lite",
                                        contents=(
                                            "You are Jim Evans. The visitor just turned on your live video avatar "
                                            "in the middle of an ongoing conversation. Say ONE brief, warm, natural "
                                            "spoken sentence (under 20 words, plain text only, no markdown) "
                                            "acknowledging that video is on and inviting them to continue with the "
                                            "specific topic you were just discussing (e.g., 'Picture's up—let's "
                                            "continue with...').\n\n"
                                            f"Recent chat context:\n{recent_turns}"
                                        ),
                                    )
                                    greeting_to_speak = (
                                        transition_resp.text.strip()
                                        or AVATAR_GREETING_INITIAL
                                    )
                                except Exception:
                                    greeting_to_speak = (
                                        "Picture's up and good to see you—let's continue with where we left off."
                                    )
                            else:
                                greeting_to_speak = AVATAR_GREETING_INITIAL

                            st.session_state.simli_welcome_pcm = generate_elevenlabs_audio(
                                greeting_to_speak,
                                output_format="pcm_16000",
                            )

                            if len(st.session_state.messages) > 1:
                                st.session_state.messages.append(
                                    {"role": "assistant", "content": greeting_to_speak}
                                )
                                if hasattr(st.session_state.chat_session, "_curated_history"):
                                    st.session_state.chat_session._curated_history.append(
                                        types.Content(
                                            role="model",
                                            parts=[types.Part.from_text(text=greeting_to_speak)],
                                        )
                                    )
                        else:
                            st.session_state.simli_welcome_pcm = None
                        st.session_state.simli_token = create_simli_session_token()
                        st.session_state.simli_started_at = now
                    except Exception as exc:
                        st.error(f"Could not start avatar: {exc}")

            if st.session_state.simli_token:
                render_pinned_avatar(
                    st.session_state.simli_token,
                    st.session_state.simli_welcome_pcm,
                )
    chat_parent = right_col
else:
    chat_parent = st.container()

# --- SCROLLABLE CONVERSATION HISTORY ---
with chat_parent:
    chat_box = st.container(height=275)
    with chat_box:
        for message in st.session_state.messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
                if message["role"] == "assistant":
                    render_inline_photos(message["content"])

# --- UNIFIED BOTTOM INPUT BAR ---
mic_col, form_col = st.columns([1.4, 3.6], gap="small")
with mic_col:
    mic_audio = st.audio_input(
        "Speak",
        key=f"jimmybot_mic_{st.session_state.mic_key_counter}",
        label_visibility="collapsed",
    )

with form_col:
    with st.form("chat_form", clear_on_submit=True):
        in_col, btn_col = st.columns([5, 1], gap="small")
        with in_col:
            typed_val = st.text_input(
                "Message",
                placeholder="Type a message and press Enter...",
                label_visibility="collapsed",
            )
        with btn_col:
            send_pressed = st.form_submit_button("Send", use_container_width=True)

# --- DETECT INPUT ---
audio_part = None
user_display_text = None
has_new_voice = False

if mic_audio is not None:
    raw_mic_bytes = mic_audio.getvalue()
    mic_hash = hash(raw_mic_bytes)
    if mic_hash != st.session_state.last_audio_hash:
        st.session_state.last_audio_hash = mic_hash
        st.session_state.mic_key_counter += 1
        has_new_voice = True
        user_display_text = "🎤 *(Spoken message)*"
        audio_part = types.Part.from_bytes(
            data=raw_mic_bytes,
            mime_type=mic_audio.type or "audio/wav",
        )

if not has_new_voice and send_pressed and typed_val.strip():
    user_display_text = typed_val.strip()

# --- SOFT TURN CAP GUARD ---
if user_display_text and len(st.session_state.messages) >= MAX_TURNS_PER_SESSION * 2:
    st.warning("This visit has reached the session limit. Refresh the page to start a fresh chat with Jim!")
    st.stop()

# --- PROCESS & RESPOND ---
if user_display_text:
    st.session_state.messages.append({"role": "user", "content": user_display_text})

    with chat_box:
        with st.chat_message("user"):
            st.markdown(user_display_text)

    current_time_str = datetime.now(LOCAL_TZ).strftime(
        "%A, %B %d, %Y at %I:%M %p %Z"
    )

    if audio_part is not None:
        message_payload = [
            f"[Current local date and time in Springfield, MO: {current_time_str}]\n\n"
            "Listen carefully to the visitor's spoken audio message and reply naturally as Jim.",
            audio_part,
        ]
    else:
        message_payload = (
            f"[Current local date and time in Springfield, MO: {current_time_str}]\n\n"
            f"User question: {user_display_text}"
        )

    with chat_box:
        with st.chat_message("assistant"):
            with st.spinner("Thinking..."):
                response = st.session_state.chat_session.send_message(message_payload)
                bot_text = response.text
                st.markdown(bot_text)
                render_inline_photos(bot_text)

            if output_mode == "🔊 Voice":
                with st.spinner("Generating voice..."):
                    st.session_state.pending_voice_mp3 = generate_elevenlabs_audio(
                        bot_text,
                        output_format="mp3_44100_128",
                    )

            elif output_mode == "🧑 Avatar" and SIMLI_API_KEY:
                with st.spinner("Preparing avatar speech..."):
                    try:
                        st.session_state.pending_avatar_pcm = generate_elevenlabs_audio(
                            bot_text,
                            output_format="pcm_16000",
                        )
                    except Exception as exc:
                        st.error(f"Avatar error: {exc}")

    st.session_state.messages.append({"role": "assistant", "content": bot_text})

    if has_new_voice:
        st.rerun()

# --- PLAY ANY QUEUED AUDIO ---
if st.session_state.pending_voice_mp3 is not None:
    mp3_to_play = st.session_state.pending_voice_mp3
    st.session_state.pending_voice_mp3 = None
    st.audio(mp3_to_play, format="audio/mp3", autoplay=True)

if st.session_state.pending_avatar_pcm is not None and output_mode == "🧑 Avatar" and SIMLI_API_KEY:
    pcm_to_play = st.session_state.pending_avatar_pcm
    st.session_state.pending_avatar_pcm = None
    st.session_state.simli_turn_counter += 1
    send_audio_to_avatar(
        pcm_to_play,
        st.session_state.simli_turn_counter,
    )