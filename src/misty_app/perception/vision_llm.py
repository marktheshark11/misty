"""Ollama vision requests."""
import base64
import requests
from misty_app.config import OLLAMA_HOST, OLLAMA_MODEL

PERSON_PROMPT = (
    "Look at the person's clothing. Return only its clearly visible color and one piece of clothing, "
    "for example: 'blue shirt' or 'black jacket'. Do not mention anything else. "
    "Do not guess the color or clothing. If either is not clearly visible, return exactly: clothes."
)

def _ask_about_image(prompt, image_bytes, temperature, max_tokens):
    response = requests.post(f"{OLLAMA_HOST}/api/chat", json={"model": OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(image_bytes).decode("ascii")]}],
        "stream": False, "keep_alive": "30m", "options": {"temperature": temperature, "num_predict": max_tokens}}, timeout=180)
    response.raise_for_status()
    return response.json().get("message", {}).get("content", "").strip()

def describe_person(image_bytes: bytes) -> str:
    reply = _ask_about_image(PERSON_PROMPT, image_bytes, 0.2, 30)
    detail = reply.strip('"').strip()
    if not detail or detail.casefold().strip(" .!\n") in {"clothes", "none", "unknown", "not visible", "no clear detail", "i can't see a clear clothing detail"}:
        return "clothes"
    if len(detail.split()) > 5 or any(char in detail for char in ".!?\n"):
        return "clothes"
    return detail.rstrip(".!?")

def describe_image(image_bytes: bytes) -> str:
    reply = _ask_about_image("Describe what is visible in this image in one or two short sentences. Do not guess details that are not visible.", image_bytes, 0.2, 100)
    if not reply:
        raise RuntimeError("The vision model returned an empty description")
    return reply
