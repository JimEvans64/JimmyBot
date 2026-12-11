import base64
import json
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Jimmybot Simli Avatar Test", layout="centered")
st.title("Jimmybot Avatar Test (Hank)")

SIMLI_API_KEY = st.secrets["SIMLI_API_KEY"]
SIMLI_FACE_ID = st.secrets["SIMLI_FACE_ID"]
ELEVENLABS_API_KEY = st.secrets["ELEVENLABS_API_KEY"]

# Replace with your preferred ElevenLabs Voice ID if different
ELEVENLABS_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"

test_text = st.text_input(
    "What should Hank say?",
    value="Hello from Republic, Missouri! My microphone and video feed are working."
)

def create_simli_session_token() -> str:
    """Fetches a short-lived Simli session token on the server so your API key stays hidden."""
    resp = requests.post(
        "https://api.simli.ai/compose/token",
        headers={
            "x-simli-api-key": SIMLI_API_KEY,
            "Content-Type": "application/json",
        },
        json={
            "faceId": SIMLI_FACE_ID,
            "handleSilence": True,
            "maxSessionLength": 120,  # 2-minute safety cap to protect free tier minutes
            "maxIdleTime": 30,        # Auto-disconnect after 30s of silence
        },
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()["session_token"]

def generate_pcm16_audio(text: str) -> bytes:
    """Generates raw PCM 16kHz mono audio from ElevenLabs (exact format Simli expects)."""
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"
    resp = requests.post(
        url,
        headers={
            "xi-api-key": ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
        },
        params={"output_format": "pcm_16000"},
        json={
            "text": text,
            "model_id": "eleven_turbo_v2_5",
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.content

if st.button("Connect & Speak", type="primary"):
    with st.spinner("Connecting to Simli and generating voice..."):
        try:
            session_token = create_simli_session_token()
            pcm_bytes = generate_pcm16_audio(test_text)
            audio_b64 = base64.b64encode(pcm_bytes).decode("utf-8")

            html_code = f"""
            <div style="display:flex; flex-direction:column; align-items:center; font-family:sans-serif; color:white;">
              <video id="simli_video" autoplay playsinline style="width:100%; max-width:512px; border-radius:12px; background:#111;"></video>
              <audio id="simli_audio" autoplay></audio>
              <p id="status" style="margin-top:10px; color:#ccc;">Starting avatar session...</p>
              <button id="stop_btn" style="margin-top:8px; padding:8px 16px; border-radius:6px; border:none; background:#d9534f; color:white; cursor:pointer;">
                End Session Now
              </button>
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
                LogLevel.INFO
              );

              stopBtn.onclick = async () => {{
                await client.stop();
                statusEl.textContent = "Session stopped.";
              }};

              client.on("stop", () => {{
                statusEl.textContent = "Session ended.";
              }});

              client.on("error", (err) => {{
                statusEl.textContent = "Simli error: " + err;
              }});

              async function run() {{
                try {{
                  await client.start();
                  statusEl.textContent = "Connected! Speaking...";

                  // Decode base64 PCM16 bytes and send to Simli
                  const binaryStr = atob("{audio_b64}");
                  const bytes = new Uint8Array(binaryStr.length);
                  for (let i = 0; i < binaryStr.length; i++) {{
                    bytes[i] = binaryStr.charCodeAt(i);
                  }}
                  client.sendAudioData(bytes);
                }} catch (e) {{
                  statusEl.textContent = "Failed to start: " + e;
                }}
              }}

              run();
            </script>
            """
            components.html(html_code, height=620)
        except Exception as exc:
            st.error(f"Test failed: {exc}")